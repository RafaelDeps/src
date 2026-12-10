"""Interface dos classificadores e erros da cadeia (contracts/classificador.md)."""

from __future__ import annotations

from typing import Protocol

from ..models import Campo, Origem, RespostaModelo


class ErroAcesso(Exception):
    """Sem chave ou HTTP 401/402/403: o disjuntor abre já e o provedor não volta na execução."""


class ErroTransitorio(Exception):
    """HTTP 429/5xx, timeout ou erro de transporte: repetido e, esgotado, abre o disjuntor."""


class ErroResposta(Exception):
    """Resposta inválida (JSON ruim, fora do schema, outro 4xx): erro **da ação**, sem fallback."""


class ErroIndisponivel(Exception):
    """Provedor local sem binário/pesos, ``/health`` que não sobe ou processo morto."""


class Classificador(Protocol):
    """Provedor de inferência de categorias."""

    nome: str
    origem: Origem

    def iniciar(self) -> None:
        """Prepara o provedor (pode levantar :class:`ErroIndisponivel`)."""

    def classificar(
        self, titulo: str, resumo: str, campos: frozenset[Campo]
    ) -> tuple[RespostaModelo, str]:
        """Devolve ``(resposta validada, identificador exato do modelo)``."""

    def encerrar(self) -> None:
        """Libera recursos (idempotente)."""
