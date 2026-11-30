"""Negative filter guard for SharePoint Online (D2238-10, design 2238).

The compound-suffix contract (#2238) must stay an *extension* of the config
exclusion, not a hole in it: a file whose suffix is outside every list is still
ignored in silence — not downloaded, no finding, no failure. The SMB side of
this guard lives in the QA acceptance file
(``test_guard_2238_smb_sufixo_fora_das_listas_continua_ignorado_em_silencio``);
this is the SharePoint Online half the design asks for, reusing the QA fake
Graph harness (loopback literals only, never dialed).
"""

from __future__ import annotations


from tests.test_share_compound_suffix_acceptance import _sharepoint_online_scan


def test_D2238_10_sponline_sufixo_fora_das_listas_continua_ignorado_em_silencio(
    monkeypatch,
):
    """D2238-10: ``dados.rar`` is never downloaded and reports nothing."""
    db, fake = _sharepoint_online_scan(
        monkeypatch, {"dados.rar": b"Rar!\x1a\x07\x00not-really"}
    )
    assert not any(
        str(request.url).endswith("/content") for request in fake.requests
    ), "the item was downloaded even though no list matches its suffix"
    assert db.findings == [], db.findings
    assert db.failures == [], db.failures
