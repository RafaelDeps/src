"""Prompt e JSON Schema da resposta (contracts/classificador.md)."""

from __future__ import annotations

from src_etl.categorias.inferencia.prompt import PROMPT_SISTEMA, montar_prompt, schema_resposta
from src_etl.categorias.models import AREAS_TEMATICAS, GRANDES_AREAS

AMBOS = frozenset({"grande_area", "area_tematica"})

# Texto atual de enriquecer._classificar (deve ser preservado)
SISTEMA_ATUAL = (
    "Você classifica ações acadêmicas de extensão/ensino do IFES. "
    "Escolha SEMPRE dentro das listas fechadas fornecidas; nunca invente "
    "categorias. Se não houver base suficiente, use \"INDEFINIDO\". "
    "Responda APENAS um objeto JSON."
)


def test_schema_com_ambos_os_campos():
    s = schema_resposta(AMBOS)
    assert s["type"] == "object" and s["additionalProperties"] is False
    assert set(s["required"]) == {
        "grande_area", "confianca_grande_area", "area_tematica", "confianca_area_tematica",
    }
    assert s["properties"]["grande_area"]["enum"] == [*GRANDES_AREAS, "INDEFINIDO"]
    assert s["properties"]["area_tematica"]["enum"] == [*AREAS_TEMATICAS, "INDEFINIDO"]
    for c in ("confianca_grande_area", "confianca_area_tematica"):
        assert s["properties"][c] == {"type": "number", "minimum": 0, "maximum": 1}


def test_schema_so_com_campos_pedidos():
    s = schema_resposta(frozenset({"area_tematica"}))
    assert set(s["properties"]) == {"area_tematica", "confianca_area_tematica"}
    assert s["required"] == ["area_tematica", "confianca_area_tematica"]
    s2 = schema_resposta(frozenset({"grande_area"}))
    assert set(s2["properties"]) == {"grande_area", "confianca_grande_area"}


def test_prompt_de_sistema_preserva_texto_atual():
    sistema, _ = montar_prompt("T", "R", AMBOS, 2000)
    assert sistema == SISTEMA_ATUAL == PROMPT_SISTEMA


def test_prompt_de_usuario_traz_titulo_resumo_e_opcoes():
    _, usuario = montar_prompt("Oficina X", "Resumo Y", AMBOS, 2000)
    assert usuario.startswith("Título: Oficina X\n\nResumo: Resumo Y\n\n")
    assert '"grande_area"' in usuario and '"area_tematica"' in usuario
    for opcao in [*GRANDES_AREAS, *AREAS_TEMATICAS, "INDEFINIDO"]:
        assert opcao in usuario


def test_prompt_lista_so_campos_pedidos():
    _, usuario = montar_prompt("T", "R", frozenset({"area_tematica"}), 2000)
    assert '"area_tematica"' in usuario and '"grande_area"' not in usuario
    assert "Linguística, Letras e Artes" not in usuario


def test_resumo_truncado_em_max_chars():
    _, usuario = montar_prompt("T", "x" * 5000, AMBOS, 100)
    assert "x" * 100 in usuario and "x" * 101 not in usuario


def test_resumo_curto_intacto():
    _, usuario = montar_prompt("T", "curto", AMBOS, 2000)
    assert "Resumo: curto\n\n" in usuario
