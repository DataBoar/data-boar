"""The DL model is never downloaded unless the operator opts in (#2553)."""

from __future__ import annotations

import logging
import socket
from typing import Any

import pytest

import core.dl_backend as dl

_TERMS = [("passport number", 1), ("sunny weather", 0)]


class _Embedder:
    """Stands in for SentenceTransformer with an empty local cache."""

    def __init__(self, name: str, *, local_files_only: bool = False) -> None:
        if local_files_only:
            raise OSError("model is not in the local cache")
        socket.create_connection(("192.0.2.1", 443), timeout=1)

    def encode(self, texts: list[str], convert_to_numpy: bool = True) -> Any:
        return [[float(len(t)), 1.0] for t in texts]


class _Classifier:
    def __init__(self, **kwargs: Any) -> None:
        pass

    def fit(self, x: Any, y: Any) -> None:
        pass


@pytest.fixture
def connections(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    attempts: list[Any] = []

    def _blocked(address: Any, *args: Any, **kwargs: Any) -> None:
        attempts.append(address)

    monkeypatch.delenv("DATA_BOAR_DL_ALLOW_DOWNLOAD", raising=False)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(dl, "_DL_AVAILABLE", True)
    monkeypatch.setattr(dl, "_SentenceTransformer", _Embedder)
    monkeypatch.setattr(dl, "_LogisticRegression", _Classifier)
    return attempts


def test_default_never_uses_the_network_and_says_dl_is_off(
    connections: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="core.dl_backend"):
        clf = dl.DLClassifier(_TERMS)
    assert connections == []
    assert clf.is_ready is False
    assert "DATA_BOAR_DL_ALLOW_DOWNLOAD" in caplog.text


@pytest.mark.parametrize("value", ["0", "false", "no", ""])
def test_a_false_opt_in_does_not_download(
    connections: list[Any], monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("DATA_BOAR_DL_ALLOW_DOWNLOAD", value)
    assert dl.DLClassifier(_TERMS).is_ready is False
    assert connections == []


def test_explicit_opt_in_downloads(
    connections: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_BOAR_DL_ALLOW_DOWNLOAD", "1")
    assert dl.DLClassifier(_TERMS).is_ready is True
    assert len(connections) == 1
