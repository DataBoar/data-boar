"""
SMB/CIFS connector: connect to Windows or Samba shares by host (FQDN or IP), list files,
download to temp, run same text extraction and sensitivity detection as filesystem.
Requires optional dependency: pip install smbprotocol (or uv pip install -e ".[shares]").
"""

import os
import tempfile
from pathlib import Path
from typing import Any

from core.connector_registry import register
from core.crypto_audit import (
    collect_smb_crypto_facts,
    evaluate_strong_crypto,
    resolve_smb_connect_options,
)
from core.archives import (
    archive_temp_suffix,
    default_compressed_extensions,
    is_supported_archive,
    normalize_compressed_extensions,
    path_has_compressed_extension,
)

from connectors.filesystem_connector import (
    SUPPORTED_EXTENSIONS,
    _is_unread_encrypted_odf,
    _read_text_sample,
    _scan_sqlite_file_as_db,
    remote_read_barrier,
    scan_archive_at_path,
)
from core.content_type import (
    choose_effective_pdf_extension,
    choose_effective_rich_media_extension,
)

try:
    import smbclient

    _SMB_AVAILABLE = True
except ImportError:
    _SMB_AVAILABLE = False
    smbclient = None

SQLITE_EXTENSIONS = {".sqlite", ".sqlite3", ".db"}


def _normalize_extensions(extensions: Any) -> set[str]:
    if not extensions:
        return set(SUPPORTED_EXTENSIONS)
    exts = list(extensions) if isinstance(extensions, (list, set)) else [extensions]
    use_all = any(str(x).strip().lower() in ("*", "all", ".*") for x in exts)
    if use_all:
        return set(SUPPORTED_EXTENSIONS)
    return {e if e.startswith(".") else f".{e.lstrip('*')}" for e in exts}


class SMBConnector:
    """
    Connect to SMB/CIFS share (host FQDN or IP, share name, path). Credentials: user, password, optional domain.
    List files recursively, download to temp, run filesystem-style text extraction and scanner, save findings.
    """

    def __init__(
        self,
        target_config: dict[str, Any],
        scanner: Any,
        db_manager: Any,
        extensions: set[str] | list[str] | None = None,
        scan_sqlite_as_db: bool = True,
        sample_limit: int = 5,
        file_sample_max_chars: int = 12_000,
        file_passwords: dict[str, str] | None = None,
    ):
        self.config = target_config
        self.scanner = scanner
        self.db_manager = db_manager
        self.scan_sqlite_as_db = scan_sqlite_as_db
        self.sample_limit = sample_limit
        self.file_sample_max_chars = int(file_sample_max_chars)
        self.extensions = _normalize_extensions(extensions)
        self.file_passwords = file_passwords or {}
        self._session_registered = False
        fs_opts = target_config.get("file_scan") or {}
        self.scan_compressed = bool(fs_opts.get("scan_compressed"))
        self.max_inner_size = fs_opts.get("max_inner_size")
        self.max_members = fs_opts.get("max_members")
        self.max_total_uncompressed = fs_opts.get("max_total_uncompressed")
        self.max_expansion_ratio = fs_opts.get("max_expansion_ratio")
        self.compressed_extensions = normalize_compressed_extensions(
            fs_opts.get("compressed_extensions") or default_compressed_extensions()
        )
        # Planned: optional content-based type detection (magic bytes) to help
        # with renamed/cloaked files. Currently just wired from config; behaviour
        # remains extension-based until a future opt-in phase.
        self.use_content_type = bool(fs_opts.get("use_content_type", False))
        from core.licensing.augmented_scan import effective_rich_media_flags

        self.scan_rich_media_metadata, self.scan_image_ocr = effective_rich_media_flags(
            bool(fs_opts.get("scan_rich_media_metadata", False)),
            bool(fs_opts.get("scan_image_ocr", False)),
        )
        try:
            self.ocr_max_dimension = int(fs_opts.get("ocr_max_dimension", 2000))
        except (TypeError, ValueError):
            self.ocr_max_dimension = 2000
        self.ocr_max_dimension = max(256, min(8000, self.ocr_max_dimension))
        self.ocr_lang = str(fs_opts.get("ocr_lang") or "eng").strip() or "eng"
        self.scan_for_stego = bool(fs_opts.get("scan_for_stego", False))
        from core.rich_media_magic import IMAGE_EXTENSIONS, RICH_MEDIA_SCAN_EXTENSIONS

        if self.scan_rich_media_metadata:
            self.extensions = set(self.extensions) | set(RICH_MEDIA_SCAN_EXTENSIONS)
        elif self.scan_image_ocr:
            self.extensions = set(self.extensions) | set(IMAGE_EXTENSIONS)
        self._smb_session: Any = None

    def _save_crypto_controls_audit(self, target_name: str) -> None:
        """Opt-in strong-crypto validation after SMB session (Order 5 Phase 2d)."""
        if not self.config.get("_validate_crypto"):
            return
        if not hasattr(self.db_manager, "save_crypto_controls_audit"):
            return
        try:
            facts = collect_smb_crypto_facts(self._smb_session, self.config)
            result, details = evaluate_strong_crypto(facts)
            self.db_manager.save_crypto_controls_audit(
                target_name=target_name,
                connection_type="smb",
                strong_crypto_result=result.value,
                strong_crypto_details=details[:512],
                inferred_controls_summary=None,
            )
        except Exception:
            # Fail-soft: probe/persist errors never fail the scan.
            pass

    def _unc_path(self, *parts: str) -> str:
        host = self.config.get("host", "").strip()
        share = (self.config.get("share", "") or "").strip().replace("/", "\\")
        path = "\\".join(p for p in parts if p).replace("/", "\\")
        base = f"\\\\{host}\\{share}"
        if path:
            return base + "\\" + path.lstrip("\\")
        return base

    def run(self) -> None:
        if not _SMB_AVAILABLE:
            from core.extras_runtime import missing_optional_message

            self.db_manager.save_failure(
                self.config.get("name", "SMB"),
                "missing_optional_dependency",
                missing_optional_message(
                    subject="SMB/CIFS connector",
                    extra="shares",
                ),
            )
            return
        target_name = self.config.get("name", "SMB")
        from utils.audit_log_display import audit_log_target_label

        audit_name = audit_log_target_label(self.config, default="SMB")
        host = self.config.get("host", "").strip()
        if not host:
            self.db_manager.save_failure(
                target_name, "error", "Missing host (FQDN or IP)"
            )
            return
        user = self.config.get("user", self.config.get("username", ""))
        password = self.config.get("pass", self.config.get("password", ""))
        domain = self.config.get("domain", "")
        if domain and user and "\\" not in user:
            user = f"{domain}\\{user}"
        port = int(self.config.get("port", 445))
        share = (self.config.get("share", "") or "").strip()
        if not share:
            self.db_manager.save_failure(target_name, "error", "Missing share name")
            return
        path_in_share = (
            (self.config.get("path", "") or "").strip().replace("/", "\\").strip("\\")
        )
        recursive = self.config.get("recursive", True)
        from connectors.tcp_pin import HostResolutionPin
        from connectors.url_guard import (
            resolve_and_validate_outbound_url,
            target_allows_private,
        )

        # SSRF / NTLM-relay guard (#1715): reject non-global hosts unless
        # allow_private_networks. Bare host:port — do not use smb:// (not in
        # url_guard scheme allowlist). Pin DNS for the session so smbprotocol
        # cannot re-resolve after the guard (#1552 / #1586).
        err, pin_ips = resolve_and_validate_outbound_url(
            f"{host}:{port}",
            allow_private=target_allows_private(self.config),
            label="host",
        )
        if err:
            self.db_manager.save_failure(target_name, "error", err)
            return
        pin = HostResolutionPin(host, [str(ip) for ip in pin_ips]).install()
        try:
            self._run_registered_session(
                target_name,
                audit_name,
                user,
                password,
                port,
                path_in_share,
                recursive,
            )
        finally:
            pin.release()

    def _run_registered_session(
        self,
        target_name: str,
        audit_name: str,
        user: str,
        password: str,
        port: int,
        path_in_share: str,
        recursive: bool,
    ) -> None:
        host = self.config.get("host", "").strip()
        try:
            session_kwargs: dict[str, Any] = {
                "server": host,
                "username": user,
                "password": password,
                "port": port,
            }
            encrypt, require_signing = resolve_smb_connect_options(self.config)
            if encrypt is not None:
                session_kwargs["encrypt"] = encrypt
            if require_signing is not None:
                session_kwargs["require_signing"] = require_signing
            self._smb_session = smbclient.register_session(**session_kwargs)
            self._session_registered = True
        except Exception as e:
            self.db_manager.save_failure(target_name, "auth_failed", str(e))
            return
        self._save_crypto_controls_audit(target_name)
        root_unc = (
            self._unc_path(path_in_share) if path_in_share else self._unc_path("")
        )
        try:
            if recursive:
                # Materialize inside the guard: walk() is lazy and a connection
                # error would otherwise escape run() during iteration (#1447).
                walker = list(
                    smbclient.walk(
                        root_unc,
                        port=port,
                        # walk() swallows directory errors unless onerror is
                        # set; record them so a denied path is never 'clean'.
                        onerror=lambda err: self.db_manager.save_failure(
                            target_name, "permission_denied", str(err)
                        ),
                    )
                )
            else:
                entries = list(smbclient.scandir(root_unc, port=port))
                files = [e.name for e in entries if e.is_file()]
                walker = [(root_unc, [], files)]
        except Exception as e:
            self.db_manager.save_failure(target_name, "unreachable", str(e))
            return

        def _save_read_failure(reason: str, detail: str) -> None:
            self.db_manager.save_failure(target_name, reason, detail)

        for dirpath, _dirnames, filenames in walker:
            for filename in filenames:
                ext = Path(filename).suffix.lower()
                if ext not in self.extensions and not (
                    self.scan_compressed
                    and path_has_compressed_extension(
                        Path(filename), self.compressed_extensions
                    )
                ):
                    continue
                unc_file = dirpath + "\\" + filename
                try:
                    with smbclient.open_file(unc_file, mode="rb", port=port) as f:
                        content = f.read()
                except Exception as e:
                    self.db_manager.save_failure(
                        target_name, "permission_denied", f"{unc_file}: {e}"
                    )
                    continue
                if self.scan_sqlite_as_db and ext in SQLITE_EXTENSIONS:
                    fd, temp_path = tempfile.mkstemp(suffix=ext)
                    reasons: set[str] = set()
                    on_read_barrier = remote_read_barrier(
                        _save_read_failure, unc_file, temp_path, reasons
                    )
                    try:
                        os.write(fd, content)
                        os.close(fd)
                        for finding in _scan_sqlite_file_as_db(
                            Path(temp_path),
                            self.scanner,
                            self.sample_limit,
                            on_read_barrier=on_read_barrier,
                        ):
                            self.db_manager.save_finding(
                                "filesystem",
                                target_name=target_name,
                                path=dirpath,
                                file_name=finding["file_name"],
                                data_type=finding["data_type"],
                                sensitivity_level=finding["sensitivity_level"],
                                pattern_detected=finding["pattern_detected"],
                                norm_tag=finding["norm_tag"],
                                ml_confidence=finding["ml_confidence"],
                            )
                    finally:
                        try:
                            os.unlink(temp_path)
                        except Exception:
                            pass
                    continue
                if self.scan_compressed and path_has_compressed_extension(
                    Path(filename), self.compressed_extensions
                ):
                    fd, temp_path = tempfile.mkstemp(
                        suffix=archive_temp_suffix(
                            filename, ext, self.compressed_extensions
                        )
                    )
                    try:
                        os.write(fd, content)
                        os.close(fd)
                        p = Path(temp_path)
                        if is_supported_archive(p, exts=self.compressed_extensions):
                            scan_archive_at_path(
                                archive_path=p,
                                archive_display_name=filename,
                                target_name=target_name,
                                path_display=dirpath,
                                scanner=self.scanner,
                                db_manager=self.db_manager,
                                extensions=self.extensions,
                                max_inner_size=self.max_inner_size,
                                max_members=self.max_members,
                                max_total_uncompressed=self.max_total_uncompressed,
                                max_expansion_ratio=self.max_expansion_ratio,
                                file_passwords=self.file_passwords,
                                file_sample_max_chars=self.file_sample_max_chars,
                                rich_media_metadata=self.scan_rich_media_metadata,
                                scan_image_ocr=self.scan_image_ocr,
                                ocr_max_dimension=self.ocr_max_dimension,
                                ocr_lang=self.ocr_lang,
                                scan_for_stego=self.scan_for_stego,
                                use_content_type=self.use_content_type,
                                audit_log_name=audit_name,
                            )
                    finally:
                        try:
                            os.unlink(temp_path)
                        except Exception:
                            pass
                    continue
                fd, temp_path = tempfile.mkstemp(suffix=ext)
                reasons: set[str] = set()
                on_read_barrier = remote_read_barrier(
                    _save_read_failure, unc_file, temp_path, reasons
                )
                try:
                    os.write(fd, content)
                    os.close(fd)
                    # Optional: when use_content_type is enabled, use shared helper for the narrow
                    # PDF-only slice (mirrors filesystem behaviour for renamed PDFs on shares).
                    effective_ext = choose_effective_pdf_extension(
                        ext, self.use_content_type, Path(temp_path)
                    )
                    effective_ext = choose_effective_rich_media_extension(
                        effective_ext, self.use_content_type, Path(temp_path)
                    )
                    text = _read_text_sample(
                        Path(temp_path),
                        effective_ext,
                        self.file_sample_max_chars,
                        self.file_passwords,
                        rich_media_metadata=self.scan_rich_media_metadata,
                        scan_image_ocr=self.scan_image_ocr,
                        ocr_max_dimension=self.ocr_max_dimension,
                        ocr_lang=self.ocr_lang,
                        scan_for_stego=self.scan_for_stego,
                        on_read_barrier=on_read_barrier,
                        max_inner_size=self.max_inner_size,
                        max_members=self.max_members,
                        max_total_uncompressed=self.max_total_uncompressed,
                        max_expansion_ratio=self.max_expansion_ratio,
                    )
                    if _is_unread_encrypted_odf(effective_ext, text, reasons):
                        continue
                    res = self.scanner.scan_file_content(text, Path(unc_file))
                    if res is None:
                        continue
                    self.db_manager.save_finding(
                        "filesystem",
                        target_name=target_name,
                        path=dirpath,
                        file_name=filename,
                        data_type=ext.replace(".", "").upper(),
                        sensitivity_level=res["sensitivity_level"],
                        pattern_detected=res["pattern_detected"],
                        norm_tag=res.get("norm_tag", ""),
                        ml_confidence=res.get("ml_confidence", 0),
                    )
                finally:
                    try:
                        os.unlink(temp_path)
                    except Exception:
                        pass


# Always register so YAML resolves; run() fails with named extra (#1402).
register("smb", SMBConnector, ["name", "host", "share"])
register("cifs", SMBConnector, ["name", "host", "share"])
