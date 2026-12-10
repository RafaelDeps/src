"""Fixtures compartilhadas: testes offline, sem Mistral e sem modelo real."""

from __future__ import annotations

import shutil
import socket
from datetime import datetime, timezone
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "categorias"


@pytest.fixture(autouse=True)
def _sem_rede(monkeypatch: pytest.MonkeyPatch) -> None:
    def _proibido(*args: object, **kwargs: object) -> None:
        raise AssertionError("rede proibida nos testes")

    monkeypatch.setattr(socket.socket, "connect", _proibido)
    monkeypatch.setattr(socket, "create_connection", _proibido)


@pytest.fixture
def acoes_dir(tmp_path: Path) -> Path:
    destino = tmp_path / "acoes"
    shutil.copytree(FIXTURES / "acoes", destino)
    return destino


@pytest.fixture
def agora() -> datetime:
    return datetime(2026, 12, 13, 6, 20, 11, tzinfo=timezone.utc)
