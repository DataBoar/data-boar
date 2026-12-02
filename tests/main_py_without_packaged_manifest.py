"""Test-only CLI launcher: run main.py as if no packaged integrity manifest exists."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path
from unittest.mock import patch

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MISSING_PACKAGED_MANIFEST = Path("/nonexistent/integrity_manifest.json")


def _absent_packaged_manifest_path() -> Path:
    return _MISSING_PACKAGED_MANIFEST


def main() -> None:
    argv = ["main.py", *sys.argv[1:]]
    with patch(
        "core.integrity_signed_manifest.packaged_manifest_path",
        _absent_packaged_manifest_path,
    ):
        sys.argv = argv
        runpy.run_path(str(_REPO_ROOT / "main.py"), run_name="__main__")


if __name__ == "__main__":
    main()
