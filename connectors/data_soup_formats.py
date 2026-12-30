"""
Tier-1 "data soup" text extraction for additional file formats (see PLAN_ADDITIONAL_DATA_SOUP_FORMATS.md).

Optional dependencies: ``pyarrow``, ``fastavro``, ``dbfread`` (install ``pip install -e ".[dataformats]"``).
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from collections.abc import Callable
from pathlib import Path

from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
    ZipMemberBudgetExceeded,
    ZipMemberReadFailure,
    read_zip_member_bounded,
    zip_lzma_dict_ceiling,
)

# Per-member cap for EPUB chapters; same default as other ZIP-based documents.
DEFAULT_MAX_EPUB_MEMBER_SIZE = 200 * 1024 * 1024


# The OPF is a small manifest; the href regex must not scan 200 MiB of it (#2586).
_MAX_OPF_SCAN_BYTES = 2 * 1024 * 1024


def sample_epub_text(
    path: Path,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None = None,
    max_member_size: int = DEFAULT_MAX_EPUB_MEMBER_SIZE,
) -> str:
    """OCF EPUB: read XHTML/HTML members from the ZIP; strip tags; bounded.

    Members are read with the shared bounded reader (#2288): a member that
    inflates past its declared size or *max_member_size* records
    ``archive_budget_exceeded`` and stops the file; any other member error
    records its reason and the next member is read.
    """

    def record(reason: str, detail: str) -> None:
        if on_read_barrier is not None:
            on_read_barrier(reason, f"{path.name}|{detail}")

    def read_member(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes | None:
        name = info.filename
        try:
            return read_zip_member_bounded(
                z,
                info,
                max_member_size,
                max_dict_size=zip_lzma_dict_ceiling(max_member_size),
            )
        except ZipMemberBudgetExceeded:
            record(
                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                f"{name}: inflated past its declared size or the member limit "
                f"(declared file_size={info.file_size}, limit={max_member_size})",
            )
            raise
        except ZipMemberReadFailure as e:
            record(e.reason, f"{name}: {e.detail}")
            return None

    parts: list[str] = []
    total = 0
    try:
        z = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as e:
        record(SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, f"{type(e).__name__}: {e}")
        return ""
    try:
        with z:
            # infolist, not namelist: a name may repeat, and a lookup by name
            # would read only the last entry.
            by_name: dict[str, list[zipfile.ZipInfo]] = {}
            for info in z.infolist():
                by_name.setdefault(info.filename, []).append(info)
            # Optional: follow container.xml for OPF path (fallback: scan all html/xhtml)
            opf_names = [n for n in by_name if n.lower().endswith(".opf")]
            html_names = [
                n
                for n in by_name
                if n.lower().endswith((".xhtml", ".html", ".htm"))
                and "META-INF" not in n.replace("\\", "/").split("/")
            ]
            to_read = html_names
            if not to_read and opf_names:
                opf_raw = read_member(z, by_name[opf_names[0]][-1])
                if opf_raw is not None:
                    if len(opf_raw) > _MAX_OPF_SCAN_BYTES:
                        record(
                            SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                            f"{opf_names[0]}: OPF larger than "
                            f"{_MAX_OPF_SCAN_BYTES} bytes, only the start is read",
                        )
                    opf_xml = opf_raw[:_MAX_OPF_SCAN_BYTES].decode(
                        "utf-8", errors="replace"
                    )
                    # spine itemrefs -> hrefs (lightweight; namespaces vary).
                    # Resolve each href relative to the OPF's own directory
                    # first (EPUB hrefs are OPF-relative paths); fall back to
                    # an unambiguous basename match only when exactly one
                    # archive member shares that basename. This keeps href
                    # "1.xhtml" from pulling an unrelated "ch11.xhtml" that
                    # merely ends with it, and keeps two different
                    # directories that share a basename (e.g. "A/ch1.xhtml"
                    # vs "B/ch1.xhtml") from colliding into one member.
                    opf_dir = posixpath.dirname(opf_names[0])
                    by_base: dict[str, list[str]] = {}
                    for n in by_name:
                        by_base.setdefault(n.split("/")[-1], []).append(n)
                    for i, m in enumerate(
                        re.finditer(
                            r'href\s*=\s*["\']([^"\']+\.(?:xhtml|html|htm))["\']',
                            opf_xml,
                            re.I,
                        )
                    ):
                        if i >= 2000 or len(to_read) >= 200:
                            break
                        href_raw = m.group(1)
                        resolved = posixpath.normpath(posixpath.join(opf_dir, href_raw))
                        n: str | None = None
                        if resolved in by_name:
                            n = resolved
                        else:
                            candidates = by_base.get(href_raw.split("/")[-1])
                            if candidates is not None and len(candidates) == 1:
                                n = candidates[0]
                        if n is not None:
                            to_read.append(n)
            for info in [i for n in to_read for i in by_name[n]][:200]:
                if total >= max_chars:
                    break
                low = info.filename.lower()
                if low.endswith(".opf"):
                    continue
                data = read_member(z, info)
                if data is None:
                    continue
                raw = data.decode("utf-8", errors="replace")
                # Strip tags; keep text nodes roughly
                text = re.sub(r"<[^>]+>", " ", raw)
                text = re.sub(r"\s+", " ", text).strip()
                if text:
                    parts.append(text)
                    total += len(text)
    except ZipMemberBudgetExceeded:
        return ""  # recorded by read_member; the file is not read further
    except Exception as e:
        # Not a member decompression error (those are handled per member):
        # recorded, never dropped silently, and the scan goes on.
        record(SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, f"{type(e).__name__}: {e}")
        return ""
    out = " ".join(parts)
    return out[:max_chars]


def sample_parquet_text(
    path: Path,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None = None,
) -> str:
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    pf = pq.ParquetFile(path)
    parts: list[str] = [str(pf.schema_arrow)[:800]]
    if pf.num_row_groups > 0:
        table = pf.read_row_group(0)
        parts.append(str(table.slice(0, 48).to_pydict()))
    return " ".join(parts)[:max_chars]


def sample_feather_text(
    path: Path,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None = None,
) -> str:
    import pyarrow.feather as feather  # type: ignore[import-untyped]

    t = feather.read_table(path)
    return str(t.slice(0, 50).to_pydict())[:max_chars]


def sample_orc_text(
    path: Path,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None = None,
) -> str:
    import pyarrow.orc as orc  # type: ignore[import-untyped]

    with orc.ORCFile(path) as f:
        t = f.read()
    return str(t.slice(0, 50).to_pydict())[:max_chars]


def sample_avro_text(
    path: Path,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None = None,
) -> str:
    import fastavro  # type: ignore[import-untyped]

    with open(path, "rb") as fo:
        reader = fastavro.reader(fo)
        schema = str(reader.schema)[:800]
        rows: list[str] = []
        for i, rec in enumerate(reader):
            rows.append(str(rec)[:400])
            if i >= 24:
                break
        return (schema + " " + " ".join(rows))[:max_chars]


def sample_dbf_text(
    path: Path,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None = None,
) -> str:
    from dbfread import DBF  # type: ignore[import-untyped]

    table = DBF(
        str(path),
        encoding="utf-8",
        ignore_missing_memofile=True,
        char_decode_errors="replace",
    )
    field_names = [str(getattr(f, "name", f)) for f in table.fields[:80]]
    parts: list[str] = [" ".join(field_names)]
    for i, rec in enumerate(table):
        parts.append(" ".join(str(v) for v in rec.values())[:500])
        if i >= 40:
            break
    return " ".join(parts)[:max_chars]
