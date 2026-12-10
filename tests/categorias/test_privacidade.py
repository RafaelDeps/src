"""Privacidade do arquivo de categorias (FR-006, SC-007): ``pipeline.validar`` e ``auditar_pii``."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src_etl.categorias import load, pipeline
from src_etl.categorias.models import ArquivoCategorias, ArquivoCategoriasInvalido, RegistroCategoria

from .conftest import FIXTURES

CHAVES_REGISTRO = {"acao_id", "processo", "hash_conteudo", "grande_area", "area_tematica"}
HASH_11_DIGITOS = "sha256:" + "12345678901" + "a" * 53  # 11 dígitos seguidos dentro do hex


def _dados() -> dict:
    return json.loads((FIXTURES / "estado.json").read_text("utf-8"))


def _gravar(tmp_path: Path, dados: dict, nome: str = "c.json") -> Path:
    destino = tmp_path / nome
    destino.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destino


def test_validar_aprova_o_estado_de_fixture():
    arq = pipeline.validar(FIXTURES / "estado.json")
    assert isinstance(arq, ArquivoCategorias) and len(arq.registros) >= 1


def test_chaves_do_registro_sao_exatamente_as_permitidas():
    assert set(RegistroCategoria.model_fields) == CHAVES_REGISTRO
    for r in _dados()["registros"]:
        assert set(r) == CHAVES_REGISTRO


@pytest.mark.parametrize("chave,valor", [
    ("titulo", "Um título"), ("resumo", "Um resumo"), ("participantes", ["Fulano"]),
    ("cpf", "x"), ("email", "x"),
])
def test_validar_rejeita_chave_extra_no_registro(tmp_path: Path, chave: str, valor: object):
    dados = _dados()
    dados["registros"][0][chave] = valor
    with pytest.raises(ArquivoCategoriasInvalido):
        pipeline.validar(_gravar(tmp_path, dados))


def test_validar_rejeita_chave_extra_no_campo(tmp_path: Path):
    dados = _dados()
    campo = next(r[c] for r in dados["registros"] for c in ("grande_area", "area_tematica") if r[c])
    campo["titulo"] = "x"
    with pytest.raises(ArquivoCategoriasInvalido):
        pipeline.validar(_gravar(tmp_path, dados))


def test_validar_rejeita_acao_id_duplicado(tmp_path: Path):
    dados = _dados()
    dados["registros"].append(copy.deepcopy(dados["registros"][0]))
    with pytest.raises(ArquivoCategoriasInvalido, match="duplicado"):
        pipeline.validar(_gravar(tmp_path, dados))


def test_validar_rejeita_ordenacao_quebrada(tmp_path: Path):
    dados = _dados()
    dados["registros"].reverse()
    with pytest.raises(ArquivoCategoriasInvalido, match="ordena"):
        pipeline.validar(_gravar(tmp_path, dados))


def test_validar_rejeita_json_invalido_e_versao_errada(tmp_path: Path):
    ruim = tmp_path / "ruim.json"
    ruim.write_text("{quebrado", encoding="utf-8")
    with pytest.raises(ArquivoCategoriasInvalido):
        pipeline.validar(ruim)
    dados = _dados()
    dados["versao_schema"] = 2
    with pytest.raises(ArquivoCategoriasInvalido):
        pipeline.validar(_gravar(tmp_path, dados))


def test_validar_arquivo_ausente_avisa_e_aprova(tmp_path: Path):
    arq = pipeline.validar(tmp_path / "nao-existe.json")
    assert arq.registros == []


@pytest.mark.parametrize("pii", ["123.456.789-09", "12345678909", "fulano@exemplo.com"])
def test_validar_aciona_auditar_pii_em_campo_permitido(tmp_path: Path, pii: str):
    dados = _dados()
    campo = next(r[c] for r in dados["registros"] for c in ("grande_area", "area_tematica")
                 if r[c] and r[c]["modelo"])
    campo["modelo"] = f"modelo-{pii}"  # `modelo` é string livre no schema
    with pytest.raises(ArquivoCategoriasInvalido, match="PII"):
        pipeline.validar(_gravar(tmp_path, dados))


def test_hash_com_11_digitos_nao_dispara_falso_positivo(tmp_path: Path):
    dados = _dados()
    dados["registros"][0]["hash_conteudo"] = HASH_11_DIGITOS
    arq = pipeline.validar(_gravar(tmp_path, dados))  # não levanta
    assert arq.registros[0].hash_conteudo == HASH_11_DIGITOS


def test_hash_fora_do_formato_estrito_e_rejeitado(tmp_path: Path):
    for ruim in ("sha256:" + "A" * 64, "sha256:" + "1" * 63, "md5:" + "1" * 64, "12345678901"):
        dados = _dados()
        dados["registros"][0]["hash_conteudo"] = ruim
        with pytest.raises(ArquivoCategoriasInvalido):
            pipeline.validar(_gravar(tmp_path, dados))


def test_cpf_em_outro_campo_dispara_mesmo_com_hash_valido(tmp_path: Path):
    dados = _dados()
    dados["registros"][0]["hash_conteudo"] = HASH_11_DIGITOS
    dados["registros"][0]["processo"] = "12345678909"
    with pytest.raises(ArquivoCategoriasInvalido, match="PII"):
        pipeline.validar(_gravar(tmp_path, dados))


def test_validar_nao_altera_o_arquivo(tmp_path: Path):
    p = _gravar(tmp_path, _dados())
    antes = p.read_bytes()
    pipeline.validar(p)
    assert p.read_bytes() == antes


def test_serializacao_do_pipeline_passa_na_validacao(tmp_path: Path):
    arq = pipeline.validar(FIXTURES / "estado.json")
    destino = tmp_path / "s.json"
    load.gravar_arquivo(destino, arq)
    pipeline.validar(destino)


def test_cpf_em_ref_commit_dispara(tmp_path: Path):
    dados = _dados()
    campo = next(r[c] for r in dados["registros"] for c in ("grande_area", "area_tematica") if r[c])
    campo["ref_commit"] = "12345678909"  # casa com o formato de ref_commit, mas não é excluído
    with pytest.raises(ArquivoCategoriasInvalido, match="PII"):
        pipeline.validar(_gravar(tmp_path, dados))
