"""Leitura de ações e do arquivo de categorias."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from src_etl.categorias.extract import ler_acoes, ler_arquivo
from src_etl.categorias.models import (
    AcoesIlegiveis,
    ArquivoCategorias,
    ArquivoCategoriasInvalido,
)
from src_etl.categorias.transform import hash_conteudo

from .conftest import FIXTURES


def test_ler_acoes_projecao(acoes_dir: Path):
    acoes = {a.acao_id: a for a in ler_acoes(acoes_dir)}
    assert sorted(acoes) == ["1001", "1002", "1003", "1004", "1005", "1006", "1007"]
    a = acoes["1001"]
    assert a.processo == "23158.000001/2020-01"
    assert a.titulo == "Oficina de robótica educacional"
    assert a.ga_src == "Engenharias" and a.at_src == ""
    assert a.caminho == acoes_dir / "acao_1001.json"


def test_ler_acoes_ignora_index_e_faz_strip(tmp_path: Path):
    (tmp_path / "_index.json").write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "acao_7.json").write_text(
        json.dumps({
            "acao_id": "7", "Processo nº": " P-1 ", "Título ação": "T", "Resumo": "R",
            "Grande área conhecimento": "  Outros ", "Área temática principal": "  ",
        }),
        encoding="utf-8",
    )
    (a,) = ler_acoes(tmp_path)
    assert a.ga_src == "Outros" and a.at_src == "" and a.processo == "P-1"


def test_ler_acoes_campos_ausentes_viram_vazio(tmp_path: Path):
    (tmp_path / "acao_8.json").write_text('{"acao_id": "8"}', encoding="utf-8")
    (a,) = ler_acoes(tmp_path)
    assert (a.titulo, a.resumo, a.ga_src, a.at_src, a.processo) == ("", "", "", "", "")


def test_ler_acoes_ilegivel(tmp_path: Path):
    (tmp_path / "acao_9.json").write_text("{quebrado", encoding="utf-8")
    with pytest.raises(AcoesIlegiveis):
        ler_acoes(tmp_path)


def test_ler_acoes_diretorio_inexistente(tmp_path: Path):
    with pytest.raises(AcoesIlegiveis):
        ler_acoes(tmp_path / "nao_existe")


def test_ler_arquivo_valido_fixture():
    arq = ler_arquivo(FIXTURES / "estado.json")
    assert isinstance(arq, ArquivoCategorias)
    assert [r.acao_id for r in arq.registros] == ["1001", "1002", "1003", "1006", "9999"]
    # categoria positiva fora das opções carrega sem levantar
    assert arq.registros[0].area_tematica.categoria == "Astrologia aplicada"  # type: ignore[union-attr]


def test_hashes_das_fixtures_coerentes(acoes_dir: Path):
    acoes = {a.acao_id: a for a in ler_acoes(acoes_dir)}
    arq = ler_arquivo(FIXTURES / "estado.json")
    regs = {r.acao_id: r for r in arq.registros}
    for i in ("1001", "1002", "1006"):
        assert regs[i].hash_conteudo == hash_conteudo(acoes[i].titulo, acoes[i].resumo)
    assert regs["1003"].hash_conteudo != hash_conteudo(acoes["1003"].titulo, acoes["1003"].resumo)
    assert regs["1002"].processo != acoes["1002"].processo
    assert "9999" not in acoes


@pytest.mark.parametrize("conteudo", [None, "", "   \n\t "])
def test_ler_arquivo_ausente_ou_vazio(tmp_path: Path, caplog: pytest.LogCaptureFixture, conteudo):
    p = tmp_path / "estado.json"
    if conteudo is not None:
        p.write_text(conteudo, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        arq = ler_arquivo(p)
    assert arq.registros == [] and arq.versao_schema == 1
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize(
    "conteudo",
    [
        "{nao e json",
        '{"versao_schema": 1}',
        '{"versao_schema": 2, "registros": []}',
        '{"versao_schema": 1, "registros": [{"acao_id": "1"}]}',
        "[]",
    ],
)
def test_ler_arquivo_invalido(tmp_path: Path, conteudo: str):
    p = tmp_path / "estado.json"
    p.write_text(conteudo, encoding="utf-8")
    with pytest.raises(ArquivoCategoriasInvalido):
        ler_arquivo(p)
    assert p.read_text(encoding="utf-8") == conteudo


def test_ler_arquivo_acao_id_duplicado(tmp_path: Path):
    dados = json.loads((FIXTURES / "estado.json").read_text(encoding="utf-8"))
    dados["registros"].append(dados["registros"][0])
    p = tmp_path / "estado.json"
    p.write_text(json.dumps(dados), encoding="utf-8")
    with pytest.raises(ArquivoCategoriasInvalido):
        ler_arquivo(p)
