"""Leitura da chave da Mistral (research.md R7, FR-018, FR-019): quote-aware e sem exceção."""

from __future__ import annotations

from pathlib import Path

import pytest

from src_etl.categorias import config
from src_etl.etl import enriquecer


@pytest.fixture(autouse=True)
def _sem_chave_no_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("MISTRAL_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def _env(tmp_path: Path, texto: str) -> Path:
    p = tmp_path / ".env"
    p.write_text(texto, encoding="utf-8")
    return p


def test_sem_chave_devolve_none_sem_excecao(tmp_path: Path):
    assert config.obter_chave_mistral(tmp_path / "nao-existe") is None
    assert config.obter_chave_mistral(_env(tmp_path, "OUTRA=1\n")) is None
    assert config.obter_chave_mistral(_env(tmp_path, "MISTRAL_KEY=\n")) is None


def test_arquivo_ilegivel_nao_levanta(tmp_path: Path):
    p = tmp_path / ".env"
    p.write_bytes(b"\xff\xfe\x00MISTRAL_KEY=\x80\x81")  # não é UTF-8
    assert config.obter_chave_mistral(p) is None


def test_valor_entre_aspas_com_cerquilha_e_lido_inteiro(tmp_path: Path):
    assert config.obter_chave_mistral(_env(tmp_path, 'MISTRAL_KEY="abc#def"\n')) == "abc#def"
    assert config.obter_chave_mistral(_env(tmp_path, "MISTRAL_KEY='abc#def'\n")) == "abc#def"


def test_comentario_inline_sem_aspas_e_descartado(tmp_path: Path):
    assert config.obter_chave_mistral(_env(tmp_path, "MISTRAL_KEY=abc  # inline\n")) == "abc"


def test_nome_alternativo(tmp_path: Path):
    assert config.obter_chave_mistral(_env(tmp_path, "MISTRAL_API_KEY=xyz\n")) == "xyz"


def test_env_prevalece_sobre_ambiente(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MISTRAL_KEY", "do-ambiente")
    assert config.obter_chave_mistral(_env(tmp_path, "MISTRAL_KEY=do-env\n")) == "do-env"
    assert config.obter_chave_mistral(tmp_path / "nao-existe") == "do-ambiente"
    monkeypatch.delenv("MISTRAL_KEY")
    monkeypatch.setenv("MISTRAL_API_KEY", "alt-ambiente")
    assert config.obter_chave_mistral(tmp_path / "nao-existe") == "alt-ambiente"


def test_carregar_chave_mantem_contrato_sem_chave(tmp_path: Path):
    with pytest.raises(RuntimeError) as exc:
        enriquecer.carregar_chave(tmp_path / "nao-existe")
    assert str(exc.value) == "Defina MISTRAL_KEY (ou MISTRAL_API_KEY) no .env"


def test_carregar_chave_e_quote_aware(tmp_path: Path):
    assert enriquecer.carregar_chave(_env(tmp_path, 'MISTRAL_KEY="abc#def"\n')) == "abc#def"


def test_carregar_chave_delega_a_obter_chave_mistral(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "obter_chave_mistral", lambda env_path=".env": "delegada")
    assert enriquecer.carregar_chave(tmp_path / ".env") == "delegada"
