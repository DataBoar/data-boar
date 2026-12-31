"""Shared XLSX sanitization helpers to prevent Excel formula injection (CWE-1236)."""

from __future__ import annotations

from typing import Any

import pandas as pd
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def excel_sanitize_cell(value: object) -> object:
    """Drop control characters openpyxl rejects, then prefix formula-like strings as text."""
    if isinstance(value, str):
        # Removal comes first: it may leave a formula prefix at the start.
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
        if value.startswith(FORMULA_PREFIXES):
            return "'" + value
    return value


def excel_safe_dataframe(data: Any) -> pd.DataFrame:
    """Build DataFrame with every cell sanitized against formula execution."""
    df = pd.DataFrame(data)
    return df.map(excel_sanitize_cell)
