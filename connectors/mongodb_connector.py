"""
Optional MongoDB connector: connect, list collections, sample documents, run detector, save_finding.
Register as type 'mongodb'. Install: pip install pymongo
Config target: type: database, driver: mongodb, host, port, database (and optional user/pass).
"""

from collections.abc import Iterator
from typing import Any
from urllib.parse import quote
import json

try:
    from bson.errors import InvalidBSON  # type: ignore[import-not-found]
    from pymongo import MongoClient  # type: ignore[import-not-found]
    from pymongo.errors import ServerSelectionTimeoutError  # type: ignore[import-not-found]

    _MONGO_AVAILABLE = True
except ImportError:
    _MONGO_AVAILABLE = False
    MongoClient: Any = None  # type: ignore[no-redef]

    class ServerSelectionTimeoutError(Exception):  # type: ignore[no-redef]
        """Never raised without pymongo; keeps the except clause valid."""

    class InvalidBSON(Exception):  # type: ignore[no-redef]
        """Never raised without pymongo; keeps the except clause valid."""


from core.connector_registry import register
from core.crypto_audit import (
    collect_mongodb_crypto_facts,
    evaluate_strong_crypto,
    infer_controls_from_identifiers,
    resolve_nosql_tls_connect_options,
)
from connectors.inventory_details import build_mongodb_inventory_details
from connectors.sample_value_dedup import (
    SAMPLE_VALUE_JOIN_SEPARATOR,
    resolve_fetch_row_budget,
)
from connectors.sql_sampling import resolve_sql_sample_limit
from core.suggested_review import (
    SUGGESTED_REVIEW_PATTERN,
    augment_low_id_like_for_persist,
)


_MONGO_UNAUTHORIZED = 13
_MAX_VALUE_CHARS = 500
# Documents that use data as keys can hold any number of distinct field paths.
_MAX_FIELDS_PER_COLLECTION = 1000


def _is_data_key(key: str) -> bool:
    """True for a key that looks like a value (e-mail, document, phone number)."""
    return "@" in key or sum(ch.isdigit() for ch in key) >= 6


def _iter_leaf_fields(value: Any, path: str = "") -> Iterator[tuple[str, Any, bool]]:
    """Yield ``(dotted path, scalar, is_key_text)``.

    List items share the path of their list. A key that is itself data becomes
    ``*`` in the path, and its text is yielded so that it is still scanned.
    """
    if isinstance(value, dict) and (value or not path):
        for k, v in value.items():
            if not path and k.startswith("_") and k != "_id":
                continue
            # Generated ObjectIds hold no personal data; natural keys may.
            if k == "_id" and type(v).__name__ == "ObjectId":
                continue
            is_data = _is_data_key(k)
            segment = "*" if is_data else k
            child = f"{path}.{segment}" if path else segment
            if is_data:
                yield child, k, True
            yield from _iter_leaf_fields(v, child)
    elif isinstance(value, (list, tuple)) and value:
        for item in value:
            yield from _iter_leaf_fields(item, path)
    else:
        yield path, None if isinstance(value, (dict, list, tuple)) else value, False


class MongoDBConnector:
    """Scan MongoDB: list collections, sample docs, detect sensitive field names and sample values."""

    def __init__(
        self,
        target_config: dict[str, Any],
        scanner: Any,
        db_manager: Any,
        sample_limit: int = 5,
        detection_config: dict[str, Any] | None = None,
    ):
        self.config = target_config
        self.scanner = scanner
        self.db_manager = db_manager
        self.sample_limit = sample_limit
        self.detection_config = detection_config or {}
        self._client = None
        self._tls_enabled = False
        self._dns_pin = None

    def connect(self) -> None:
        if not _MONGO_AVAILABLE:
            from core.extras_runtime import missing_optional_message

            raise RuntimeError(
                missing_optional_message(
                    subject="MongoDB connector",
                    extra="nosql",
                )
            )
        host = self.config.get("host", "localhost")
        port = int(self.config.get("port", 27017))
        from .tcp_pin import HostResolutionPin
        from .url_guard import resolve_and_validate_outbound_url, target_allows_private

        # SSRF guard (#1559): bare host:port — do not use tcp:// (not in allowlist).
        # Capture validated IPs for TCP pin (#1586) so pymongo cannot re-resolve
        # to a different peer after the guard.
        err, pin_ips = resolve_and_validate_outbound_url(
            f"{host}:{port}",
            allow_private=target_allows_private(self.config),
            label="host",
        )
        if err:
            raise ValueError(err)
        user = self.config.get("user") or self.config.get("username")
        password = self.config.get("pass") or self.config.get("password")
        database = self.config.get("database", "test")
        if user and password:
            # URL-encode credentials so @, :, /, # in password do not break URI parsing
            user_enc = quote(str(user), safe="")
            password_enc = quote(str(password), safe="")
            uri = f"mongodb://{user_enc}:{password_enc}@{host}:{port}/{database}"
        else:
            uri = f"mongodb://{host}:{port}"
        connect_s = max(1, int(self.config.get("connect_timeout_seconds", 25)))
        read_s = max(1, int(self.config.get("read_timeout_seconds", 90)))
        tls_enabled, sslmode_posture, _cert = resolve_nosql_tls_connect_options(
            self.config
        )
        self._tls_enabled = bool(tls_enabled)
        client_kwargs: dict[str, Any] = {
            "serverSelectionTimeoutMS": connect_s * 1000,
            "connectTimeoutMS": connect_s * 1000,
            "socketTimeoutMS": read_s * 1000,
            # Stay on the guarded seed. Replica-set discovery would dial peers
            # the SSRF check never saw.
            "directConnection": True,
        }
        if tls_enabled:
            client_kwargs["tls"] = True
            # require / prefer → encrypted without full CA/hostname verify.
            if sslmode_posture in ("require", "prefer", "allow"):
                client_kwargs["tlsAllowInvalidCertificates"] = True
        # Pin before MongoClient so pool connect/reconnect uses guard IPs;
        # URI keeps hostname for TLS server_hostname (#1586).
        pin = HostResolutionPin(str(host), [str(ip) for ip in pin_ips]).install()
        self._dns_pin = pin
        try:
            self._client = MongoClient(uri, **client_kwargs)
            self._db = self._client[database]
        except Exception:
            pin.release()
            self._dns_pin = None
            raise

    def close(self) -> None:
        if self._client:
            try:
                self._client.close()
            except Exception:
                # Best-effort close: ignore client shutdown errors.
                pass
            self._client = None
        pin = getattr(self, "_dns_pin", None)
        if pin is not None:
            pin.release()
            self._dns_pin = None

    def run(self) -> None:
        from utils.audit_log_display import audit_log_target_label

        target_name = self.config.get("name", "mongodb")
        audit_name = audit_log_target_label(self.config, default="mongodb")
        if not _MONGO_AVAILABLE:
            from core.extras_runtime import missing_optional_message

            # Not "unreachable": the RC sentinel must not read a missing extra as
            # a lab target that is down (maestro#91).
            self.db_manager.save_failure(
                target_name,
                "missing_optional_dependency",
                missing_optional_message(subject="MongoDB connector", extra="nosql"),
            )
            return
        try:
            self.connect()
        except Exception as e:
            self.db_manager.save_failure(target_name, "unreachable", str(e))
            return
        identifier_names: list[str] = []
        try:
            from utils.logger import log_connection

            log_connection(audit_name, "mongodb", self.config.get("host", "localhost"))
            self._save_inventory_snapshot(target_name)
            self._save_crypto_controls_audit(target_name)
            distinct_cap = resolve_sql_sample_limit(int(self.sample_limit))
            fetch_budget = resolve_fetch_row_budget(distinct_cap)
            for coll_name in self._db.list_collection_names():
                try:
                    self._scan_collection(
                        target_name,
                        audit_name,
                        coll_name,
                        distinct_cap,
                        fetch_budget,
                        identifier_names,
                    )
                except ServerSelectionTimeoutError:
                    # Server gone: every other collection would wait and fail too.
                    raise
                except InvalidBSON:
                    # Its message names the field, and a field name can be data.
                    self.db_manager.save_failure(
                        target_name, "error", f"{coll_name}: InvalidBSON"
                    )
                except Exception as e:
                    denied = getattr(e, "code", None) == _MONGO_UNAUTHORIZED
                    self.db_manager.save_failure(
                        target_name,
                        "permission_denied" if denied else "error",
                        f"{coll_name}: {e}",
                    )
        except Exception as e:
            self.db_manager.save_failure(target_name, "error", str(e))
        finally:
            # Best-effort even when mid-loop sampling/detection raises.
            self._save_inferred_controls_summary(target_name, identifier_names)
            self.close()

    def _scan_collection(
        self,
        target_name: str,
        audit_name: str,
        coll_name: str,
        distinct_cap: int,
        fetch_budget: int,
        identifier_names: list[str],
    ) -> None:
        """Sample one collection and scan each field with its own values only."""
        field_values: dict[str, list[str]] = {}
        # Separate room, so that key text cannot crowd out the values.
        key_texts: dict[str, list[str]] = {}
        fields_cut = False
        read_error: Exception | None = None
        try:
            for doc in self._db[coll_name].find().limit(fetch_budget):
                for path, value, is_key_text in _iter_leaf_fields(doc):
                    if path not in field_values:
                        if len(field_values) >= _MAX_FIELDS_PER_COLLECTION:
                            fields_cut = True
                            continue
                        field_values[path] = []
                    if value is None:
                        continue
                    bucket = (
                        key_texts.setdefault(path, [])
                        if is_key_text
                        else field_values[path]
                    )
                    if len(bucket) >= distinct_cap:
                        continue
                    sv = str(value)[:_MAX_VALUE_CHARS]
                    if sv not in bucket:
                        bucket.append(sv)
        except Exception as e:
            # Examine what was read before it; the caller records the failure (#2711).
            read_error = e
        identifier_names.extend(field_values)
        if fields_cut:
            self.db_manager.save_failure(
                target_name,
                "limit_reached",
                f"{coll_name}: field cap reached ({_MAX_FIELDS_PER_COLLECTION}), "
                "other fields not scanned",
            )
        for key, values in field_values.items():
            res = self.scanner.scan_column(
                key, SAMPLE_VALUE_JOIN_SEPARATOR.join(key_texts.get(key, []) + values)
            )
            res = augment_low_id_like_for_persist(res, key, self.detection_config)
            if (
                res["sensitivity_level"] == "LOW"
                and res.get("pattern_detected") != SUGGESTED_REVIEW_PATTERN
            ):
                continue
            self.db_manager.save_finding(
                source_type="database",
                target_name=target_name,
                server_ip=self.config.get("host", "localhost"),
                engine_details="mongodb",
                schema_name="",
                table_name=coll_name,
                column_name=key,
                data_type="document",
                sensitivity_level=res["sensitivity_level"],
                pattern_detected=res["pattern_detected"],
                norm_tag=res.get("norm_tag", ""),
                ml_confidence=res.get("ml_confidence", 0),
            )
            try:
                from utils.logger import log_finding

                log_finding(
                    "database",
                    audit_name,
                    f"{coll_name}.{key}",
                    res["sensitivity_level"],
                    res["pattern_detected"],
                )
            except Exception:
                # Finding log is optional telemetry and must not fail the connector flow.
                continue
        if read_error is not None:
            raise read_error

    def _save_inferred_controls_summary(
        self, target_name: str, identifier_names: list[str]
    ) -> None:
        """Phase 3: attach count-by-category inference to the crypto audit row."""
        if not self.config.get("_validate_crypto"):
            return
        if not hasattr(self.db_manager, "update_crypto_controls_inferred_summary"):
            return
        try:
            summary = infer_controls_from_identifiers(identifier_names)
            if not summary:
                return
            self.db_manager.update_crypto_controls_inferred_summary(
                target_name, summary
            )
        except Exception:
            # Fail-soft: inference never fails the scan.
            pass

    def _save_crypto_controls_audit(self, target_name: str) -> None:
        """Opt-in strong-crypto validation after connect (Order 5 Phase 2c)."""
        if not self.config.get("_validate_crypto"):
            return
        if not hasattr(self.db_manager, "save_crypto_controls_audit"):
            return
        if not self._client:
            return
        try:
            facts = collect_mongodb_crypto_facts(self._client, self.config)
            result, details = evaluate_strong_crypto(facts)
            self.db_manager.save_crypto_controls_audit(
                target_name=target_name,
                connection_type="mongodb",
                strong_crypto_result=result.value,
                strong_crypto_details=details[:512],
                inferred_controls_summary=None,
            )
        except Exception:
            # Fail-soft: probe/persist errors never fail the scan.
            pass

    def _save_inventory_snapshot(self, target_name: str) -> None:
        """Persist one MongoDB inventory row (best effort; must not break scanning)."""
        if not hasattr(self.db_manager, "save_data_source_inventory"):
            return
        product_version = None
        raw_details: dict[str, dict[str, str]] = {
            "executive": {"driver": "mongodb"},
            "technical": {},
        }
        try:
            info = self._db.command("buildInfo")
            product_version = str(info.get("version", "") or "") or None
            details = build_mongodb_inventory_details(info)
            raw_details["executive"].update(details.get("executive") or {})
            raw_details["technical"].update(details.get("technical") or {})
        except Exception as e:
            # Probe is optional; preserve scan flow when buildInfo is unavailable.
            raw_details["technical"]["version_probe_error"] = str(e)[:200]
        if self._tls_enabled or self.config.get("tls"):
            transport = "tls=enabled"
        else:
            transport = "tls=disabled"
        raw_details["executive"]["transport_hint"] = transport
        try:
            self.db_manager.save_data_source_inventory(
                target_name=target_name,
                source_type="database",
                product="mongodb",
                product_version=product_version,
                protocol_or_api_version="mongodb",
                transport_security=transport,
                raw_details=json.dumps(raw_details, ensure_ascii=False),
            )
        except Exception:
            # Inventory snapshot is best-effort; keep scan flow resilient.
            return


# Always register so YAML with driver: mongodb resolves; connect() errors if pymongo is missing.
register("mongodb", MongoDBConnector, ["name", "type"])
