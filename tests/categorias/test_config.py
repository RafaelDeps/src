"""Configuração: caminhos padrão, cache e resolução do modo."""

from __future__ import annotations

from pathlib import Path

import pytest

from src_etl.categorias import config


def test_caminhos_padrao():
    assert config.ACOES_PADRAO == Path("data/serra")
    assert config.ARQUIVO_PADRAO == Path("estado/categorias_inferidas.json")
    assert config.RELATORIO_PADRAO == Path("data/categorias_relatorio.json")
    assert config.MANIFESTO_PADRAO == Path("config/modelo-aberto.json")


def test_dir_cache_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert config.dir_cache() == tmp_path / "src-etl"


def test_dir_cache_padrao_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config.dir_cache() == tmp_path / ".cache" / "src-etl"


def test_dir_cache_xdg_vazio_usa_padrao(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("XDG_CACHE_HOME", "")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config.dir_cache() == tmp_path / ".cache" / "src-etl"


def test_resolver_modo_auto(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert config.resolver_modo("auto") == "ci"
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    assert config.resolver_modo("auto") == "local"
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert config.resolver_modo("auto") == "local"


def test_resolver_modo_explicito_prevalece(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert config.resolver_modo("local") == "local"
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert config.resolver_modo("ci") == "ci"


def test_resolver_modo_invalido():
    with pytest.raises(ValueError):
        config.resolver_modo("nuvem")
