"""
Single report generator: reads database_findings, filesystem_findings, scan_failures from LocalDBManager
for a session; produces Excel with sheets "Report info" (session + about), "Database findings",
optional "Suggested review (LOW)" (SUGGESTED_REVIEW_ID_LIKE rows), etc.,
and heatmap image (sensitivity/risk) with about footer. Returns path to Excel file.

Branding: if api/static/mascot/data_boar_mascote_color_full.png exists, a small mascot is embedded
in the Report info sheet (cell D1, 48×48 px) and in the heatmap PNG (lower-right corner, 8% size).
The heatmap PNG is also embedded in the "Heatmap data" sheet (below the table, no overlap), scaled
to fit letter/A4 when printed (fit to one page).

Structure: generate_report() delegates all sheet writing to _write_excel_sheets() and helpers
(_build_report_info, _build_executive_summary_rows, etc.). Keep sheet logic in those helpers
so branches stay in sync with main and merge conflicts are avoided (see CONTRIBUTING.md).
"""

import copy
import importlib.util
import json
import logging
import re
import sys
from collections import defaultdict
from functools import wraps
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from openpyxl.drawing.image import Image as OpenpyxlImage
from openpyxl.worksheet.properties import PageSetupProperties

from core.about import get_about_info
from core.aggregated_identification import run_aggregation
from core.database import failure_hint
from core.recommendations import split_patterns
from core.suggested_review import SUGGESTED_REVIEW_PATTERN
from report.dl_status import DL_NOT_RUN_FIELD, dl_not_run_reason, dl_not_run_text
from report.excel_sanitizer import excel_safe_dataframe
from report.excel_sanitizer import excel_sanitize_cell
from report.scan_evidence import write_scan_evidence_artifacts

_logger = logging.getLogger(__name__)


def _heatmap_path_under_output_dir(heatmap_path: str, output_dir: str) -> Path | None:
    """
    Return a heatmap file that already exists under output_dir, matched by basename.

    Does not resolve the caller-supplied path (CodeQL py/path-injection). Containment
    is directory listing plus relative_to (ADR-0049).
    """
    try:
        base = Path(output_dir).resolve()
    except OSError:
        return None
    if not base.is_dir():
        return None
    wanted = Path(heatmap_path).name
    try:
        for entry in base.iterdir():
            if entry.name != wanted or not entry.is_file():
                continue
            resolved = entry.resolve()
            resolved.relative_to(base)
            return resolved
    except (ValueError, OSError):
        return None
    return None


# Cross-ref aggregated sheet: first row explains sampling limits (FN-first; incomplete-data transparency).
_AGGREGATED_CROSSREF_SAMPLE_NOTE_ROW: dict[str, str] = {
    "Target": "— Sample / coverage note —",
    "Source": "",
    "Table / File": "",
    "Columns involved": "",
    "Categories": "",
    "Explanation": (
        "Esta aba resume combinações de categorias quasi-identificadoras com base em achados do escaneamento "
        "(amostras por coluna/arquivo, p.ex. sample_limit), não em uma auditoria exaustiva de todos os valores. "
        "Trate as linhas como risco possível/suggested review e confirme manualmente; ausência de linhas aqui não prova ausência de risco identificável. "
        "/ This sheet reflects sampled/incomplete scanning only—not a full-population audit; treat rows as possible risk (suggested review) and confirm manually."
    ),
}

# Mascot path for report branding (Excel Report info sheet and heatmap PNG)
_REPO_ROOT = Path(__file__).resolve().parent.parent
_MASCOT_PNG = (
    _REPO_ROOT / "api" / "static" / "mascot" / "data_boar_mascote_color_full.png"
)


def _mascot_path() -> Path | None:
    """Return path to mascot PNG for report branding, or None if not found."""
    if _MASCOT_PNG.exists():
        return _MASCOT_PNG
    return None


# Optional matplotlib/seaborn for heatmap (imports happen inside _create_heatmap).
_PLOT_AVAILABLE = (
    importlib.util.find_spec("matplotlib") is not None
    and importlib.util.find_spec("seaborn") is not None
)


_SENSITY_RANK = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}


def _excel_safe_sheet_title(title: str) -> str:
    """Return an Excel-safe worksheet title (max 31 chars, no []:*?/\\)."""
    invalid = set("[]:*?/\\")
    cleaned = "".join("-" if c in invalid else c for c in (title or "Sheet"))
    cleaned = cleaned.strip() or "Sheet"
    return cleaned[:31]


def _excel_sanitize_cell(value: object) -> object:
    """Compatibility shim for tests/importers; use shared report.excel_sanitizer."""
    return excel_sanitize_cell(value)


def _excel_safe_dataframe(data: Any) -> pd.DataFrame:
    """Compatibility shim for report writers and tests."""
    return excel_safe_dataframe(data)


_SPREADSHEET_FORMATS = frozenset({"xlsx", "ods"})
_SPREADSHEET_ENGINES = {"xlsx": "openpyxl", "ods": "odf"}


def spreadsheet_formats(config: dict | None) -> list[str]:
    """Return requested spreadsheet formats; default is ``xlsx`` only."""
    raw = (config or {}).get("report", {}).get("formats")
    if not isinstance(raw, list) or not raw:
        return ["xlsx"]
    out: list[str] = []
    for item in raw:
        key = str(item).strip().lower()
        if key in _SPREADSHEET_FORMATS and key not in out:
            out.append(key)
    return out or ["xlsx"]


def config_ensuring_spreadsheet_format(config: dict, fmt: str) -> dict:
    """Shallow-copy config so ``report.formats`` includes ``fmt`` (xlsx|ods)."""
    key = str(fmt).strip().lower()
    if key not in _SPREADSHEET_FORMATS:
        return config
    current = spreadsheet_formats(config)
    if key in current:
        return config
    report = dict(config.get("report") or {})
    report["formats"] = [*current, key]
    return {**config, "report": report}


def _format_inventory_details(details: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in sorted(details):
        value = details.get(key)
        if value is None:
            continue
        key_s = str(key).strip()
        value_s = str(value).replace("\n", " ").replace("\r", " ").strip()
        if not key_s or not value_s:
            continue
        parts.append(f"{key_s}={value_s}")
    return "; ".join(parts)


def _split_inventory_details(raw_details: object) -> tuple[str, str]:
    """
    Return (executive_details, technical_details) from persisted raw_details payload.

    Backward compatibility:
    - non-JSON payloads are treated as executive details;
    - JSON payloads without executive/technical keys are rendered as executive details.
    """
    raw = str(raw_details or "").strip()
    if not raw:
        return "", ""
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return raw, ""
    if not isinstance(payload, dict):
        return raw, ""
    executive_raw = payload.get("executive")
    technical_raw = payload.get("technical")
    executive_map = executive_raw if isinstance(executive_raw, dict) else {}
    technical_map = technical_raw if isinstance(technical_raw, dict) else {}
    if executive_map or technical_map:
        return _format_inventory_details(executive_map), _format_inventory_details(
            technical_map
        )
    return _format_inventory_details(payload), ""


_SHEET_TARGET_COVERAGE = "Target coverage"
_COVERAGE_COLUMNS = (
    "Target",
    "Source type",
    "Coverage",
    "Objects listed",
    "Objects scanned",
    "Objects not scanned",
    "Bytes not scanned",
    "Bytes not scanned (readable)",
    "Objects with unknown size",
    "Listing complete",
    "Not scanned by reason",
    "Limits disabled",
    "Note",
)
# Section 14, item 6, exact text fixed by revision 6c (R6c-4).
_COVERAGE_POSTURE = (
    "This report is evidence of what was read. It is not a legal conclusion and does not "
    "protect against fines."
)


def _readable_bytes(value: int) -> str:
    """Binary units with one decimal; below 1024, an integer with B (#2306, R6-6)."""
    if value < 1024:
        return f"{value} B"
    amount = value / 1024.0
    units = ("KiB", "MiB", "GiB", "TiB")
    index = 0
    while amount >= 1024.0 and index < len(units) - 1:
        amount /= 1024.0
        index += 1
    return f"{amount:.1f} {units[index]}"


def _coverage_int(block: dict, key: str) -> int:
    value = block.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _coverage_rows(inv_rows: list[dict], finding_targets: set[str]) -> list[dict]:
    """Rows of the "Target coverage" sheet (#2306, section 14): one per inventory row that
    carries the generic coverage block, whatever the connector type."""
    rows: list[dict] = []
    for inv in inv_rows:
        try:
            payload = json.loads(str(inv.get("raw_details") or ""))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        block = payload.get("executive") if isinstance(payload, dict) else None
        if not isinstance(block, dict) or block.get("coverage") not in (
            "complete",
            "partial",
        ):
            continue
        target = str(inv.get("target_name") or "")
        partial = block["coverage"] == "partial"
        not_scanned = _coverage_int(block, "objects_not_scanned")
        bytes_not = _coverage_int(block, "bytes_not_scanned")
        readable = _readable_bytes(bytes_not)
        reasons = block.get("not_scanned_by_reason")
        reasons = reasons if isinstance(reasons, dict) else {}
        reason_text = ", ".join(
            f"{k}={v}" for k, v in sorted(reasons.items()) if isinstance(v, int) and v
        )
        limits = block.get("limits_disabled")
        limits_text = (
            ", ".join(str(x) for x in limits) if isinstance(limits, list) else ""
        )
        listing_complete = block.get("listing_complete") is True
        note = ""
        if partial:
            if target in finding_targets:
                note = (
                    f"{not_scanned} objects ({readable}) were not scanned; findings "
                    "cover the scanned part only."
                )
            else:
                note = (
                    f"No findings in the scanned part only. {not_scanned} objects "
                    f"({readable}) were not scanned; this is not a clean result."
                )
            if not listing_complete:
                note += (
                    " Listing stopped before the end; the number of unlisted objects "
                    "is unknown."
                )
        rows.append(
            {
                "Target": target,
                "Source type": str(inv.get("source_type") or ""),
                "Coverage": "PARTIAL" if partial else "COMPLETE",
                "Objects listed": _coverage_int(block, "objects_listed"),
                "Objects scanned": _coverage_int(block, "objects_scanned"),
                "Objects not scanned": not_scanned,
                "Bytes not scanned": bytes_not,
                "Bytes not scanned (readable)": readable,
                "Objects with unknown size": _coverage_int(
                    block, "objects_unknown_size"
                ),
                "Listing complete": "yes" if listing_complete else "no",
                "Not scanned by reason": reason_text,
                "Limits disabled": limits_text,
                "Note": note,
            }
        )
    return rows


_SHEET_POSTGRES_POSTURE = "PostgreSQL exposure"
_POSTURE_COLUMNS = (
    "Target",
    "Kind",
    "Schema",
    "Object",
    "High findings",
    "Access exposure",
    "Policy risk",
    "SECURITY DEFINER exposed",
    "Vector column",
    "Text column",
    "Derived from PII",
    "V2 score",
    "V2 rows sampled",
    "V2 nearest row ids",
    "Bucket public",
    "Objects (sample)",
    "Bytes (sample)",
    "Status",
    "Note",
)
_POSTURE_NOTE = (
    "Catalog evidence read with the scan credential. 'public_readable' means row-level "
    "security is off or PUBLIC holds a grant: any role with access reads every row. It is "
    "internet exposure only where an API layer (for example Supabase PostgREST) serves the "
    "table. This report is evidence, not a legal conclusion."
)


def _fmt_posture_cell(value: object) -> str:
    if value is None:
        return ""
    if value is False:
        return "no"
    if value is True:
        return "yes"
    return str(value)


def _postgres_posture_rows(inv_rows: list[dict]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for inv in inv_rows:
        target = str(inv.get("target_name") or "")
        try:
            payload = json.loads(str(inv.get("raw_details") or ""))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        block = payload.get("postgres_posture")
        if not isinstance(block, dict):
            continue
        _exp_raw = block.get("exposure")
        exposure: dict[str, Any] = _exp_raw if isinstance(_exp_raw, dict) else {}
        _rag_raw = block.get("rag")
        rag: dict[str, Any] = _rag_raw if isinstance(_rag_raw, dict) else {}
        _stor_raw = block.get("storage")
        storage: dict[str, Any] = _stor_raw if isinstance(_stor_raw, dict) else {}
        partial = bool(block.get("partial_resume"))
        for t in exposure.get("tables") or []:
            if not isinstance(t, dict):
                continue
            rows.append(
                {
                    "Target": target,
                    "Kind": "table",
                    "Schema": t.get("schema", ""),
                    "Object": t.get("table", ""),
                    "High findings": t.get("high_findings", ""),
                    "Access exposure": _fmt_posture_cell(t.get("access_exposure_flag")),
                    "Policy risk": _fmt_posture_cell(t.get("policy_risk")),
                    "SECURITY DEFINER exposed": _fmt_posture_cell(
                        t.get("security_definer_exposed")
                    ),
                    "Vector column": "",
                    "Text column": "",
                    "Derived from PII": "",
                    "V2 score": "",
                    "V2 rows sampled": "",
                    "V2 nearest row ids": "",
                    "Bucket public": "",
                    "Objects (sample)": "",
                    "Bytes (sample)": "",
                    "Status": "",
                    "Note": "",
                }
            )
        for t in rag.get("tables") or []:
            if not isinstance(t, dict):
                continue
            rows.append(
                {
                    "Target": target,
                    "Kind": "rag_table",
                    "Schema": t.get("schema", ""),
                    "Object": t.get("table", ""),
                    "High findings": "",
                    "Access exposure": _fmt_posture_cell(t.get("access_exposure_flag")),
                    "Policy risk": _fmt_posture_cell(t.get("policy_risk")),
                    "SECURITY DEFINER exposed": "",
                    "Vector column": t.get("vector_column", ""),
                    "Text column": t.get("text_column", ""),
                    "Derived from PII": _fmt_posture_cell(t.get("derived_from_pii")),
                    "V2 score": t.get("v2_score", ""),
                    "V2 rows sampled": t.get("v2_rows_sampled", ""),
                    "V2 nearest row ids": ",".join(
                        str(x) for x in (t.get("v2_nearest_row_ids") or [])
                    ),
                    "Bucket public": "",
                    "Objects (sample)": "",
                    "Bytes (sample)": "",
                    "Status": "",
                    "Note": "",
                }
            )
        for b in storage.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            rows.append(
                {
                    "Target": target,
                    "Kind": "storage_bucket",
                    "Schema": "",
                    "Object": b.get("name", ""),
                    "High findings": "",
                    "Access exposure": "",
                    "Policy risk": "",
                    "SECURITY DEFINER exposed": "",
                    "Vector column": "",
                    "Text column": "",
                    "Derived from PII": "",
                    "V2 score": "",
                    "V2 rows sampled": "",
                    "V2 nearest row ids": "",
                    "Bucket public": _fmt_posture_cell(b.get("public")),
                    "Objects (sample)": b.get("object_count", ""),
                    "Bytes (sample)": _readable_bytes(int(b.get("total_bytes") or 0)),
                    "Status": "",
                    "Note": "",
                }
            )

        def _lens_row(kind: str, status: str, error: str | None, note: str) -> None:
            rows.append(
                {
                    "Target": target,
                    "Kind": "lens",
                    "Schema": "",
                    "Object": kind,
                    "High findings": "",
                    "Access exposure": "",
                    "Policy risk": "",
                    "SECURITY DEFINER exposed": "",
                    "Vector column": "",
                    "Text column": "",
                    "Derived from PII": "",
                    "V2 score": "",
                    "V2 rows sampled": "",
                    "V2 nearest row ids": "",
                    "Bucket public": "",
                    "Objects (sample)": "",
                    "Bytes (sample)": "",
                    "Status": status,
                    "Note": note,
                }
            )

        if exposure.get("status") == "unavailable":
            _lens_row(
                "exposure",
                "unavailable",
                exposure.get("error"),
                str(exposure.get("error") or ""),
            )
        if rag.get("status") == "unavailable":
            _lens_row(
                "rag", "unavailable", rag.get("error"), str(rag.get("error") or "")
            )
        if storage.get("status") == "unavailable":
            _lens_row(
                "storage",
                "unavailable",
                storage.get("error"),
                str(storage.get("error") or ""),
            )
        if exposure.get("truncated"):
            _lens_row("exposure", "", None, "truncated at 500")
        if rag.get("truncated"):
            _lens_row("rag", "", None, "truncated at 500")
        if storage.get("truncated"):
            _lens_row("storage", "", None, "truncated at 500")
        if partial:
            _lens_row(
                "scan",
                "",
                None,
                "resumed run: tables completed before the interruption are not in this sheet",
            )
    return rows


def _write_postgres_posture_sheet(writer: Any, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    posture_cols: list[str] = list(_POSTURE_COLUMNS)
    _excel_safe_dataframe(pd.DataFrame(rows, columns=posture_cols)).to_excel(
        writer, sheet_name=_SHEET_POSTGRES_POSTURE, index=False
    )
    if getattr(writer, "engine", None) == "openpyxl":
        try:
            ws = writer.sheets[_SHEET_POSTGRES_POSTURE]
            ws.cell(row=1, column=len(_POSTURE_COLUMNS) + 2, value=_POSTURE_NOTE)
        except Exception:
            pass


def _write_target_coverage_sheet(writer: Any, coverage_rows: list[dict]) -> None:
    if not coverage_rows:
        return
    coverage_cols: list[str] = list(_COVERAGE_COLUMNS)
    _excel_safe_dataframe(pd.DataFrame(coverage_rows, columns=coverage_cols)).to_excel(
        writer, sheet_name=_SHEET_TARGET_COVERAGE, index=False
    )
    if getattr(writer, "engine", None) != "openpyxl":
        return
    from openpyxl.styles import Font, PatternFill

    ws = writer.sheets[_SHEET_TARGET_COVERAGE]
    # Section 14, item 6: the posture text, beside the table (one blank column between).
    ws.cell(row=1, column=len(_COVERAGE_COLUMNS) + 2, value=_COVERAGE_POSTURE)
    col = _COVERAGE_COLUMNS.index("Coverage") + 1
    alert = PatternFill(fill_type="solid", start_color="FFC7CE", end_color="FFC7CE")
    for row_idx in range(2, ws.max_row + 1):
        cell = ws.cell(row=row_idx, column=col)
        if cell.value == "PARTIAL":
            cell.fill = alert
            cell.font = Font(bold=True, color="9C0006")


def _filter_by_min_sensitivity(rows: list[dict], min_sensitivity: str) -> list[dict]:
    """Keep only rows with sensitivity_level >= min_sensitivity (HIGH > MEDIUM > LOW)."""
    if not min_sensitivity or (min_sensitivity or "").upper() == "LOW":
        return rows
    min_rank = _SENSITY_RANK.get((min_sensitivity or "").upper(), 1)
    return [
        r
        for r in rows
        if _SENSITY_RANK.get((r.get("sensitivity_level") or "").upper(), 1) >= min_rank
    ]


def _create_heatmap(
    db_rows: list[dict],
    fs_rows: list[dict],
    output_dir: str,
    session_id: str,
    license_footer: str | None = None,
    app_rows: list[dict] | None = None,
) -> str | None:
    """Build sensitivity/risk heatmap from DB + FS + application findings; save PNG. Return path or None."""
    if not _PLOT_AVAILABLE:
        return None
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import seaborn as sns
    except ImportError as exc:
        # Installed but not importable (e.g. a missing native library): the
        # report is still written, only without the heatmap, and the log says why.
        _logger.warning(
            "heatmap omitted: plotting library could not be imported (%s)",
            type(exc).__name__,
        )
        return None

    rows = []
    for r in db_rows:
        rows.append(
            {
                "target": r.get("target_name", ""),
                "source": "database",
                "sensitivity": r.get("sensitivity_level", "LOW"),
            }
        )
    for r in fs_rows:
        rows.append(
            {
                "target": r.get("target_name", ""),
                "source": "filesystem",
                "sensitivity": r.get("sensitivity_level", "LOW"),
            }
        )
    for r in app_rows or []:
        rows.append(
            {
                "target": r.get("target_name", ""),
                "source": "application",
                "sensitivity": r.get("sensitivity_level", "LOW"),
            }
        )
    if not rows:
        return None
    about = get_about_info()
    df = pd.DataFrame(rows)
    pivot = df.groupby(["target", "sensitivity"]).size().unstack(fill_value=0)
    plt.figure(figsize=(10, 6))
    sns.heatmap(
        pivot, annot=True, cmap="YlOrRd", fmt="d", cbar_kws={"label": "Findings"}
    )
    plt.title("Sensitivity / Risk Heatmap")
    # About footer on the image (detached heatmap carries app credit and license)
    footer = (
        f"{about['name']} v{about['version']} · {about['author']} · {about['license']}"
    )
    if license_footer:
        footer = f"{footer} · {license_footer}"
    plt.tight_layout()
    plt.subplots_adjust(bottom=0.12)
    plt.figtext(0.5, 0.02, footer, ha="center", fontsize=7, style="italic")
    # Small mascot branding in lower-right corner (minimal, professional)
    mascot = _mascot_path()
    if mascot:
        try:
            from matplotlib.image import imread
            from mpl_toolkits.axes_grid1.inset_locator import inset_axes

            img = imread(mascot)
            ax = plt.gca()
            ax_inset = inset_axes(
                ax, width="8%", height="8%", loc="lower right", borderpad=0.35
            )
            ax_inset.imshow(img)
            ax_inset.axis("off")
        except Exception:
            pass
    # output_dir is the report folder; filename is heatmap_{session_id[:12]}.png,
    # not user/db path segments (ADR-0049 FP).
    heatmap_name = f"heatmap_{session_id[:12]}.png"
    # codeql[py/path-injection]
    out_path = Path(output_dir, heatmap_name)  # lgtm[py/path-injection]
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, bbox_inches="tight")
    plt.close()
    return str(out_path)


# Keywords that suggest existing data protection (column name or pattern_detected)
_PRAISE_KEYWORDS = (
    "encrypted",
    "hash",
    "hashed",
    "tokenized",
    "token",
    "masked",
    "mask",
    "pseudonym",
    "anon",
    "redact",
    "hmac",
    "cipher",
)

# Patterns/names that suggest identifier or health (for minor cross-reference: same table has DOB/minor + name/doc/health)
_IDENTIFIER_OR_HEALTH_PATTERNS = ("LGPD_CPF", "CCPA_SSN", "EMAIL", "CPF", "SSN", "RG")
_IDENTIFIER_OR_HEALTH_COLUMN_TOKENS = (
    "nome",
    "name",
    "cpf",
    "rg",
    "ssn",
    "health",
    "saude",
    "cid",
    "prontuario",
    "diagnostic",
    "identidade",
    "identity",
    "documento",
    "document",
    "nascimento",
    "birth",
)
# These match whole tokens only: "rg" is inside "charge", "cid" in "cidade", "ssn" in
# "classnr". "cpf" is in no common word, so "nrcpf" and "cpfcliente" still match.
_SHORT_IDENTIFIER_TOKENS = frozenset({"rg", "ssn", "cid"})
_CAMEL_BOUNDARY = re.compile(
    r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])"  # numeroRG, RGCliente
)

# Recommendation sheet column names (Excel output; avoid string literal duplication for Sonar S1192)
_REC_DATA_PATTERN = "Data / Pattern"
_REC_BASE_LEGAL = "Base legal"
_REC_RISCO = "Risco"
_REC_RECOMENDACAO = "Recomendação"
_REC_PRIORIDADE = "Prioridade"
_REC_RELEVANTE_PARA = "Relevante para"
_REC_DEFAULT_RELEVANTE = "DPO, Segurança da Informação"
_REC_PRIORITY_CRITICA = "CRÍTICA"

# Trends sheet column names and metric labels (S1192)
_TREND_THIS_RUN_COUNT = "This run (count)"
_TREND_THIS_RUN_DATE = "This run (date)"
_TREND_PREV_RUN_COUNT = "Previous run (count)"
_TREND_PREV_RUN_DATE = "Previous run (date)"
_TREND_PREV_1_COUNT = "Prev run 1 (count)"
_TREND_PREV_1_DATE = "Prev run 1 (date)"
_TREND_PREV_2_COUNT = "Prev run 2 (count)"
_TREND_PREV_2_DATE = "Prev run 2 (date)"
_TREND_PREV_3_COUNT = "Prev run 3 (count)"
_TREND_PREV_3_DATE = "Prev run 3 (date)"
_MAX_PREV_RUNS = 3
_METRIC_TOTAL_FINDINGS = "Total findings (DB + filesystem + application)"
_METRIC_TOTAL_FINDINGS_LABEL = "Total findings"
_METRIC_DB_FINDINGS = "Database findings"
_METRIC_FS_FINDINGS = "Filesystem findings"
_METRIC_APP_FINDINGS = "Application findings"
_METRIC_SCAN_FAILURES = "Scan failures (targets not scanned)"
_METRIC_SCAN_FAILURES_LABEL = "Scan failures"
_SHEET_DB_FINDINGS = "Database findings"
_SHEET_FS_FINDINGS = "Filesystem findings"
_SHEET_APP_FINDINGS = "Application findings"
_SHEET_SCAN_FAILURES = "Scan failures"
_SHEET_REPORT_INFO = "Report info"
_SHEET_HEATMAP_DATA = "Heatmap data"
_SHEET_DATA_SOURCE_INVENTORY = "Data source inventory"
_SHEET_DATA_SOURCE_INVENTORY_INTERNAL = "Data source inv - internal"
_SHEET_CRYPTO_CONTROLS = _excel_safe_sheet_title("Crypto & controls")
# LOW findings persisted for ID-like column names (FN reduction); see core.suggested_review
_SHEET_SUGGESTED_REVIEW = "Suggested review (LOW)"
_SHEET_PRAISE_CONTROLS = _excel_safe_sheet_title("Praise / existing controls")
_REPORT_INFO_CNPJ_FORMAT_COMPAT = "CNPJ format compatibility"


def _change_note(curr: int, prev_val: int | None, metric_label: str) -> str:
    """Build a human-readable note for trends: first run, improvement, new/increased, or no change."""
    if prev_val is None:
        return "First run or no previous session to compare."
    delta = curr - prev_val
    if delta < 0:
        return f"Improvement: {metric_label} reduced by {abs(delta)} (fewer violations or sensitive data exposure)."
    if delta > 0:
        return f"New or increased: {metric_label} increased by {delta} – review sheet for details; may require DPO action."
    return "No change from previous run."


def _change_note_aggregate(
    current_count: int,
    prev_values: list[int],
    metric_label: str,
) -> str:
    """
    Build an insightful note across up to 3 previous runs: first run, improvement, increase, or trend summary.
    Keeps the note helpful for DPO and security team (similar to single-run note where applicable).
    """
    if not prev_values:
        return "First run or no previous session to compare."
    prev_1 = prev_values[0]
    delta_1 = current_count - prev_1
    n = len(prev_values)

    if n == 1:
        return _change_note(current_count, prev_1, metric_label)

    # Two or three previous runs: summarize trend
    if delta_1 < 0:
        # Improvement vs most recent
        if all(current_count <= v for v in prev_values):
            return f"Improvement over last {n} runs: {metric_label} reduced or stable (sustained trend)."
        return f"Improvement: {metric_label} reduced by {abs(delta_1)} vs previous run; compare with earlier runs above."
    if delta_1 > 0:
        increases = sum(1 for v in prev_values if current_count > v)
        if increases >= 2:
            return f"Increase in {increases} of last {n} runs – review sheet for details; may require DPO action."
        return f"New or increased: {metric_label} up by {delta_1} vs previous run – review sheet for details; may require DPO action."
    # No change vs previous
    if all(current_count == v for v in prev_values):
        return f"No change over last {n} runs; trend stable."
    return "No change from previous run."


def _one_trend_row(
    metric_display: str,
    current_count: int,
    current_started_at: str | None,
    prev_runs: list[dict],
    get_prev_value: Callable[[dict], int],
    note_label: str,
) -> dict:
    """Build a single row for the Trends sheet (this run vs up to 3 previous runs)."""
    prev_values = [get_prev_value(p) for p in prev_runs]
    prev_1_val = prev_values[0] if prev_values else None
    # Pad to _MAX_PREV_RUNS for consistent columns
    counts: list[int | str] = [
        prev_values[i] if i < len(prev_values) else "-" for i in range(_MAX_PREV_RUNS)
    ]
    dates: list[str] = [
        (prev_runs[i].get("started_at") or "-") if i < len(prev_runs) else "-"
        for i in range(_MAX_PREV_RUNS)
    ]
    return {
        "Metric": metric_display,
        _TREND_THIS_RUN_COUNT: current_count,
        _TREND_THIS_RUN_DATE: current_started_at or "-",
        _TREND_PREV_1_COUNT: counts[0],
        _TREND_PREV_1_DATE: dates[0],
        _TREND_PREV_2_COUNT: counts[1],
        _TREND_PREV_2_DATE: dates[1],
        _TREND_PREV_3_COUNT: counts[2],
        _TREND_PREV_3_DATE: dates[2],
        "Change": (current_count - prev_1_val) if prev_1_val is not None else "-",
        "Note": _change_note_aggregate(current_count, prev_values, note_label),
    }


def _name_has_term(name: str, terms: tuple[str, ...]) -> bool:
    """True if ``name`` has any term: short identifiers as whole tokens, others as substring."""
    lowered = name.lower()
    tokens = set(re.split(r"[\W\d_]+", _CAMEL_BOUNDARY.sub("_", name).lower()))
    return any(
        t in tokens if t in _SHORT_IDENTIFIER_TOKENS else t in lowered
        for t in (term.lower() for term in terms)
    )


def _row_suggests_identifier_or_health(row: dict) -> bool:
    """True if finding suggests name, official doc (CPF/RG/SSN), or health data (for cross-reference with possible minor)."""
    pat = row.get("pattern_detected") or ""
    col = row.get("column_name") or row.get("file_name") or ""
    return _name_has_term(pat, _IDENTIFIER_OR_HEALTH_PATTERNS) or _name_has_term(
        col, _IDENTIFIER_OR_HEALTH_COLUMN_TOKENS
    )


def _high_confidence_keys_for_groups(
    rows: list[dict],
    group_key: Callable[[dict], tuple],
    row_key: Callable[[dict], tuple],
) -> set[tuple]:
    """
    Group rows by group_key; for each group that has both DOB_POSSIBLE_MINOR and identifier/health
    findings, collect row_key(r) for every row in that group with DOB_POSSIBLE_MINOR. Return the set.
    """
    grouped: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        grouped[group_key(r)].append(r)
    result: set[tuple] = set()
    for group_rows in grouped.values():
        has_minor = any(
            "DOB_POSSIBLE_MINOR" in (r.get("pattern_detected") or "")
            for r in group_rows
        )
        has_id_or_health = any(
            _row_suggests_identifier_or_health(r) for r in group_rows
        )
        if not (has_minor and has_id_or_health):
            continue
        for r in group_rows:
            if "DOB_POSSIBLE_MINOR" in (r.get("pattern_detected") or ""):
                result.add(row_key(r))
    return result


def _minor_cross_reference_confidence(
    db_rows: list[dict],
    fs_rows: list[dict],
) -> tuple[set[tuple], set[tuple]]:
    """
    When DOB_POSSIBLE_MINOR appears in the same table (or same file) as identifier/health findings,
    return sets of keys for which to show 'high (cross-ref)' minor confidence.
    Returns (db_keys, fs_keys). DB key = (target_name, schema_name, table_name, column_name); FS key = (target_name, path, file_name).
    """
    db_high = _high_confidence_keys_for_groups(
        db_rows,
        lambda r: (
            r.get("target_name", ""),
            r.get("schema_name", ""),
            r.get("table_name", ""),
        ),
        lambda r: (
            r.get("target_name", ""),
            r.get("schema_name", ""),
            r.get("table_name", ""),
            r.get("column_name", ""),
        ),
    )
    fs_high = _high_confidence_keys_for_groups(
        fs_rows,
        lambda r: (r.get("target_name", ""), r.get("path", "")),
        lambda r: (r.get("target_name", ""), r.get("path", ""), r.get("file_name", "")),
    )
    return db_high, fs_high


def _apply_minor_confidence_column(
    rows: list[dict],
    high_confidence_keys: set[tuple],
    key_getter: Callable[[dict], tuple],
) -> None:
    """Mutate each row to add 'Minor confidence' = 'high (cross-ref)' for keys in high_confidence_keys, else ''."""
    for r in rows:
        k = key_getter(r)
        r["Minor confidence"] = "high (cross-ref)" if k in high_confidence_keys else ""


def _praise_rows(
    db_rows: list[dict],
    fs_rows: list[dict],
    app_rows: list[dict] | None = None,
) -> list[dict]:
    """
    Build rows for "Praise / existing controls": findings where column name or pattern_detected
    suggests existing protections (encryption, hashing, tokenization, masking, etc.).
    """
    rows = []
    for r, source in (
        [(x, "database") for x in db_rows]
        + [(x, "filesystem") for x in fs_rows]
        + [(x, "application") for x in (app_rows or [])]
    ):
        col = (r.get("column_name") or r.get("file_name") or "").lower()
        pat = (r.get("pattern_detected") or "").lower()
        combined = f"{col} {pat}"
        for kw in _PRAISE_KEYWORDS:
            if kw in combined:
                rows.append(
                    {
                        "Target": r.get("target_name", ""),
                        "Source": source,
                        "Column / File": r.get("column_name")
                        or r.get("file_name")
                        or "-",
                        "Pattern detected": r.get("pattern_detected", ""),
                        "Indication": f"Possible protection: '{kw}'",
                    }
                )
                break
    return rows


def _find_override_row(pat: str, norm: str, overrides: list[dict]) -> dict | None:
    """
    Find first override whose norm_tag_pattern matches norm (substring match both ways).

    Matching uses inclusive substring semantics: the pattern matches if it appears inside
    ``norm`` *or* ``norm`` appears inside the pattern (so short tags still match longer
    ``norm_tag`` text). **List order matters:** put **more specific** ``norm_tag_pattern``
    entries **before** generic ones (e.g. ``UK GDPR`` before ``GDPR``), otherwise a broad
    pattern listed first will win and the specific row is never used.

    Return a recommendation row dict built from that override, or None. An empty ``norm``
    never matches: it is a substring of every pattern.
    """
    if not norm.strip():
        return None
    for o in overrides:
        pattern_str = (o.get("norm_tag_pattern") or "").strip()
        if not pattern_str or (pattern_str not in norm and norm not in pattern_str):
            continue
        return {
            _REC_DATA_PATTERN: pat,
            _REC_BASE_LEGAL: o.get("base_legal", norm or "-"),
            _REC_RISCO: o.get("risk", "-"),
            _REC_RECOMENDACAO: o.get("recommendation", "-"),
            _REC_PRIORIDADE: o.get("priority", "MÉDIA"),
            _REC_RELEVANTE_PARA: o.get("relevant_for", _REC_DEFAULT_RELEVANTE),
        }
    return None


def _recommendation_row_for_pattern(pat: str, norm: str) -> dict:
    """
    Build a single recommendation row from pattern_detected and norm_tag.
    Priority: minor (Art. 14) > PII_AMBIGUOUS (confirm manually) > CPF/SSN/LGPD > EMAIL > CREDIT/CARD > default.
    """
    norm_lower = norm.lower()
    if "FUZZY_COLUMN_MATCH" in pat:
        return {
            _REC_DATA_PATTERN: pat,
            _REC_BASE_LEGAL: norm
            or "Possible personal data (fuzzy column name – confirm manually)",
            _REC_RISCO: "Nome de coluna grafado de forma próxima a um termo sensível da lista ML/DL; confirmação humana recomendada.",
            _REC_RECOMENDACAO: (
                "Confirmar manualmente se a coluna contém dado pessoal. Se for falso positivo, ajuste termos em "
                "ml_patterns_file / dl_patterns_file ou desative fuzzy_column_match / aumente fuzzy_column_match_min_ratio."
            ),
            _REC_PRIORIDADE: "MÉDIA",
            _REC_RELEVANTE_PARA: "Operador, DPO, Segurança da Informação",
        }
    if "PII_AMBIGUOUS" in pat or "Generic identifier" in norm:
        return {
            _REC_DATA_PATTERN: pat,
            _REC_BASE_LEGAL: norm or "Generic identifier – confirm manually",
            _REC_RISCO: "Nome de coluna genérico (doc_id, document_id, id_number, etc.). Pode ser PII ou ID interno.",
            _REC_RECOMENDACAO: (
                "Confirmar manualmente: verificar se a coluna contém dado pessoal (PII) ou apenas identificador interno. "
                "Se for PII, aplicar controles de acesso e base legal; se for interno, pode ser tratado como MÉDIA prioridade."
            ),
            _REC_PRIORIDADE: "MÉDIA",
            _REC_RELEVANTE_PARA: "Operador, DPO, Segurança da Informação",
        }
    if "DOB_POSSIBLE_MINOR" in pat or (
        "LGPD Art. 14" in norm and ("menor" in norm_lower or "minor" in norm_lower)
    ):
        return {
            _REC_DATA_PATTERN: pat,
            _REC_BASE_LEGAL: norm
            or "LGPD Art. 14 (dados de crianças/adolescentes); GDPR Art. 8 (consentimento em serviços da sociedade da informação)",
            _REC_RISCO: "Dados que podem se referir a menores de idade: tratamento sujeito a bases legais específicas, consentimento do titular ou dos pais/responsáveis e restrições de armazenamento, uso e compartilhamento.",
            _REC_RECOMENDACAO: (
                "Caso especial – dados de menores: (1) Garantir base legal e consentimento válido (titular ou responsável, conforme a idade e a lei aplicável). "
                "(2) Restringir armazenamento ao estritamente necessário; evitar retenção além do prazo. "
                "(3) Limitar uso e compartilhamento ao que for autorizado; não compartilhar com terceiros sem base legal e consentimento. "
                "(4) Revisar políticas de privacidade e termos para tratamento de dados de crianças/adolescentes (LGPD Art. 14; GDPR Art. 8). "
                "(5) Priorizar anonimização ou pseudonimização quando possível; controle de acesso rigoroso."
            ),
            _REC_PRIORIDADE: _REC_PRIORITY_CRITICA,
            _REC_RELEVANTE_PARA: "DPO, Compliance, Área jurídica, Segurança da Informação",
        }
    if "CPF" in pat or "SSN" in pat or "LGPD" in norm:
        return {
            _REC_DATA_PATTERN: pat,
            _REC_BASE_LEGAL: norm or "LGPD/GDPR – identificação direta",
            _REC_RISCO: "Identificação direta de pessoa natural (dados de cadastro/identidade).",
            _REC_RECOMENDACAO: "Anonimização ou hashing; restringir acesso (Least Privilege); revisar base legal e minimização.",
            _REC_PRIORIDADE: _REC_PRIORITY_CRITICA,
            _REC_RELEVANTE_PARA: "DPO, Segurança da Informação, Compliance",
        }
    # In a combined pattern, a card hit outranks the e-mail hit, whatever the order.
    has_card = any(
        ("CREDIT" in p or "CARD" in p) and "EMAIL" not in p for p in pat.split(",")
    )
    if "EMAIL" in pat and not has_card:
        return {
            _REC_DATA_PATTERN: pat,
            _REC_BASE_LEGAL: norm or "LGPD/GDPR – contato eletrônico",
            _REC_RISCO: "Vazamento de endereços de e-mail e possível uso indevido em campanhas/comunicações.",
            _REC_RECOMENDACAO: "Criptografia da coluna; revisão de logs de acesso; validação de consentimento e opt-out.",
            _REC_PRIORIDADE: "ALTA",
            _REC_RELEVANTE_PARA: "DPO, Marketing, Segurança da Informação",
        }
    if "CREDIT" in pat or "CARD" in pat:
        return {
            _REC_DATA_PATTERN: pat,
            _REC_BASE_LEGAL: norm or "LGPD/GDPR – dados financeiros / PCI-DSS",
            _REC_RISCO: "Fraude financeira, chargeback e exposição de dados de cartão/conta.",
            _REC_RECOMENDACAO: "Não armazenar número completo; tokenização; mascaramento; conformidade PCI-DSS e políticas internas.",
            _REC_PRIORIDADE: _REC_PRIORITY_CRITICA,
            _REC_RELEVANTE_PARA: "DPO, Segurança da Informação, Risco/Compliance financeiro",
        }
    return {
        _REC_DATA_PATTERN: pat,
        _REC_BASE_LEGAL: norm or "LGPD/GDPR/CCPA – dado pessoal ou sensível",
        _REC_RISCO: "Dado pessoal ou sensível com possível aumento de superfície de exposição.",
        _REC_RECOMENDACAO: "Avaliar necessidade do tratamento; aplicar pseudonimização ou criptografia; reforçar controle de acesso.",
        _REC_PRIORIDADE: "MÉDIA",
        _REC_RELEVANTE_PARA: _REC_DEFAULT_RELEVANTE,
    }


def _is_minor_recommendation_row(row: dict) -> bool:
    """True if row is a minor-related recommendation (for sorting)."""
    pat = (row.get(_REC_DATA_PATTERN) or "").strip()
    base = (row.get(_REC_BASE_LEGAL) or "").lower()
    return "DOB_POSSIBLE_MINOR" in pat or (
        "art. 14" in base and ("menor" in base or "minor" in base or "child" in base)
    )


def _recommendations_rows(
    db_rows: list[dict],
    fs_rows: list[dict],
    recommendation_overrides: list[dict] | None = None,
) -> list[dict]:
    """
    Build recommendations from unique pattern_detected and norm_tag.
    Each row explains what kind of personal/sensitive data was inferred, which legal norm might apply,
    why it matters (risk description), and what action DPO / Security / Compliance teams should consider.
    If recommendation_overrides is provided, entries are matched by norm_tag (substring or exact);
    keys: norm_tag_pattern, base_legal, risk, recommendation, priority, relevant_for.
    """
    overrides = recommendation_overrides or []
    seen: set[tuple[str, str]] = set()
    recs: list[dict] = []
    for r in db_rows + fs_rows:
        pat = r.get("pattern_detected") or ""
        norm = r.get("norm_tag") or ""
        if (pat, norm) in seen or not pat:
            continue
        seen.add((pat, norm))
        override_row = _find_override_row(pat, norm, overrides)
        if override_row is not None:
            recs.append(override_row)
            continue
        recs.append(_recommendation_row_for_pattern(pat, norm))
    if not recs:
        recs.append(
            {
                _REC_DATA_PATTERN: "-",
                _REC_BASE_LEGAL: "-",
                _REC_RISCO: "Nenhum achado crítico nesta sessão",
                _REC_RECOMENDACAO: "Manter boas práticas de proteção de dados.",
                _REC_PRIORIDADE: "INFO",
                _REC_RELEVANTE_PARA: _REC_DEFAULT_RELEVANTE,
            }
        )
    recs.sort(
        key=lambda r: (
            0 if _is_minor_recommendation_row(r) else 1,
            r.get(_REC_DATA_PATTERN, ""),
        )
    )
    return recs


def _trends_rows(
    db_manager: Any,
    session_id: str,
    current_db: int,
    current_fs: int,
    current_fail: int,
    current_started_at: str | None,
    current_app: int = 0,
) -> list[dict]:
    """
    Build rows for "Trends - Session comparison": compare this run with up to 3 previous runs
    to show improvements (fewer findings) or new or increased findings for DPO and security team.
    Columns include Prev run 1/2/3 (count and date) for better aggregate trend view; Note stays insightful.
    Sessions known to have another scan scope are skipped (same rule as ``select_baseline_session``).
    """
    prev_runs: list[dict] = []
    if hasattr(db_manager, "get_previous_sessions"):
        prev_runs = db_manager.get_previous_sessions(session_id, limit=sys.maxsize)
    elif hasattr(db_manager, "get_previous_session"):
        prev = db_manager.get_previous_session(session_id)
        if prev:
            prev_runs = [prev]
    scope = _get_session_metadata(db_manager, session_id)["config_scope_hash"]
    prev_runs = [
        p
        for p in prev_runs
        if not scope or p.get("config_scope_hash") in (None, "", scope)
    ][:_MAX_PREV_RUNS]

    total_current = current_db + current_fs + current_app

    def total_findings(s: dict) -> int:
        return (
            (s.get("database_findings") or 0)
            + (s.get("filesystem_findings") or 0)
            + (s.get("application_findings") or 0)
        )

    rows: list[dict] = []
    rows.append(
        _one_trend_row(
            _METRIC_TOTAL_FINDINGS,
            total_current,
            current_started_at,
            prev_runs,
            total_findings,
            _METRIC_TOTAL_FINDINGS_LABEL,
        )
    )
    rows.append(
        _one_trend_row(
            _METRIC_DB_FINDINGS,
            current_db,
            current_started_at,
            prev_runs,
            lambda s: s.get("database_findings") or 0,
            _METRIC_DB_FINDINGS,
        )
    )
    rows.append(
        _one_trend_row(
            _METRIC_FS_FINDINGS,
            current_fs,
            current_started_at,
            prev_runs,
            lambda s: s.get("filesystem_findings") or 0,
            _METRIC_FS_FINDINGS,
        )
    )
    rows.append(
        _one_trend_row(
            _METRIC_APP_FINDINGS,
            current_app,
            current_started_at,
            prev_runs,
            lambda s: s.get("application_findings") or 0,
            _METRIC_APP_FINDINGS,
        )
    )
    rows.append(
        _one_trend_row(
            _METRIC_SCAN_FAILURES,
            current_fail,
            current_started_at,
            prev_runs,
            lambda s: s.get("scan_failures") or 0,
            _METRIC_SCAN_FAILURES_LABEL,
        )
    )
    return rows


def _get_session_metadata(db_manager: Any, session_id: str) -> dict[str, Any]:
    """Return started_at, finished_at, tenant_name, technician_name, config_scope_hash, jurisdiction_hint."""
    for s in db_manager.list_sessions() or []:
        if s.get("session_id") == session_id:
            return {
                "started_at": s.get("started_at"),
                "finished_at": s.get("finished_at"),
                "tenant_name": s.get("tenant_name"),
                "technician_name": s.get("technician_name"),
                "config_scope_hash": s.get("config_scope_hash"),
                "jurisdiction_hint": bool(s.get("jurisdiction_hint")),
            }
    return {
        "started_at": None,
        "finished_at": None,
        "tenant_name": None,
        "technician_name": None,
        "config_scope_hash": None,
        "jurisdiction_hint": False,
    }


def _build_suggested_review_rows(
    db_rows: list[dict],
    fs_rows: list[dict],
    config: dict | None,
    app_rows: list[dict] | None = None,
) -> list[dict]:
    """
    Rows for the Suggested review sheet: findings stored as LOW with SUGGESTED_REVIEW_ID_LIKE.

    Built from **unfiltered** session rows so they still appear when report.min_sensitivity
    hides LOW from the main findings sheets.
    """
    cfg = config or {}
    report_cfg = cfg.get("report", {}) if isinstance(cfg.get("report"), dict) else {}
    if not report_cfg.get("include_suggested_review_sheet", True):
        return []
    out: list[dict] = []
    for r in db_rows:
        if r.get("pattern_detected") != SUGGESTED_REVIEW_PATTERN:
            continue
        out.append(
            {
                "Source": "database",
                "Target": r.get("target_name", ""),
                "Schema": r.get("schema_name", ""),
                "Table": r.get("table_name", ""),
                "Column": r.get("column_name", ""),
                "Data type": r.get("data_type", ""),
                "Sensitivity": r.get("sensitivity_level", ""),
                "Pattern": r.get("pattern_detected", ""),
                "Norm / note": r.get("norm_tag", ""),
                "ML confidence": r.get("ml_confidence", ""),
            }
        )
    for r in fs_rows:
        if r.get("pattern_detected") != SUGGESTED_REVIEW_PATTERN:
            continue
        out.append(
            {
                "Source": "filesystem",
                "Target": r.get("target_name", ""),
                "Schema": "",
                "Table": "",
                "Column": r.get("file_name", ""),
                "Data type": r.get("data_type", ""),
                "Sensitivity": r.get("sensitivity_level", ""),
                "Pattern": r.get("pattern_detected", ""),
                "Norm / note": r.get("norm_tag", ""),
                "ML confidence": r.get("ml_confidence", ""),
            }
        )
    for r in app_rows or []:
        if r.get("pattern_detected") != SUGGESTED_REVIEW_PATTERN:
            continue
        out.append(
            {
                "Source": "application",
                "Target": r.get("target_name", ""),
                "Schema": "",
                "Table": r.get("path", ""),
                "Column": r.get("file_name", ""),
                "Data type": r.get("data_type", ""),
                "Sensitivity": r.get("sensitivity_level", ""),
                "Pattern": r.get("pattern_detected", ""),
                "Norm / note": r.get("norm_tag", ""),
                "ML confidence": r.get("ml_confidence", ""),
            }
        )
    return out


def _remove_suggested_review_from_main_sheets(
    db_rows: list[dict],
    fs_rows: list[dict],
    report_cfg: dict,
    app_rows: list[dict] | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    """
    When the Suggested review sheet is enabled, drop SUGGESTED_REVIEW_ID_LIKE rows from
    Database/Filesystem/Application findings so they are not duplicated (they remain on Suggested review).
    """
    app = list(app_rows or [])
    if not report_cfg.get("include_suggested_review_sheet", True):
        return db_rows, fs_rows, app

    def _keep(r: dict) -> bool:
        return r.get("pattern_detected") != SUGGESTED_REVIEW_PATTERN

    return (
        [r for r in db_rows if _keep(r)],
        [r for r in fs_rows if _keep(r)],
        [r for r in app if _keep(r)],
    )


def _get_report_config_and_filtered_rows(
    config: dict | None,
    db_rows: list[dict],
    fs_rows: list[dict],
    app_rows: list[dict] | None = None,
) -> tuple[dict, list[dict], list[dict], list[dict]]:
    """Return (report_cfg, db, fs, app) rows for sheets with min_sensitivity applied."""
    cfg = config or {}
    report_cfg = cfg.get("report", {}) if isinstance(cfg.get("report"), dict) else {}
    app = list(app_rows or [])
    min_sens = (report_cfg.get("min_sensitivity") or "LOW").upper()
    if min_sens != "LOW":
        return (
            report_cfg,
            _filter_by_min_sensitivity(db_rows, min_sens),
            _filter_by_min_sensitivity(fs_rows, min_sens),
            _filter_by_min_sensitivity(app, min_sens),
        )
    return report_cfg, db_rows, fs_rows, app


def _build_executive_summary_rows(
    db_rows: list[dict],
    fs_rows: list[dict],
    app_rows: list[dict] | None = None,
) -> list[dict]:
    """Build rows for Executive summary sheet: by sensitivity, by norm_tag, top targets."""
    all_findings = db_rows + fs_rows + list(app_rows or [])
    exec_rows: list[dict] = []
    for level in ("HIGH", "MEDIUM", "LOW"):
        count = sum(
            1
            for r in all_findings
            if (r.get("sensitivity_level") or "").upper() == level
        )
        exec_rows.append(
            {"Metric": "Findings by sensitivity", "Category": level, "Count": count}
        )
    norm_counts: dict[str, int] = {}
    for r in all_findings:
        nt = (r.get("norm_tag") or "").strip() or "(no norm_tag)"
        norm_counts[nt] = norm_counts.get(nt, 0) + 1
    for nt, count in sorted(norm_counts.items(), key=lambda x: -x[1]):
        exec_rows.append(
            {"Metric": "Findings by Framework / Norm", "Category": nt, "Count": count}
        )
    target_counts: dict[str, int] = {}
    for r in all_findings:
        t = (r.get("target_name") or "").strip() or "(unknown)"
        target_counts[t] = target_counts.get(t, 0) + 1
    for t, count in sorted(target_counts.items(), key=lambda x: -x[1])[:10]:
        exec_rows.append(
            {"Metric": "Top targets by finding count", "Category": t, "Count": count}
        )
    return exec_rows


def _apply_minor_confidence_and_return_keys(
    db_rows: list[dict],
    fs_rows: list[dict],
    config: dict | None,
) -> tuple[set[tuple], set[tuple]]:
    """
    If minor_cross_reference is enabled, compute high-confidence keys and set "Minor confidence" on rows; else clear it.
    Returns (db_high_keys, fs_high_keys) for use when prepending recommendation rows.
    """
    detection_cfg = (config or {}).get("detection") or {}
    if not detection_cfg.get("minor_cross_reference", True):
        for r in db_rows + fs_rows:
            r["Minor confidence"] = ""
        return set(), set()
    db_high_keys, fs_high_keys = _minor_cross_reference_confidence(db_rows, fs_rows)
    _apply_minor_confidence_column(
        db_rows,
        db_high_keys,
        lambda r: (
            r.get("target_name", ""),
            r.get("schema_name", ""),
            r.get("table_name", ""),
            r.get("column_name", ""),
        ),
    )
    _apply_minor_confidence_column(
        fs_rows,
        fs_high_keys,
        lambda r: (r.get("target_name", ""), r.get("path", ""), r.get("file_name", "")),
    )
    return db_high_keys, fs_high_keys


def _enrich_failures(fail_rows: list[dict]) -> list[dict]:
    """Add Category, Impact, Suggested next step to each failure row for the Scan failures sheet."""
    return [
        {
            **r,
            "Category": r.get("reason") or "error",
            "Impact": "Target was not fully scanned; overall coverage for this environment is incomplete until this issue is fixed.",
            "Suggested next step": failure_hint(r.get("reason") or "error"),
        }
        for r in fail_rows
    ]


def _aggregated_identification_recommendation_row() -> dict:
    """Recommendation row for aggregated identification risk (cross-category re-identification)."""
    return {
        _REC_DATA_PATTERN: "AGGREGATED_IDENTIFICATION",
        _REC_BASE_LEGAL: "LGPD Art. 5 (dado pessoal); GDPR Recital 26 (identifiability – combination of data may identify individuals)",
        _REC_RISCO: (
            "Dados de múltiplas colunas ou fontes (ex.: gênero, cargo, saúde, endereço, telefone) na mesma tabela/arquivo "
            "podem permitir identificação ou reidentificação de pessoas. "
            "Why flagged: múltiplas categorias detectadas no mesmo alvo. "
            "A detecção baseia-se em amostras de escaneamento (não no universo completo); tratar como risco possível/suggested review para DPO e compliance."
        ),
        _REC_RECOMENDACAO: (
            "Avaliar controles de acesso e limitação de finalidade; considerar anonimização ou pseudonimização; "
            "documentar base legal para o tratamento combinado (LGPD Art. 5; GDPR Recital 26). "
            "What to confirm: validar manualmente se a combinação realmente identifica titulares com os dados reais, "
            "especialmente quando sample_limit for baixo ou houver falhas de scan."
        ),
        _REC_PRIORIDADE: "ALTA",
        _REC_RELEVANTE_PARA: "DPO, Compliance, Segurança da Informação",
    }


def _minor_crossref_recommendation_row() -> dict:
    """Recommendation row when DOB_POSSIBLE_MINOR is cross-referenced with identifier/health findings."""
    return {
        _REC_DATA_PATTERN: "DOB_POSSIBLE_MINOR (high confidence – cross-ref)",
        _REC_BASE_LEGAL: "LGPD Art. 14 (dados de crianças/adolescentes); GDPR Art. 8 (consentimento em serviços da sociedade da informação)",
        _REC_RISCO: "Mesma tabela/arquivo contém data de nascimento sugerindo menor e dados identificadores ou de saúde; tratar como alta prioridade para DPO.",
        _REC_RECOMENDACAO: (
            "Caso especial – dados de menores: confirmar base legal e consentimento (titular ou responsável, conforme a idade e a lei aplicável); "
            "restringir acesso e retenção ao estritamente necessário; priorizar anonimização ou pseudonimização."
        ),
        _REC_PRIORIDADE: _REC_PRIORITY_CRITICA,
        _REC_RELEVANTE_PARA: "DPO, Compliance, Área jurídica, Segurança da Informação",
    }


def _write_excel_sheets(
    writer: Any,
    session_id: str,
    report_cfg: dict,
    db_rows_for_sheets: list[dict],
    fs_rows_for_sheets: list[dict],
    config: dict | None,
    fail_rows: list[dict],
    db_manager: Any,
    current_db: int,
    current_fs: int,
    current_fail: int,
    current_started_at: str | None,
    report_info: list[dict],
    output_dir: str,
    heatmap_path: str | None = None,
    suggested_review_rows: list[dict] | None = None,
    trust_tint: dict | None = None,
    app_rows_for_sheets: list[dict] | None = None,
    current_app: int = 0,
    coverage_rows: list[dict] | None = None,
) -> None:
    """Write all Excel sheets (Report info, Executive summary, findings, recommendations, trends, heatmap data)."""
    from report.trust_tint import stub_detail_sheet_rows

    tint = trust_tint or {}
    stub_detail = bool(tint.get("detail_sheets_stub"))
    app_rows_for_sheets = list(app_rows_for_sheets or [])
    detail_count = (
        len(db_rows_for_sheets) + len(fs_rows_for_sheets) + len(app_rows_for_sheets)
    )

    _excel_safe_dataframe(report_info).to_excel(
        writer, sheet_name=_SHEET_REPORT_INFO, index=False
    )
    # #2306 (section 14): partial coverage right after Report info.
    _write_target_coverage_sheet(writer, coverage_rows or [])
    # Small mascot branding in top-right of Report info (D1), minimal; table stays in A:B
    mascot = _mascot_path()
    if mascot and getattr(writer, "engine", None) == "openpyxl":
        try:
            ws = writer.sheets[_SHEET_REPORT_INFO]
            img = OpenpyxlImage(str(mascot))
            img.width = 48
            img.height = 48
            ws.add_image(img, "D1")
        except Exception:
            pass

    if stub_detail:
        # Untrusted: keep sheet names present as stubs (0 finding rows + notice).
        if report_cfg.get("include_executive_summary", False):
            _excel_safe_dataframe(
                stub_detail_sheet_rows(
                    sheet_label="Executive summary",
                    retained_count=detail_count,
                    tint=tint,
                )
            ).to_excel(writer, sheet_name="Executive summary", index=False)
        _excel_safe_dataframe(
            stub_detail_sheet_rows(
                sheet_label=_SHEET_DB_FINDINGS,
                retained_count=len(db_rows_for_sheets),
                tint=tint,
            )
        ).to_excel(writer, sheet_name=_SHEET_DB_FINDINGS, index=False)
        if fs_rows_for_sheets or current_fs:
            _excel_safe_dataframe(
                stub_detail_sheet_rows(
                    sheet_label=_SHEET_FS_FINDINGS,
                    retained_count=len(fs_rows_for_sheets),
                    tint=tint,
                )
            ).to_excel(writer, sheet_name=_SHEET_FS_FINDINGS, index=False)
        if app_rows_for_sheets or current_app:
            _excel_safe_dataframe(
                stub_detail_sheet_rows(
                    sheet_label=_SHEET_APP_FINDINGS,
                    retained_count=len(app_rows_for_sheets),
                    tint=tint,
                )
            ).to_excel(writer, sheet_name=_SHEET_APP_FINDINGS, index=False)
        if suggested_review_rows:
            _excel_safe_dataframe(
                stub_detail_sheet_rows(
                    sheet_label=_SHEET_SUGGESTED_REVIEW,
                    retained_count=len(suggested_review_rows),
                    tint=tint,
                )
            ).to_excel(writer, sheet_name=_SHEET_SUGGESTED_REVIEW, index=False)
        agg_rows = db_manager.get_aggregated_identification_risks(session_id)
        if agg_rows:
            _excel_safe_dataframe(
                stub_detail_sheet_rows(
                    sheet_label="Cross-ref data – ident. risk",
                    retained_count=len(agg_rows),
                    tint=tint,
                )
            ).to_excel(writer, sheet_name="Cross-ref data – ident. risk", index=False)
        db_high_keys, fs_high_keys = set(), set()
    else:
        if report_cfg.get("include_executive_summary", False) and (
            db_rows_for_sheets or fs_rows_for_sheets or app_rows_for_sheets
        ):
            _excel_safe_dataframe(
                _build_executive_summary_rows(
                    db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets
                )
            ).to_excel(writer, sheet_name="Executive summary", index=False)
        path_like = list(fs_rows_for_sheets) + list(app_rows_for_sheets)
        db_high_keys, fs_high_keys = _apply_minor_confidence_and_return_keys(
            db_rows_for_sheets, path_like, config
        )
        from core.connector_origin import with_origin

        sheet_origins = db_manager.get_target_origins(session_id)
        if db_rows_for_sheets:
            _excel_safe_dataframe(
                with_origin(db_rows_for_sheets, sheet_origins)
            ).to_excel(writer, sheet_name=_SHEET_DB_FINDINGS, index=False)
        if fs_rows_for_sheets:
            _excel_safe_dataframe(
                with_origin(fs_rows_for_sheets, sheet_origins)
            ).to_excel(writer, sheet_name=_SHEET_FS_FINDINGS, index=False)
        if app_rows_for_sheets:
            _excel_safe_dataframe(
                with_origin(app_rows_for_sheets, sheet_origins)
            ).to_excel(writer, sheet_name=_SHEET_APP_FINDINGS, index=False)
        sr = suggested_review_rows or []
        if sr:
            _excel_safe_dataframe(sr).to_excel(
                writer, sheet_name=_SHEET_SUGGESTED_REVIEW, index=False
            )
        agg_rows = db_manager.get_aggregated_identification_risks(session_id)
        if agg_rows:
            sheet_data = [
                {
                    "Target": r.get("target_name", ""),
                    "Source": r.get("source_type", ""),
                    "Table / File": r.get("table_or_file", ""),
                    "Columns involved": r.get("columns_involved", ""),
                    "Categories": r.get("categories", ""),
                    "Explanation": r.get("explanation", ""),
                }
                for r in agg_rows
            ]
            sheet_with_note = [_AGGREGATED_CROSSREF_SAMPLE_NOTE_ROW] + sheet_data
            _excel_safe_dataframe(sheet_with_note).to_excel(
                writer, sheet_name="Cross-ref data – ident. risk", index=False
            )
    if fail_rows:
        _excel_safe_dataframe(_enrich_failures(fail_rows)).to_excel(
            writer, sheet_name=_SHEET_SCAN_FAILURES, index=False
        )
    inv_rows = []
    if hasattr(db_manager, "get_data_source_inventory"):
        inv_rows = db_manager.get_data_source_inventory(session_id) or []

    # Build a lookup of target_name -> target.type from the session config.
    # This gives the REAL connector type (smb, sharepoint_online, filesystem, database, etc.)
    # used by the scanner, not just the generic source_type from findings (database/filesystem).
    targets_config_lookup: dict[str, str] = {}
    for t_cfg in (config or {}).get("targets", []) or []:
        if isinstance(t_cfg, dict):
            name = (t_cfg.get("name") or "").strip()
            typ = (t_cfg.get("type") or "").strip()
            if name and typ:
                targets_config_lookup[name] = typ

    # Collect target names from findings that have no inventory row.
    # Use the configured target type when available, fall back to inference from findings.
    inv_target_names = {ir.get("target_name", "") for ir in inv_rows}
    targets_with_findings: dict[str, str] = {}  # target_name -> source_type
    for r in db_rows_for_sheets:
        t = r.get("target_name", "")
        if t and t not in inv_target_names:
            targets_with_findings[t] = targets_config_lookup.get(t, "database")
    for r in fs_rows_for_sheets:
        t = r.get("target_name", "")
        if t and t not in inv_target_names:
            targets_with_findings[t] = targets_config_lookup.get(t, "filesystem")
    for r in app_rows_for_sheets or []:
        t = r.get("target_name", "")
        if t and t not in inv_target_names:
            targets_with_findings[t] = (
                targets_config_lookup.get(t) or r.get("source_type") or "application"
            )

    # Build inventory sheet rows: persisted rows first, then not_probed for uncovered targets
    inv_sheet_rows = []
    internal_inv_rows = []
    include_internal_inventory_details = bool(
        report_cfg.get("include_internal_inventory_details", False)
    )
    for r in inv_rows:
        executive_details, technical_details = _split_inventory_details(
            r.get("raw_details", "") or ""
        )
        inv_sheet_rows.append(
            {
                "Target": r.get("target_name", ""),
                "Source type": r.get("source_type", ""),
                "Product": r.get("product", "") or "",
                "Product version": r.get("product_version", "") or "",
                "Protocol/API version": r.get("protocol_or_api_version", "") or "",
                "Transport security": r.get("transport_security", "") or "",
                "Inventory details (executive)": executive_details,
            }
        )
        if technical_details:
            internal_inv_rows.append(
                {
                    "Target": r.get("target_name", ""),
                    "Source type": r.get("source_type", ""),
                    "Product": r.get("product", "") or "",
                    "Product version": r.get("product_version", "") or "",
                    "Protocol/API version": r.get("protocol_or_api_version", "") or "",
                    "Transport security": r.get("transport_security", "") or "",
                    "Inventory details (technical)": technical_details,
                }
            )

    # Add not_probed rows for targets with findings but no persisted inventory
    for target_name, source_type in targets_with_findings.items():
        inv_sheet_rows.append(
            {
                "Target": target_name,
                "Source type": source_type,
                "Product": "",
                "Product version": "",
                "Protocol/API version": "",
                "Transport security": "not_probed",
                "Inventory details (executive)": "not_probed: no connector-specific inventory probe ran for this target; findings exist for it",
            }
        )

    # Write the inventory sheet when there are rows (either from inventory or from findings reconciliation)
    if inv_sheet_rows:
        _excel_safe_dataframe(inv_sheet_rows).to_excel(
            writer, sheet_name=_SHEET_DATA_SOURCE_INVENTORY, index=False
        )
        if include_internal_inventory_details and internal_inv_rows:
            _excel_safe_dataframe(internal_inv_rows).to_excel(
                writer, sheet_name=_SHEET_DATA_SOURCE_INVENTORY_INTERNAL, index=False
            )
    _write_postgres_posture_sheet(writer, _postgres_posture_rows(inv_rows))
    # Opt-in strong-crypto sheet (Order 5): only when rows exist (flag was on).
    crypto_rows: list[dict] = []
    if hasattr(db_manager, "get_crypto_controls_audit"):
        crypto_rows = db_manager.get_crypto_controls_audit(session_id) or []
    if crypto_rows:
        crypto_sheet = [
            {
                "Target": r.get("target_name", "") or "",
                "Connection type": r.get("connection_type", "") or "",
                "Strong crypto": r.get("strong_crypto_result", "") or "",
                "Details": r.get("strong_crypto_details", "") or "",
                "Inferred controls": r.get("inferred_controls_summary", "") or "",
            }
            for r in crypto_rows
        ]
        # Disclaimer row: TLS probe + Phase 3 name heuristics are best-effort only.
        crypto_sheet.insert(
            0,
            {
                "Target": "(note)",
                "Connection type": "",
                "Strong crypto": "",
                "Details": (
                    "Best-effort TLS/crypto validation when scan.validate_crypto was enabled. "
                    "Not a compliance certification. "
                    "See also the Data source inventory sheet (same workbook) for "
                    "product/version/transport."
                ),
                "Inferred controls": (
                    "Inferred controls are heuristic name-pattern counts only "
                    "(not verified anonymisation). Not a LGPD/GDPR compliance claim — "
                    "human review required."
                ),
            },
        )
        _excel_safe_dataframe(crypto_sheet).to_excel(
            writer, sheet_name=_SHEET_CRYPTO_CONTROLS, index=False
        )
    if stub_detail:
        _excel_safe_dataframe(
            stub_detail_sheet_rows(
                sheet_label="Recommendations",
                retained_count=detail_count,
                tint=tint,
            )
        ).to_excel(writer, sheet_name="Recommendations", index=False)
    else:
        overrides = report_cfg.get("recommendation_overrides", [])
        path_like_sheets = list(fs_rows_for_sheets) + list(app_rows_for_sheets)
        recs = _recommendations_rows(
            db_rows_for_sheets,
            path_like_sheets,
            recommendation_overrides=overrides if overrides else None,
        )
        if agg_rows:
            recs.insert(0, _aggregated_identification_recommendation_row())
        if db_high_keys or fs_high_keys:
            recs.insert(0, _minor_crossref_recommendation_row())
        _excel_safe_dataframe(recs).to_excel(
            writer, sheet_name="Recommendations", index=False
        )
        praise = _praise_rows(
            db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets
        )
        if praise:
            _excel_safe_dataframe(praise).to_excel(
                writer, sheet_name=_SHEET_PRAISE_CONTROLS, index=False
            )
    if config and not stub_detail:
        from report.governance_lens import (
            GovernanceLensGenerator,
            apply_governance_risk_level_style,
            governance_lens_feature_allowed,
            governance_result_to_excel_rows,
        )

        if governance_lens_feature_allowed(config):
            try:
                gov_result = GovernanceLensGenerator(config).generate_from_rows(
                    db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets
                )
                gov_sheet = "Governance View"
                _excel_safe_dataframe(
                    governance_result_to_excel_rows(gov_result)
                ).to_excel(writer, sheet_name=gov_sheet, index=False)
                apply_governance_risk_level_style(
                    writer, gov_sheet, gov_result.risk_level
                )
            except Exception:
                _logger.exception("Governance Lens sheet generation failed")
    trends = _trends_rows(
        db_manager,
        session_id,
        current_db,
        current_fs,
        current_fail,
        current_started_at,
        current_app=current_app,
    )
    _excel_safe_dataframe(trends).to_excel(
        writer, sheet_name="Trends - Session comparison", index=False
    )
    if stub_detail:
        _excel_safe_dataframe(
            stub_detail_sheet_rows(
                sheet_label=_SHEET_HEATMAP_DATA,
                retained_count=detail_count,
                tint=tint,
            )
        ).to_excel(writer, sheet_name=_SHEET_HEATMAP_DATA, index=False)
        heatmap_rows = []
    else:
        heatmap_rows = [
            {"target": r.get("target_name"), "sensitivity": r.get("sensitivity_level")}
            for r in db_rows_for_sheets + fs_rows_for_sheets + app_rows_for_sheets
        ]
    if heatmap_rows:
        summary = (
            pd.DataFrame(heatmap_rows)
            .groupby(["target", "sensitivity"])
            .size()
            .unstack(fill_value=0)
        )
        _excel_safe_dataframe(summary.reset_index()).to_excel(
            writer, sheet_name=_SHEET_HEATMAP_DATA, index=False
        )
        # Embed heatmap image below the table (no overlap); scale to fit letter/A4 when printed
        safe_heatmap = (
            _heatmap_path_under_output_dir(heatmap_path, output_dir)
            if heatmap_path
            else None
        )
        if safe_heatmap and getattr(writer, "engine", None) == "openpyxl":
            try:
                ws = writer.sheets[_SHEET_HEATMAP_DATA]
                n_data_rows = len(summary) + 1  # header + data
                image_anchor_row = n_data_rows + 2  # gap of 2 rows below table
                img = OpenpyxlImage(str(safe_heatmap))
                # Size for ~5"×3" at 96dpi so sheet (table + image) fits one page
                img.width = 480
                img.height = 288
                ws.add_image(img, f"A{image_anchor_row}")
                # Fit sheet to one page when printed (letter/A4)
                ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
                ws.page_setup.fitToWidth = 1
                ws.page_setup.fitToHeight = 1
            except Exception:
                pass


def _apply_trial_row_cap(
    db_rows: list[dict],
    fs_rows: list[dict],
    cap: int,
    app_rows: list[dict] | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    """
    Limit combined DB + filesystem + application finding rows for trial/POC licenses;
    append one watermark row.
    """
    app = list(app_rows or [])
    if cap <= 0:
        return db_rows, fs_rows, app
    total = len(db_rows) + len(fs_rows) + len(app)
    if total <= cap:
        return db_rows, fs_rows, app
    out_db: list[dict] = []
    out_fs: list[dict] = []
    out_app: list[dict] = []
    remaining = cap
    for r in db_rows:
        if remaining <= 0:
            break
        out_db.append(r)
        remaining -= 1
    for r in fs_rows:
        if remaining <= 0:
            break
        out_fs.append(r)
        remaining -= 1
    for r in app:
        if remaining <= 0:
            break
        out_app.append(r)
        remaining -= 1
    sample = (
        app[0] if app else (fs_rows[0] if fs_rows else (db_rows[0] if db_rows else {}))
    )
    if sample:
        teaser = {k: "" for k in sample}
        teaser["target_name"] = "[Data Boar trial]"
        teaser["file_name"] = teaser.get("file_name", "") or "poc_preview"
        teaser["column_name"] = teaser.get("column_name", "") or "—"
        teaser["pattern_detected"] = "TRIAL_WATERMARK"
        teaser["sensitivity_level"] = "LOW"
        teaser["sample_value"] = (
            "POC: full discovery requires a paid license. Contact sales."
        )
        if app or (not fs_rows and not db_rows):
            out_app = list(out_app) + [teaser]
        else:
            out_fs = list(out_fs) + [teaser]
    return out_db, out_fs, out_app


def _build_report_info(
    session_id: str,
    meta: dict,
    about: dict,
    db_rows: list[dict],
    fs_rows: list[dict],
    license_ctx: Any | None = None,
    config: dict | None = None,
    app_rows: list[dict] | None = None,
) -> list[dict]:
    """Build the Report info sheet rows (session + tenant/technician + about + brief compatibility notes)."""
    report_info: list[dict] = []
    if license_ctx is not None:
        report_info.extend(
            [
                {"Field": "License state", "Value": getattr(license_ctx, "state", "—")},
                {
                    "Field": "License mode",
                    "Value": getattr(license_ctx, "mode", "—"),
                },
                {
                    "Field": "Licensed customer (token)",
                    "Value": getattr(license_ctx, "customer_name", "") or "—",
                },
                {
                    "Field": "License expiration (UTC)",
                    "Value": getattr(license_ctx, "expires_at_iso", "") or "—",
                },
                {
                    "Field": "License issuer (token)",
                    "Value": getattr(license_ctx, "issuer_id", "") or "—",
                },
                {
                    "Field": "License environment",
                    "Value": getattr(license_ctx, "environment", "") or "—",
                },
            ]
        )
    report_info.extend(
        [
            {"Field": "Session ID", "Value": session_id},
            {"Field": "Started at", "Value": meta["started_at"] or "—"},
            {"Field": "Tenant / Customer", "Value": meta["tenant_name"] or "—"},
            {"Field": "Technician / Operator", "Value": meta["technician_name"] or "—"},
        ]
    )
    from report.jurisdiction_hints import build_jurisdiction_hint_report_rows

    path_like = list(fs_rows) + list(app_rows or [])
    _hint_rows = build_jurisdiction_hint_report_rows(db_rows, path_like, config, meta)
    if _hint_rows:
        report_info.extend(_hint_rows)
    if meta.get("config_scope_hash"):
        report_info.append(
            {"Field": "Config scope hash", "Value": meta["config_scope_hash"]}
        )
    report_info.extend(
        [
            {"Field": "Application", "Value": about["name"]},
            {"Field": "Version", "Value": about["version"]},
            # #856 (E.9): auditors must see adulterated vs validated builds.
            {"Field": "Build trust", "Value": about.get("build_trust", "unknown")},
            {
                "Field": "Integrity state",
                "Value": about.get("integrity_state", "unknown"),
            },
            # #1765: pending release severity is loud for auditors, never a gate.
            {"Field": "Advisory", "Value": about.get("advisory", "unknown")},
            {"Field": "Author", "Value": about["author"]},
            {"Field": "License", "Value": about["license"]},
            {"Field": "Copyright", "Value": about["copyright"]},
        ]
    )

    # Brief CNPJ format compatibility note (legacy numeric vs alphanumeric)
    # Count distinct columns that have findings with LGPD_CNPJ and/or LGPD_CNPJ_ALNUM patterns.
    cnpj_numeric_columns: set[tuple[str, str]] = set()
    cnpj_alnum_columns: set[tuple[str, str]] = set()
    for row in list(db_rows) + list(fs_rows) + list(app_rows or []):
        pats = split_patterns(row.get("pattern_detected") or "")
        if not pats:
            continue
        col_name = (row.get("column_name") or row.get("file_name") or "").strip()
        target = (row.get("target_name") or "").strip()
        key = (target, col_name)
        if "LGPD_CNPJ_ALNUM" in pats:
            cnpj_alnum_columns.add(key)
        if "LGPD_CNPJ" in pats:
            cnpj_numeric_columns.add(key)

    if cnpj_numeric_columns or cnpj_alnum_columns:
        legacy_only = len(cnpj_numeric_columns - cnpj_alnum_columns)
        alnum_only = len(cnpj_alnum_columns - cnpj_numeric_columns)
        mixed = len(cnpj_numeric_columns & cnpj_alnum_columns)
        note = (
            "CNPJ formats (legacy numeric vs alphanumeric) – "
            f"Legacy numeric: {legacy_only} columns; "
            f"Alphanumeric: {alnum_only} columns; Mixed: {mixed} columns"
        )
        report_info.append({"Field": _REPORT_INFO_CNPJ_FORMAT_COMPAT, "Value": note})

    if license_ctx is not None:
        report_info.append(
            {
                "Field": "License summary (footer)",
                "Value": (
                    f"state={getattr(license_ctx, 'state', '')}; "
                    f"customer={getattr(license_ctx, 'customer_name', '') or '—'}; "
                    f"expires_utc={getattr(license_ctx, 'expires_at_iso', '') or '—'}"
                ),
            }
        )

    return report_info


def _licensed_report(build: Callable[..., str | None]) -> Callable[..., str | None]:
    """Evaluate the licence again for the report that *build* generates."""

    @wraps(build)
    def run(
        db_manager: Any,
        session_id: str,
        output_dir: str = ".",
        config: dict | None = None,
    ) -> str | None:
        if not config:
            return build(db_manager, session_id, output_dir, config)
        from core.licensing.guard import get_license_guard

        with get_license_guard(config).report_scope(session_id):
            return build(db_manager, session_id, output_dir, config)

    return run


@_licensed_report
def generate_report(
    db_manager: Any,
    session_id: str,
    output_dir: str = ".",
    config: dict | None = None,
) -> str | None:
    """
    Read session from db_manager (database, filesystem, application findings, scan_failures);
    write Excel and heatmap. Return path to Excel file or None.
    Includes "Report info" (session + tenant), "Trends - Session comparison" when previous run exists.
    Optional config: if provided, report.recommendation_overrides and other report options are applied.
    """
    db_rows, fs_rows, app_rows, fail_rows = db_manager.get_findings(session_id)
    if not db_rows and not fs_rows and not app_rows and not fail_rows:
        return None
    path_like = list(fs_rows) + list(app_rows)
    if (
        (config or {})
        .get("detection", {})
        .get("aggregated_identification_enabled", True)
    ):
        agg_records = run_aggregation(db_rows, path_like, session_id, config)
        db_manager.save_aggregated_identification_risks(session_id, agg_records)
    current_db = len(db_rows)
    current_fs = len(fs_rows)
    current_app = len(app_rows)
    current_fail = len(fail_rows)
    report_cfg, db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets = (
        _get_report_config_and_filtered_rows(config, db_rows, fs_rows, app_rows)
    )
    suggested_review_rows = _build_suggested_review_rows(
        db_rows, fs_rows, config, app_rows
    )
    lic_ctx = None
    report_rows_capped = False
    if config:
        from core.licensing.guard import get_license_guard

        guard = get_license_guard(config)
        lic_ctx = guard.context
        granted = guard.tier_context
        cap = None
        if (
            granted.state in ("VALID", "GRACE", "OPEN")
            and granted.trial
            and granted.max_report_rows > 0
        ):
            cap = granted.max_report_rows
        if cap:
            db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets = (
                _apply_trial_row_cap(
                    db_rows_for_sheets, fs_rows_for_sheets, cap, app_rows_for_sheets
                )
            )
            report_rows_capped = True
    db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets = (
        _remove_suggested_review_from_main_sheets(
            db_rows_for_sheets, fs_rows_for_sheets, report_cfg, app_rows_for_sheets
        )
    )
    meta = _get_session_metadata(db_manager, session_id)
    current_started_at = meta["started_at"]
    about = get_about_info()
    dl_reason = dl_not_run_reason(db_manager, session_id)
    meta["dl_not_run_reason"] = dl_reason  # also read by the scan manifest
    report_info = _build_report_info(
        session_id,
        meta,
        about,
        db_rows_for_sheets,
        fs_rows_for_sheets,
        license_ctx=lic_ctx,
        config=config,
        app_rows=app_rows_for_sheets,
    )
    if dl_reason:
        report_info.append(
            {"Field": DL_NOT_RUN_FIELD, "Value": dl_not_run_text(dl_reason)}
        )
    # S2a wave-2c / M-TRUST-02: Excel trust watermark + untrusted detail stubs.
    from report.trust_tint import resolve_excel_trust_tint, trust_tint_report_info_rows

    trust_tint = resolve_excel_trust_tint(config)
    tint_rows = trust_tint_report_info_rows(trust_tint)
    if tint_rows:
        report_info = tint_rows + report_info
    # #2306 (section 14): coverage per target from the generic inventory block.
    coverage_rows: list[dict] = []
    if hasattr(db_manager, "get_data_source_inventory"):
        finding_targets = {
            str(r.get("target_name") or "")
            for r in list(db_rows) + list(fs_rows) + list(app_rows)
        }
        coverage_rows = _coverage_rows(
            db_manager.get_data_source_inventory(session_id) or [], finding_targets
        )
    partial_count = sum(1 for r in coverage_rows if r["Coverage"] == "PARTIAL")
    if partial_count:
        report_info = report_info + [
            {
                "Field": "Coverage",
                "Value": (
                    f"PARTIAL: {partial_count} target(s) with objects not scanned "
                    "(see Target coverage)"
                ),
            }
        ]
    lic_footer = None
    if lic_ctx is not None:
        lic_footer = f"License: {lic_ctx.state}"
        if lic_ctx.watermark:
            lic_footer = f"{lic_footer} ({lic_ctx.watermark})"
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    out_stem = Path(output_dir) / f"Relatorio_Auditoria_{session_id[:16]}"
    # Create heatmap PNG first so we can embed it in the Heatmap data sheet
    # (skip when untrusted stubs — no detail findings exported).
    heatmap_path = None
    if not trust_tint.get("detail_sheets_stub"):
        heatmap_path = _create_heatmap(
            db_rows_for_sheets,
            fs_rows_for_sheets,
            output_dir,
            session_id,
            license_footer=lic_footer,
            app_rows=app_rows_for_sheets,
        )
    primary_path: Path | None = None
    for fmt in spreadsheet_formats(config):
        out_path = Path(f"{out_stem}.{fmt}")
        engine = _SPREADSHEET_ENGINES[fmt]
        with pd.ExcelWriter(out_path, engine=engine) as writer:
            _write_excel_sheets(
                writer,
                session_id,
                report_cfg,
                copy.deepcopy(db_rows_for_sheets),
                copy.deepcopy(fs_rows_for_sheets),
                config,
                fail_rows,
                db_manager,
                current_db,
                current_fs,
                current_fail,
                current_started_at,
                report_info,
                output_dir,
                heatmap_path=heatmap_path,
                suggested_review_rows=copy.deepcopy(suggested_review_rows),
                trust_tint=trust_tint,
                app_rows_for_sheets=copy.deepcopy(app_rows_for_sheets),
                current_app=current_app,
                coverage_rows=coverage_rows,
            )
        if primary_path is None or fmt == "xlsx":
            primary_path = out_path
    try:
        write_scan_evidence_artifacts(
            output_dir=output_dir,
            session_id=session_id,
            meta=meta,
            about=about,
            config=config,
            db_rows=db_rows,
            fs_rows=fs_rows,
            fail_rows=fail_rows,
            report_rows_capped=report_rows_capped,
            app_rows=app_rows,
        )
    except Exception:
        _logger.exception(
            "Falha ao gravar manifest/POC_SUMMARY (evidência + APG); Excel já foi emitido."
        )
    return str(primary_path) if primary_path else None


@_licensed_report
def generate_session_heatmap(
    db_manager: Any,
    session_id: str,
    output_dir: str = ".",
    config: dict | None = None,
) -> str | None:
    """
    PNG heatmap only for a session (no Excel). Uses the same row filters as ``generate_report``.
    """
    db_rows, fs_rows, app_rows, _fail_rows = db_manager.get_findings(session_id)
    if not db_rows and not fs_rows and not app_rows:
        return None
    report_cfg, db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets = (
        _get_report_config_and_filtered_rows(config, db_rows, fs_rows, app_rows)
    )
    lic_ctx = None
    if config:
        from core.licensing.guard import get_license_guard

        guard = get_license_guard(config)
        lic_ctx = guard.context
        granted = guard.tier_context
        cap = None
        if (
            granted.state in ("VALID", "GRACE", "OPEN")
            and granted.trial
            and granted.max_report_rows > 0
        ):
            cap = granted.max_report_rows
        if cap:
            db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets = (
                _apply_trial_row_cap(
                    db_rows_for_sheets, fs_rows_for_sheets, cap, app_rows_for_sheets
                )
            )
    db_rows_for_sheets, fs_rows_for_sheets, app_rows_for_sheets = (
        _remove_suggested_review_from_main_sheets(
            db_rows_for_sheets, fs_rows_for_sheets, report_cfg, app_rows_for_sheets
        )
    )
    lic_footer = None
    if lic_ctx is not None:
        lic_footer = f"License: {lic_ctx.state}"
        if lic_ctx.watermark:
            lic_footer = f"{lic_footer} ({lic_ctx.watermark})"
    return _create_heatmap(
        db_rows_for_sheets,
        fs_rows_for_sheets,
        output_dir,
        session_id,
        license_footer=lic_footer,
        app_rows=app_rows_for_sheets,
    )
