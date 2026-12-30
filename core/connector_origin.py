"""
Connector origin mapping: closed table that translates a connector ``type`` into
a human-readable label and an optional family (only "cloud" for always-cloud services).

This module is pure (no DB, no I/O) and imported by the engine, API and report generator.
"""

from dataclasses import dataclass
from typing import Any


CLOUD_FAMILY = "cloud"

# Closed table: type -> (family, label)
# Family is "cloud" only for types that are ALWAYS a cloud service.
# object_storage, api, rest are NOT cloud: the same type can be internal.
_ORIGINS: dict[str, tuple[str | None, str]] = {
    "sharepoint_online": (CLOUD_FAMILY, "Microsoft 365"),
    "exchange_online": (CLOUD_FAMILY, "Microsoft 365"),
    "powerbi": (CLOUD_FAMILY, "Power BI"),
    "dataverse": (CLOUD_FAMILY, "Dataverse"),
    "powerapps": (CLOUD_FAMILY, "Power Apps"),
    "hubspot": (CLOUD_FAMILY, "HubSpot"),
    "datadog": (CLOUD_FAMILY, "Datadog"),
    "snowflake": (CLOUD_FAMILY, "Snowflake"),
    "object_storage": (None, "Object storage"),
    "filesystem": (None, "Filesystem"),
    "smb": (None, "SMB"),
    "cifs": (None, "CIFS"),
    "nfs": (None, "NFS"),
    "webdav": (None, "WebDAV"),
    "sharepoint": (None, "SharePoint (on-premises)"),
    "api": (None, "API"),
    "rest": (None, "REST API"),
    "database": (None, "Database"),
    "postgresql": (None, "PostgreSQL"),
    "mysql": (None, "MySQL"),
    "mariadb": (None, "MariaDB"),
    "mssql": (None, "SQL Server"),
    "oracle": (None, "Oracle"),
    "sqlite": (None, "SQLite"),
    "mongodb": (None, "MongoDB"),
    "redis": (None, "Redis"),
}


@dataclass(frozen=True)
class ConnectorOrigin:
    """Origin information for a connector type."""

    connector_type: str  # normalized type (lowercase, stripped)
    connector_family: str | None  # "cloud" or None
    connector_label: str  # human-readable label from the closed table


def origin_for_type(connector_type: Any) -> ConnectorOrigin | None:
    """Return ConnectorOrigin for a registered type, or None if unknown/invalid.

    Normalizes the input: str -> lowercased, stripped. Non-str, empty, or
    unregistered types return None.
    """
    if not isinstance(connector_type, str):
        return None
    normalized = connector_type.strip().lower()
    if not normalized:
        return None
    entry = _ORIGINS.get(normalized)
    if entry is None:
        return None
    family, label = entry
    return ConnectorOrigin(
        connector_type=normalized,
        connector_family=family,
        connector_label=label,
    )


def with_origin(
    rows: list[dict], origins: dict[str, ConnectorOrigin | None]
) -> list[dict]:
    """Return copies of rows with connector_type, connector_family, connector_label appended.

    The three fields are added at the END, in the order of ORIGIN_FIELDS.
    Rows whose target_name is not in origins, or has a None origin, get None for
    all three fields. The input list is not mutated.
    """
    result: list[dict] = []
    for row in rows:
        target_name = row.get("target_name")
        origin = origins.get(target_name) if target_name is not None else None
        new_row = dict(row)
        if origin is not None:
            new_row["connector_type"] = origin.connector_type
            new_row["connector_family"] = origin.connector_family
            new_row["connector_label"] = origin.connector_label
        else:
            new_row["connector_type"] = None
            new_row["connector_family"] = None
            new_row["connector_label"] = None
        result.append(new_row)
    return result


ORIGIN_FIELDS = ("connector_type", "connector_family", "connector_label")
