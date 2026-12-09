"""Transforms puros das categorias persistentes."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src_etl.categorias.extract import ler_acoes, ler_arquivo
from src_etl.categorias.models import ArquivoCategorias, OPCOES
from src_etl.categorias.transform import (
    candidatas,
    construir_relatorio,
    hash_conteudo,
    normaliza,
    reaplicar,
)

from .conftest import FIXTURES


def test_normaliza_colapsa_espacos_e_strip():
    assert normaliza("  a \t b\n\nc  ") == "a b c"


def test_normaliza_nfc():
    decomposto = "Educação"  # c + cedilha, a + til combinantes
    assert normaliza(decomposto) == "Educação"
    assert normaliza(decomposto) == normaliza("Educação")


def test_normaliza_none_vazio():
    assert normaliza(None) == ""
    assert normaliza("") == ""


def test_hash_formato_e_formula():
    h = hash_conteudo("Titulo", "Resumo")
    esperado = hashlib.sha256("Titulo\nResumo".encode("utf-8")).hexdigest()
    assert h == f"sha256:{esperado}"


def test_hash_deterministico_e_insensivel_a_espacos():
    assert hash_conteudo("A  b", "c\n d") == hash_conteudo(" A b ", "c d")


def test_hash_none_igual_vazio():
    assert hash_conteudo(None, None) == hash_conteudo("", "")


def test_hash_muda_se_resumo_muda():
    assert hash_conteudo("t", "r1") != hash_conteudo("t", "r2")


# ---------------------------------------------------------------- reaplicar (T025)


@pytest.fixture
def acoes(acoes_dir: Path):
    return ler_acoes(acoes_dir)


@pytest.fixture
def estado() -> ArquivoCategorias:
    return ler_arquivo(FIXTURES / "estado.json")


def test_reaplicar_positivo_valido_identico_ao_persistido(acoes, estado):
    res = reaplicar(acoes, estado, OPCOES)
    reg = next(r for r in estado.registros if r.acao_id == "1006")
    c = res.por_acao["1006"]
    assert c.inferidas == {
        "grande_area": reg.grande_area.categoria,
        "area_tematica": reg.area_tematica.categoria,
    }
    for campo in ("grande_area", "area_tematica"):
        inf = getattr(reg, campo)
        assert c.inferencia[campo] == {
            "origem": inf.origem, "modelo": inf.modelo,
            "data": inf.data.strftime("%Y-%m-%dT%H:%M:%SZ"), "confianca": inf.confianca,
        }
    assert "1006" not in res.hash_divergente
    assert res.reaplicadas["grande_area"] >= 1 and res.reaplicadas["area_tematica"] >= 1


def test_reaplicar_src_prevalece(acoes, estado):
    res = reaplicar(acoes, estado, OPCOES)
    assert "1001" in res.obsoletos_src
    assert "grande_area" not in res.por_acao.get("1001", _vazio()).inferidas


def test_reaplicar_processo_divergente_nao_aplica(acoes, estado):
    res = reaplicar(acoes, estado, OPCOES)
    assert res.processo_divergente == ["1002"]
    assert "1002" not in res.por_acao or not res.por_acao["1002"].inferidas
    assert "1002" not in res.hash_divergente


def test_reaplicar_hash_divergente_aplica_sem_alterar_registro(acoes, estado):
    antes = estado.model_dump_json()
    res = reaplicar(acoes, estado, OPCOES)
    assert res.hash_divergente == ["1003"]
    assert res.por_acao["1003"].inferidas == {"grande_area": "Ciências da Saúde"}
    assert estado.model_dump_json() == antes  # puro: não altera o registro


def test_reaplicar_categoria_fora_das_opcoes(acoes, estado):
    res = reaplicar(acoes, estado, OPCOES)
    assert res.categoria_invalida == [
        {"acao_id": "1001", "campo": "area_tematica", "categoria": "Astrologia aplicada"}
    ]
    assert "area_tematica" not in res.por_acao.get("1001", _vazio()).inferidas


def test_reaplicar_negativo_nao_aplica(acoes, estado):
    res = reaplicar(acoes, estado, OPCOES)
    assert "area_tematica" not in res.por_acao["1003"].inferidas
    assert "area_tematica" not in res.por_acao["1003"].inferencia


def test_reaplicar_orfao_mantido_e_listado(acoes, estado):
    res = reaplicar(acoes, estado, OPCOES)
    assert res.orfaos == ["9999"]
    assert "9999" not in res.por_acao
    assert any(r.acao_id == "9999" for r in estado.registros)


def test_reaplicar_sem_arquivo_nada_a_aplicar(acoes):
    res = reaplicar(acoes, ArquivoCategorias(versao_schema=1, registros=[]), OPCOES)
    assert not any(c.inferidas for c in res.por_acao.values())
    assert res.orfaos == [] and res.hash_divergente == []


def _vazio():
    from src_etl.categorias.transform import CamposAcao

    return CamposAcao()


# --------------------------------------------------------------- candidatas (T027)


def test_candidatas_por_campo(acoes, estado):
    res = candidatas(acoes, estado)
    por_id = {c.acao_id: c.campos for c in res.candidatas}
    # 1004: SRC vazio, sem registro, com texto -> ambos os campos
    assert por_id["1004"] == frozenset({"grande_area", "area_tematica"})
    # 1001: AT vazio mas registro (positivo inválido) existe -> não é candidata
    assert "1001" not in por_id
    # 1002: processo divergente -> fora
    assert "1002" not in por_id
    # 1003 e 1006: ambos os campos registrados (positivo/negativo)
    assert "1003" not in por_id and "1006" not in por_id
    # 1007: SRC preenchido nos dois campos
    assert "1007" not in por_id
    assert res.por_campo == {"grande_area": 1, "area_tematica": 1}


def test_candidatas_sem_texto_contadas_e_nao_candidatas(acoes, estado):
    res = candidatas(acoes, estado)
    assert res.sem_texto == 1  # 1005
    assert "1005" not in {c.acao_id for c in res.candidatas}


def test_candidatas_negativo_registrado_nao_e_candidato(acoes, estado):
    # 1003 tem área temática negativa: não deve ser reenviada
    res = candidatas(acoes, estado)
    assert "1003" not in {c.acao_id for c in res.candidatas}


def test_candidatas_campo_ausente_no_registro_e_candidato(acoes, estado):
    # 1006 sem registro de área temática -> candidata só desse campo
    for r in estado.registros:
        if r.acao_id == "1006":
            r.area_tematica = None
    res = candidatas(acoes, estado)
    por_id = {c.acao_id: c.campos for c in res.candidatas}
    assert por_id["1006"] == frozenset({"area_tematica"})


def test_candidatas_so_titulo_ou_so_resumo_basta(acoes, estado):
    novas = [a.model_copy(update={"resumo": ""}) if a.acao_id == "1004" else a for a in acoes]
    assert "1004" in {c.acao_id for c in candidatas(novas, estado).candidatas}


def test_candidatas_com_fixture_sem_candidatas(estado):
    acoes = ler_acoes(FIXTURES / "acoes_sem_candidatas")
    res = candidatas(acoes, estado)
    assert res.candidatas == []
    assert res.por_campo == {"grande_area": 0, "area_tematica": 0}


# --------------------------------------------------------- construir_relatorio (T029)


def test_construir_relatorio_contagens(acoes, estado, agora: datetime):
    res = reaplicar(acoes, estado, OPCOES)
    cands = candidatas(acoes, estado)
    rel = construir_relatorio(acoes, res, cands, quando=agora, fonte="estado/x.json")
    assert rel.quando == agora and rel.fonte == "estado/x.json"
    assert rel.total_acoes == len(acoes)
    assert rel.reaplicadas == {"grande_area": 2, "area_tematica": 1}  # 1003+1006 / 1006
    assert rel.obsoletos_src == ["1001"]
    assert rel.processo_divergente == ["1002"]
    assert rel.hash_divergente == ["1003"]
    assert rel.categoria_invalida == [
        {"acao_id": "1001", "campo": "area_tematica", "categoria": "Astrologia aplicada"}
    ]
    assert rel.orfaos == ["9999"]
    assert rel.candidatas == 1 and rel.sem_texto == 1
    # sem categoria: SRC vazio e nada aplicado
    assert set(rel.sem_categoria) == {"grande_area", "area_tematica"}


def test_construir_relatorio_sem_categoria(acoes, estado, agora: datetime):
    res = reaplicar(acoes, estado, OPCOES)
    rel = construir_relatorio(acoes, res, None, quando=agora, fonte="f")
    # GA: SRC vazio em 1002,1003,1004,1005,1006; aplicado em 1003 e 1006 -> 3 sem
    assert rel.sem_categoria["grande_area"] == 3
    # AT: SRC vazio em 1001..1006; aplicado só em 1006 -> 5 sem
    assert rel.sem_categoria["area_tematica"] == 5
    assert rel.candidatas == 0


def test_construir_relatorio_serializa_json(acoes, estado):
    res = reaplicar(acoes, estado, OPCOES)
    rel = construir_relatorio(
        acoes, res, None, quando=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc), fonte="f"
    )
    assert '"quando":"2026-01-02T03:04:05Z"' in rel.model_dump_json()


# ------------------------------------------------------------------ inferência (US2)

import logging  # noqa: E402

from src_etl.categorias.models import InferenciaCampo, RegistroCategoria, RespostaModelo  # noqa: E402
from src_etl.categorias.transform import resultado_para_campo, upsert  # noqa: E402

AGORA = datetime(2026, 12, 13, 6, 20, 11, tzinfo=timezone.utc)
MODELO = "Qwen/Qwen3-4B-GGUF@bc640142:Qwen3-4B-Q4_K_M.gguf"
H1 = "sha256:" + "1" * 64
H2 = "sha256:" + "2" * 64


def _resp(ga: str = "Engenharias", cga: float = 0.9, at: str = "Educação", cat: float = 0.8) -> RespostaModelo:
    return RespostaModelo(grande_area=ga, confianca_grande_area=cga, area_tematica=at, confianca_area_tematica=cat)


def _rc(resp: RespostaModelo, campo: str, min_conf: float = 0.6) -> InferenciaCampo:
    return resultado_para_campo(resp, campo, min_conf, "ci-modelo-aberto", MODELO, AGORA)


def test_categoria_valida_com_confianca_suficiente_vira_positivo():
    inf = _rc(_resp(), "grande_area")
    assert (inf.status, inf.categoria, inf.motivo) == ("positivo", "Engenharias", None)
    assert (inf.origem, inf.modelo, inf.confianca, inf.data) == ("ci-modelo-aberto", MODELO, 0.9, AGORA)
    assert inf.ref_commit is None
    assert _rc(_resp(), "area_tematica").categoria == "Educação"


def test_confianca_igual_ao_limiar_e_positivo():
    assert _rc(_resp(cga=0.6), "grande_area", 0.6).status == "positivo"


def test_indefinido_vira_negativo_indefinido():
    inf = _rc(_resp(ga="INDEFINIDO", cga=0.99), "grande_area")
    assert (inf.status, inf.categoria, inf.motivo) == ("negativo", None, "indefinido")
    assert inf.confianca == 0.99 and inf.modelo == MODELO


def test_confianca_baixa_vira_negativo_confianca_baixa():
    inf = _rc(_resp(at="Cultura", cat=0.59), "area_tematica", 0.6)
    assert (inf.status, inf.categoria, inf.motivo) == ("negativo", None, "confianca_baixa")


def test_outros_em_grande_area_vira_negativo_indefinido():
    inf = _rc(_resp(ga="Outros", cga=0.99), "grande_area")
    assert (inf.status, inf.categoria, inf.motivo) == ("negativo", None, "indefinido")


def test_indefinido_tem_precedencia_sobre_confianca_baixa():
    assert _rc(_resp(ga="INDEFINIDO", cga=0.1), "grande_area").motivo == "indefinido"


def test_campo_nao_pedido_na_resposta_levanta():
    parcial = RespostaModelo(area_tematica="Cultura", confianca_area_tematica=0.9)
    with pytest.raises(ValueError):
        _rc(parcial, "grande_area")


def _reg(**campos: InferenciaCampo | None) -> RegistroCategoria:
    return RegistroCategoria(
        acao_id="1001", processo="P1", hash_conteudo=H1,
        grande_area=campos.get("grande_area"), area_tematica=campos.get("area_tematica"),
    )


def test_upsert_cria_registro():
    inf = _rc(_resp(), "grande_area")
    r = upsert(None, "grande_area", inf, H1, acao_id="1001", processo="P1")
    assert r.alterado and not r.hash_divergente
    assert (r.registro.acao_id, r.registro.processo, r.registro.hash_conteudo) == ("1001", "P1", H1)
    assert r.registro.grande_area == inf and r.registro.area_tematica is None


def test_upsert_acrescenta_campo_e_substitui_hash_do_registro(caplog: pytest.LogCaptureFixture):
    ga = _rc(_resp(), "grande_area")
    reg = _reg(grande_area=ga)
    at = _rc(_resp(), "area_tematica")
    with caplog.at_level(logging.WARNING, logger="src_etl.categorias"):
        r = upsert(reg, "area_tematica", at, H2)
    assert r.alterado and r.hash_divergente
    assert r.registro.hash_conteudo == H2
    assert r.registro.grande_area == ga and r.registro.area_tematica == at
    assert "1001" in caplog.text and H1 in caplog.text  # divergência logada com o hash antigo
    assert reg.hash_conteudo == H1  # entrada não mutada


def test_upsert_resultado_negativo_tambem_grava_e_atualiza_hash():
    neg = _rc(_resp(ga="INDEFINIDO"), "grande_area")
    r = upsert(_reg(area_tematica=_rc(_resp(), "area_tematica")), "grande_area", neg, H2)
    assert r.registro.grande_area == neg and r.registro.hash_conteudo == H2


def test_upsert_erro_mantem_tudo():
    reg = _reg(grande_area=_rc(_resp(), "grande_area"))
    r = upsert(reg, "area_tematica", None, H2)
    assert not r.alterado and not r.hash_divergente
    assert r.registro == reg and r.registro.hash_conteudo == H1
    assert upsert(None, "grande_area", None, H2, acao_id="1", processo="P").registro is None


def test_upsert_so_escreve_quando_muda():
    inf = _rc(_resp(), "grande_area")
    reg = _reg(grande_area=inf)
    r = upsert(reg, "grande_area", inf, H1)
    assert not r.alterado and not r.hash_divergente and r.registro == reg


def test_upsert_substitui_campo_existente_com_novo_resultado():
    antigo = _rc(_resp(ga="Outros", cga=0.7), "grande_area")
    novo = _rc(_resp(ga="Engenharias"), "grande_area")
    r = upsert(_reg(grande_area=antigo), "grande_area", novo, H1)
    assert r.alterado and r.registro.grande_area == novo


# ------------------------------------------- candidatas: reinferir/campos/forcar (US4, T101)


def test_reinferir_sem_forcar_nao_torna_registrado_candidato(acoes, estado):
    res = candidatas(acoes, estado, reinferir=["1003"])
    assert res.candidatas == []  # 1003 tem os dois campos registrados: nada a substituir


def test_reinferir_com_forcar_inclui_campos_registrados_so_das_acoes_listadas(acoes, estado):
    res = candidatas(acoes, estado, reinferir=["1003", "1006"], forcar=True)
    por_id = {c.acao_id: c.campos for c in res.candidatas}
    assert por_id == {
        "1003": frozenset({"grande_area", "area_tematica"}),
        "1006": frozenset({"grande_area", "area_tematica"}),
    }  # 1004 (candidata comum) fica de fora: só as listadas
    assert res.por_campo == {"grande_area": 2, "area_tematica": 2}


def test_reinferir_campo_restringe(acoes, estado):
    res = candidatas(acoes, estado, reinferir=["1003"], campos=["grande_area"], forcar=True)
    assert [(c.acao_id, c.campos) for c in res.candidatas] == [("1003", frozenset({"grande_area"}))]


def test_reinferir_respeita_src_preenchido_e_processo_divergente(acoes, estado):
    res = candidatas(acoes, estado, reinferir=["1007", "1002"], forcar=True)
    assert res.candidatas == []  # 1007: SRC nos dois campos; 1002: processo divergente


def test_reinferir_acao_sem_registro_e_candidata_mesmo_sem_forcar(acoes, estado):
    res = candidatas(acoes, estado, reinferir=["1004"])
    assert [c.acao_id for c in res.candidatas] == ["1004"]


def test_forcar_sem_reinferir_nao_muda_as_candidatas_comuns(acoes, estado):
    assert candidatas(acoes, estado, forcar=True) == candidatas(acoes, estado)
