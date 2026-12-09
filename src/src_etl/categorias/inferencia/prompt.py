"""Prompt e JSON Schema da resposta, iguais para todos os provedores (puro).

Nota (avaliação de 2026-12-09): um guia com as subáreas do CNPq e as linhas temáticas do
FORPROEX no prompt de sistema NÃO melhorou a concordância com as categorias oficiais do SRC
(amostra 46 ações + controle 20) — as categorias marcadas pelos coordenadores não seguem a
tabela do CNPq de forma consistente. Mantém-se o prompt curto; "Outros" continua oferecido,
mas ``transform.resultado_para_campo`` o trata como negativo (5/5 respostas "Outros" erradas).
"""

from __future__ import annotations

from typing import Any

from ..models import CAMPOS, OPCOES

PROMPT_SISTEMA = (
    "Você classifica ações acadêmicas de extensão/ensino do IFES. "
    "Escolha SEMPRE dentro das listas fechadas fornecidas; nunca invente "
    "categorias. Se não houver base suficiente, use \"INDEFINIDO\". "
    "Responda APENAS um objeto JSON."
)


def _campos_ordenados(campos: frozenset[str]) -> list[str]:
    return [c for c in CAMPOS if c in campos]


def schema_resposta(campos: frozenset[str]) -> dict[str, Any]:
    """JSON Schema da resposta, montado só com os campos pedidos."""
    props: dict[str, Any] = {}
    required: list[str] = []
    for c in _campos_ordenados(campos):
        props[c] = {"enum": [*OPCOES[c], "INDEFINIDO"]}
        props[f"confianca_{c}"] = {"type": "number", "minimum": 0, "maximum": 1}
        required += [c, f"confianca_{c}"]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": props,
    }


def montar_prompt(
    titulo: str, resumo: str, campos: frozenset[str], max_chars: int
) -> tuple[str, str]:
    """Devolve ``(prompt de sistema, prompt de usuário)``; o resumo é truncado em ``max_chars``."""
    ordenados = _campos_ordenados(campos)
    alvos = "\n".join(f'- "{c}": UMA de {OPCOES[c]} (ou "INDEFINIDO")' for c in ordenados)
    exemplo = ", ".join(f'"{c}": "...", "confianca_{c}": 0.0' for c in ordenados)
    usuario = (
        f"Título: {titulo}\n\nResumo: {resumo[:max_chars]}\n\n"
        f"Devolva JSON com os campos (e uma confiança 0..1 por campo):\n{alvos}\n"
        f"Formato: {{{exemplo}}} (inclua só os campos pedidos)."
    )
    return PROMPT_SISTEMA, usuario
