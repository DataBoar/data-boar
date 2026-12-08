"""HTTPS dashboard bind without a certificate file fails loud, exit 2 (5.12 lint gate).

``main()`` passed ``cert_str`` (``str | None``) straight to ``load_cert_chain``; a
missing certificate surfaced as a ``TypeError`` inside ``ssl``. The guard turns it
into the same ``Dashboard transport error`` / exit 2 the bind options already use.
"""

from __future__ import annotations

import pytest


def test_https_cert_chain_without_cert_exits_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import main as main_module

    with pytest.raises(SystemExit) as ei:
        main_module._https_cert_chain(None, None)
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert "Dashboard transport error" in err
    assert "certificate" in err


def test_https_cert_chain_passes_cert_and_key_through() -> None:
    import main as main_module

    assert main_module._https_cert_chain("/c.pem", "/k.pem") == ("/c.pem", "/k.pem")
    assert main_module._https_cert_chain("/c.pem", None) == ("/c.pem", None)
