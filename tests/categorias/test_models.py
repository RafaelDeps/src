"""Schemas pydantic das categorias persistentes (data-model.md)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from src_etl.categorias.models import (
    AREAS_TEMATICAS,
    GRANDES_AREAS,
    ArquivoCategorias,
    InferenciaCampo,
    RegistroCategoria,
    RespostaModelo,
    chave_natural,
)

HASH = "sha256:" + "a" * 64
DATA = datetime(2026, 12, 13, 6, 20, 11, tzinfo=timezone.utc)


def _positivo(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        status="positivo", categoria="Engenharias", motivo=None,
        origem="ci-modelo-aberto", modelo="m@1:x.gguf", data=DATA,
        confianca=0.8, ref_commit=None,
    )
    base.update(kw)
    return base


def _negativo(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        status="negativo", categoria=None, motivo="indefinido",
        origem="modelo-local", modelo="m@1:x.gguf", data=DATA,
        confianca=0.2, ref_commit=None,
    )
    base.update(kw)
    return base


def _historica(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        status="positivo", categoria="Outros", motivo=None,
        origem="histórica", modelo=None, data=DATA,
        confianca=None, ref_commit="6240c302",
    )
    base.update(kw)
    return base


def _registro(acao_id: str = "1", **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        acao_id=acao_id, processo="23158.000001/2020-01", hash_conteudo=HASH,
        grande_area=_positivo(), area_tematica=None,
    )
    base.update(kw)
    return base


def test_opcoes_validas():
    assert len(GRANDES_AREAS) == 9
    assert len(AREAS_TEMATICAS) == 8
    assert "Linguística, Letras e Artes" in GRANDES_AREAS


def test_positivo_e_negativo_validos():
    assert InferenciaCampo(**_positivo()).status == "positivo"
    assert InferenciaCampo(**_negativo()).categoria is None


def test_positivo_exige_categoria_e_sem_motivo():
    with pytest.raises(ValidationError):
        InferenciaCampo(**_positivo(categoria=None))
    with pytest.raises(ValidationError):
        InferenciaCampo(**_positivo(motivo="indefinido"))


def test_negativo_exige_motivo_e_sem_categoria():
    with pytest.raises(ValidationError):
        InferenciaCampo(**_negativo(motivo=None))
    with pytest.raises(ValidationError):
        InferenciaCampo(**_negativo(categoria="Outros"))


def test_historica_valida_e_invariantes():
    inf = InferenciaCampo(**_historica())
    assert inf.confianca is None and inf.modelo is None
    with pytest.raises(ValidationError):
        InferenciaCampo(**_historica(ref_commit=None))
    with pytest.raises(ValidationError):
        InferenciaCampo(**_historica(confianca=0.5))
    with pytest.raises(ValidationError):
        InferenciaCampo(**_historica(modelo="x"))
    with pytest.raises(ValidationError):
        InferenciaCampo(**_negativo(origem="histórica", ref_commit="6240c302", modelo=None, confianca=None))


def test_nao_historica_exige_confianca_e_modelo():
    with pytest.raises(ValidationError):
        InferenciaCampo(**_positivo(confianca=None))
    with pytest.raises(ValidationError):
        InferenciaCampo(**_positivo(modelo=None))


def test_confianca_fora_do_intervalo():
    with pytest.raises(ValidationError):
        InferenciaCampo(**_positivo(confianca=1.5))


def test_categoria_fora_das_opcoes_carrega():
    assert InferenciaCampo(**_positivo(categoria="Astrologia")).categoria == "Astrologia"


def test_data_serializada_em_utc_iso():
    inf = InferenciaCampo(**_positivo())
    assert inf.model_dump(mode="json")["data"] == "2026-12-13T06:20:11Z"
    lida = InferenciaCampo(**{**_positivo(), "data": "2026-12-13T06:20:11Z"})
    assert lida.data == DATA


def test_extra_forbid_rejeita_texto():
    for chave in ("titulo", "resumo", "participantes"):
        with pytest.raises(ValidationError):
            RegistroCategoria(**_registro(**{chave: "x"}))
        with pytest.raises(ValidationError):
            InferenciaCampo(**_positivo(**{chave: "x"}))


def test_registro_ao_menos_um_campo():
    with pytest.raises(ValidationError):
        RegistroCategoria(**_registro(grande_area=None, area_tematica=None))


def test_registro_hash_e_ids():
    with pytest.raises(ValidationError):
        RegistroCategoria(**_registro(hash_conteudo="abc"))
    with pytest.raises(ValidationError):
        RegistroCategoria(**_registro(acao_id=" "))
    with pytest.raises(ValidationError):
        RegistroCategoria(**_registro(processo=""))


def test_arquivo_duplicado_e_versao():
    with pytest.raises(ValidationError):
        ArquivoCategorias(versao_schema=1, registros=[_registro("1"), _registro("1")])
    with pytest.raises(ValidationError):
        ArquivoCategorias(versao_schema=2, registros=[])
    with pytest.raises(ValidationError):
        ArquivoCategorias(versao_schema=1, registros=[], extra=1)


def test_arquivo_ordena_por_chave_natural():
    arq = ArquivoCategorias(
        versao_schema=1,
        registros=[_registro("abc"), _registro("10"), _registro("9")],
    )
    assert [r.acao_id for r in arq.registros] == ["9", "10", "abc"]


def test_chave_natural_numericos_antes():
    assert chave_natural("9") < chave_natural("10") < chave_natural("a")
    assert sorted(["b", "2", "a", "11"], key=chave_natural) == ["2", "11", "a", "b"]


def test_ordem_das_chaves_na_serializacao():
    reg = RegistroCategoria(**_registro())
    assert list(reg.model_dump(mode="json")) == [
        "acao_id", "processo", "hash_conteudo", "grande_area", "area_tematica",
    ]
    assert list(reg.grande_area.model_dump(mode="json")) == [  # type: ignore[union-attr]
        "status", "categoria", "motivo", "origem", "modelo", "data", "confianca", "ref_commit",
    ]


def test_resposta_modelo_valida():
    r = RespostaModelo(
        grande_area="Engenharias", confianca_grande_area=0.9,
        area_tematica="INDEFINIDO", confianca_area_tematica=0.0,
    )
    assert r.grande_area == "Engenharias"
    assert RespostaModelo(grande_area="Outros", confianca_grande_area=0.5).area_tematica is None


def test_resposta_modelo_rejeita_categoria_e_confianca():
    with pytest.raises(ValidationError):
        RespostaModelo(grande_area="Astrologia", confianca_grande_area=0.5)
    with pytest.raises(ValidationError):
        RespostaModelo(area_tematica="Engenharias", confianca_area_tematica=0.5)
    with pytest.raises(ValidationError):
        RespostaModelo(grande_area="Outros", confianca_grande_area=1.2)
    with pytest.raises(ValidationError):
        RespostaModelo(grande_area="Outros", confianca_grande_area=-0.1)
