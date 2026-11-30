"""Unit coverage for the public archive_temp_suffix helper (D2238-6, design 2238).

The helper moves from connectors/smb_connector.py (``_archive_temp_suffix``) to
``core/archives.py`` so every share connector can keep ``.tar.gz``-style compound
suffixes on the temp copy (design 2238, contract §1, change 1). The behaviour is
identical to the SMB-only original; these are its measured cases in the new home.
"""

from __future__ import annotations

from core.archives import archive_temp_suffix


def test_D2238_6_compound_in_allowed_keeps_compound():
    """D2238-6: compound suffix listed -> the temp copy keeps the compound."""
    assert (
        archive_temp_suffix("x.tar.bz2", ".bz2", {".zip", ".tar.bz2", ".bz2"})
        == ".tar.bz2"
    )


def test_D2238_6_compound_not_in_allowed_falls_back_to_simple():
    """D2238-6: compound not listed -> the temp copy uses the simple suffix."""
    assert archive_temp_suffix("x.tar.bz2", ".bz2", {".zip"}) == ".bz2"


def test_D2238_6_upper_case_normalised():
    """D2238-6: upper-case names match a lower-case allowed list."""
    assert archive_temp_suffix("X.TAR.GZ", ".gz", {".tar.gz"}) == ".tar.gz"


def test_D2238_6_name_without_suffix_returns_ext():
    """D2238-6: no suffix in the name -> the caller-provided ext wins."""
    assert archive_temp_suffix("semext", ".bz2", {".tar.bz2"}) == ".bz2"
