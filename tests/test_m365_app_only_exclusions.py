"""Adversarial-review regressions A4 + item 7 of PR #2453 (folder exclusions).

A4 (privacy): an operator exclusion must be honored even when the service returns
folder names in a different Unicode normal form (the fake tenant serves NFD while
the config carries NFC). ``folder_path_excluded`` must compare normalized segments.

Item 7: the same exclusion control under a non-root ``users.root_folder`` — the
config validation refuses exclusions outside the root, and the walk must honor the
remaining ones (control test) including across normal forms (A4 variant).

The scan-level tests reuse the T8.4 acceptance harness (simulated tenant only;
no network, no real credential).
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from connectors import m365_app_only_auth
from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A
from tests.m365_fake_graph import TEST_CLIENT_ID, install_fake_dns
from tests.m365_fake_graph_app_only import (
    FakeTenant,
    UserSpec,
    make_credentials,
)

# ---------------------------------------------------------------------------
# Unit: folder_path_excluded across Unicode normal forms (A4)
# ---------------------------------------------------------------------------


def test_folder_path_excluded_matches_across_nfc_and_nfd() -> None:
    """NFD name from the service matches the NFC exclusion (and vice versa)."""
    nfc = unicodedata.normalize("NFC", "Saúde")
    nfd = unicodedata.normalize("NFD", "Saúde")
    assert nfc != nfd  # the two forms really are different byte strings
    assert m365_app_only_auth.folder_path_excluded((nfd,), ((nfc,),))
    assert m365_app_only_auth.folder_path_excluded((nfc,), ((nfd,),))


def test_folder_path_excluded_is_case_insensitive_after_normalization() -> None:
    nfd_upper = unicodedata.normalize("NFD", "SAÚDE")
    nfc_lower = unicodedata.normalize("NFC", "saúde")
    assert m365_app_only_auth.folder_path_excluded((nfd_upper,), ((nfc_lower,),))


def test_folder_path_excluded_still_refuses_unrelated_names() -> None:
    nfc = unicodedata.normalize("NFC", "Saúde")
    nfd = unicodedata.normalize("NFD", "Saúde")
    # a different folder name is not excluded, in any normal form
    assert not m365_app_only_auth.folder_path_excluded(("Outra",), ((nfc,),))
    # a prefix lookalike is not excluded (per-segment comparison, not substring)
    assert not m365_app_only_auth.folder_path_excluded((nfd + "-deep",), ((nfc,),))
    # a shorter path than the exclusion is not excluded by it
    assert not m365_app_only_auth.folder_path_excluded((), ((nfc,),))


# ---------------------------------------------------------------------------
# Scan level: exclusion honored under a non-root users.root_folder (item 7, A4)
# ---------------------------------------------------------------------------


def test_exclusion_is_honored_under_non_root_root_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: same-form folder name; the exclusion works below ``/Docs``."""
    creds = make_credentials(tmp_path / "creds")
    tree = {
        A.U1: UserSpec({"Docs": {"Privado": {"x.txt": A.CPF_TXT}, "ok.txt": A.CPF_TXT}})
    }
    fake = FakeTenant(creds, TEST_CLIENT_ID, tree)
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds),
        root_folder="/Docs",
        exclude_folders=["/Docs/Privado"],
    )
    out = A.scan(fake, target)
    assert A.paths(out.db) == {f"onedrive:users/{A.U1}/Docs/ok.txt"}, out.db.findings
    # the excluded folder is reported, never silently dropped
    assert any("excluded=1" in d for d in A.failure_details(out.db, "skipped")), (
        out.db.failures
    )


def test_exclusion_across_normal_forms_under_non_root_root_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A4 variant: the service returns the folder in NFD, the config says NFC."""
    creds = make_credentials(tmp_path / "creds")
    nfd = unicodedata.normalize("NFD", "Saúde")
    nfc = unicodedata.normalize("NFC", "Saúde")
    assert nfd != nfc
    tree = {A.U1: UserSpec({"Docs": {nfd: {"x.txt": A.CPF_TXT}, "ata.txt": A.CPF_TXT}})}
    fake = FakeTenant(creds, TEST_CLIENT_ID, tree)
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds),
        root_folder="/Docs",
        exclude_folders=[f"/Docs/{nfc}"],
    )
    out = A.scan(fake, target)
    # The display path uses the server-provided NFD, but the exclusion (NFC) matches
    expected_path = f"onedrive:users/{A.U1}/Docs/ata.txt"
    assert A.paths(out.db) == {expected_path}, out.db.findings
    assert any("excluded=1" in d for d in A.failure_details(out.db, "skipped")), (
        out.db.failures
    )
