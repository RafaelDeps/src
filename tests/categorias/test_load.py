"""Gravação estável e atômica do arquivo de categorias."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src_etl.categorias import load
from src_etl.categorias.extract import ler_arquivo
from datetime import datetime

from src_etl.categorias.extract import ler_acoes
from src_etl.categorias.load import (
    aplicar_acao,
    escrever_resumo_github,
    gravar_arquivo,
    gravar_relatorio,
)
from src_etl.categorias.models import OPCOES, ArquivoCategorias, RelatorioExecucao
from src_etl.categorias.transform import CamposAcao, construir_relatorio, reaplicar

from .conftest import FIXTURES


def _arquivo() -> ArquivoCategorias:
    return ler_arquivo(FIXTURES / "estado.json")


def test_serializacao_estavel(tmp_path: Path):
    destino = tmp_path / "estado" / "categorias.json"
    gravar_arquivo(destino, _arquivo())
    bruto = destino.read_bytes()
    assert not bruto.startswith(b"\xef\xbb\xbf")
    assert bruto.endswith(b"}\n") and not bruto.endswith(b"\n\n")
    texto = bruto.decode("utf-8")
    assert "histórica" in texto and "\\u" not in texto  # ensure_ascii=False
    assert texto.startswith('{\n  "versao_schema": 1,\n  "registros": [\n    {\n      "acao_id": "1001"')
    dados = json.loads(texto)
    assert [r["acao_id"] for r in dados["registros"]] == ["1001", "1002", "1003", "1006", "9999"]
    assert list(dados["registros"][0]) == [
        "acao_id", "processo", "hash_conteudo", "grande_area", "area_tematica",
    ]
    assert dados["registros"][0]["grande_area"]["data"] == "2026-12-06T06:20:11Z"


def test_fixture_ja_esta_em_forma_canonica(tmp_path: Path):
    destino = tmp_path / "c.json"
    gravar_arquivo(destino, _arquivo())
    assert destino.read_bytes() == (FIXTURES / "estado.json").read_bytes()


def test_regravacao_bytes_identicos(tmp_path: Path):
    destino = tmp_path / "c.json"
    gravar_arquivo(destino, _arquivo())
    primeiro = destino.read_bytes()
    gravar_arquivo(destino, ler_arquivo(destino))
    assert destino.read_bytes() == primeiro


def test_ordena_por_chave_natural(tmp_path: Path):
    arq = _arquivo()
    arq.registros.reverse()  # fora de ordem em memória
    destino = tmp_path / "c.json"
    gravar_arquivo(destino, arq)
    ids = [r["acao_id"] for r in json.loads(destino.read_text("utf-8"))["registros"]]
    assert ids == ["1001", "1002", "1003", "1006", "9999"]


def test_gravacao_atomica_falha_mantem_original(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    destino = tmp_path / "c.json"
    destino.write_text("ORIGINAL\n", encoding="utf-8")

    def _falha(*a: object, **k: object) -> None:
        raise OSError("falha simulada")

    monkeypatch.setattr(load.os, "replace", _falha)
    with pytest.raises(OSError):
        gravar_arquivo(destino, _arquivo())
    assert destino.read_text(encoding="utf-8") == "ORIGINAL\n"
    assert os.listdir(tmp_path) == ["c.json"]  # sem temporário órfão


# ------------------------------------------------------------ aplicar_acao (T031)

_META = {
    "origem": "histórica", "modelo": None, "data": "2026-08-30T11:55:11Z", "confianca": None,
}


def _campos() -> CamposAcao:
    return CamposAcao(
        inferidas={"grande_area": "Ciências Sociais Aplicadas"},
        inferencia={"grande_area": _META},
    )


def _acao(tmp_path: Path, **extra: object) -> Path:
    dados = {
        "acao_id": "1", "Processo nº": "P-1", "Título ação": "T", "Resumo": "R",
        "Grande área conhecimento": "", "Área temática principal": "", **extra,
    }
    p = tmp_path / "acao_1.json"
    p.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def test_aplicar_grava_inferida_e_inferencia_sem_tocar_src(tmp_path: Path):
    p = _acao(tmp_path)
    assert aplicar_acao(p, _campos()) is True
    d = json.loads(p.read_text("utf-8"))
    assert d["Grande área conhecimento (inferida)"] == "Ciências Sociais Aplicadas"
    assert d["_inferencia"] == {"grande_area": _META}
    assert d["Grande área conhecimento"] == "" and d["Área temática principal"] == ""
    assert "Área temática principal (inferida)" not in d
    assert (d["Título ação"], d["Resumo"], d["Processo nº"]) == ("T", "R", "P-1")


def test_aplicar_substitui_formato_antigo_de_inferencia(tmp_path: Path):
    p = _acao(tmp_path, _inferencia={"modelo": "m", "quando": "2026-01-01T00:00:00",
                                     "confianca_grande_area": 0.9})
    aplicar_acao(p, _campos())
    assert json.loads(p.read_text("utf-8"))["_inferencia"] == {"grande_area": _META}


def test_aplicar_remove_inferida_residual_quando_src_preenchido(tmp_path: Path):
    p = _acao(
        tmp_path,
        **{"Grande área conhecimento": "Engenharias",
           "Grande área conhecimento (inferida)": "Outros",
           "_inferencia": {"grande_area": _META}},
    )
    assert aplicar_acao(p, CamposAcao()) is True
    d = json.loads(p.read_text("utf-8"))
    assert "Grande área conhecimento (inferida)" not in d
    assert "_inferencia" not in d
    assert d["Grande área conhecimento"] == "Engenharias"


def test_aplicar_nada_a_fazer_nao_escreve(tmp_path: Path):
    p = _acao(tmp_path)
    antes = p.read_bytes()
    assert aplicar_acao(p, CamposAcao()) is False  # negativo/inválido/divergente
    assert p.read_bytes() == antes


def test_aplicar_idempotente(tmp_path: Path):
    p = _acao(tmp_path)
    assert aplicar_acao(p, _campos()) is True
    primeiro = p.read_bytes()
    assert aplicar_acao(p, _campos()) is False
    assert p.read_bytes() == primeiro


def test_aplicar_mantem_inferencia_de_outro_campo(tmp_path: Path):
    p = _acao(
        tmp_path,
        **{"Área temática principal (inferida)": "Cultura",
           "_inferencia": {"area_tematica": {**_META, "origem": "ci-modelo-aberto"}}},
    )
    aplicar_acao(p, _campos())
    d = json.loads(p.read_text("utf-8"))
    assert set(d["_inferencia"]) == {"grande_area", "area_tematica"}
    assert d["Área temática principal (inferida)"] == "Cultura"


def test_aplicar_atomico(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    p = _acao(tmp_path)
    antes = p.read_bytes()

    def _falha(*a: object, **k: object) -> None:
        raise OSError("falha simulada")

    monkeypatch.setattr(load.os, "replace", _falha)
    with pytest.raises(OSError):
        aplicar_acao(p, _campos())
    assert p.read_bytes() == antes
    assert os.listdir(tmp_path) == ["acao_1.json"]


# ------------------------------------------------------------ relatório (T031)


def _relatorio(acoes_dir: Path, agora: datetime) -> RelatorioExecucao:
    acoes = ler_acoes(acoes_dir)
    return construir_relatorio(
        acoes, reaplicar(acoes, _arquivo(), OPCOES), None, quando=agora, fonte="estado.json"
    )


def test_gravar_relatorio_json(tmp_path: Path, acoes_dir: Path, agora: datetime):
    destino = tmp_path / "data" / "categorias_relatorio.json"
    gravar_relatorio(destino, _relatorio(acoes_dir, agora))
    d = json.loads(destino.read_text("utf-8"))
    assert d["quando"] == "2026-12-13T06:20:11Z"
    assert d["hash_divergente"] == ["1003"] and d["orfaos"] == ["9999"]
    assert destino.read_text("utf-8").endswith("}\n")


def test_resumo_github_acrescenta_markdown(
    tmp_path: Path, acoes_dir: Path, agora: datetime, monkeypatch: pytest.MonkeyPatch
):
    resumo = tmp_path / "summary.md"
    resumo.write_text("# anterior\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(resumo))
    assert escrever_resumo_github(_relatorio(acoes_dir, agora)) is True
    texto = resumo.read_text("utf-8")
    assert texto.startswith("# anterior\n")
    assert "Categorias" in texto and "1003" in texto  # hash_divergente listado


def test_resumo_github_sem_variavel_nao_faz_nada(
    acoes_dir: Path, agora: datetime, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert escrever_resumo_github(_relatorio(acoes_dir, agora)) is False
