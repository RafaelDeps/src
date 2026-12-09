"""Cadeia de classificadores com disjuntor e inicialização preguiçosa (contracts/classificador.md).

Modo ``ci``: ``[llamacpp]`` e nunca a Mistral, mesmo com chave no ambiente (FR-007).
Modo ``local``: ``[mistral, llamacpp]``. Erro de acesso ou transitório esgotado abre o disjuntor
do provedor e a **mesma** ação segue ao próximo; o ``llamacpp`` só é iniciado se a cadeia chegar a ele.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional, Sequence

from ..models import Campo, Origem, RespostaModelo
from .base import Classificador, ErroAcesso, ErroIndisponivel, ErroResposta, ErroTransitorio

log = logging.getLogger("src_etl.categorias")

EstadoProvedor = Literal["ok", "disjuntor_aberto", "indisponivel"]


class CadeiaEsgotada(Exception):
    """Nenhum provedor utilizável restou; as candidatas restantes ficam "não tentadas"."""


class LimiteAtingido(Exception):
    """``--limite`` de ações tentadas ou ``--orcamento-segundos`` esgotado: não inicia novas ações."""


@dataclass(frozen=True)
class ResultadoCadeia:
    resposta: RespostaModelo
    modelo: str
    origem: Origem
    provedor: str


@dataclass
class _Slot:
    classificador: Classificador
    estado: EstadoProvedor = "ok"
    motivo: str = ""
    iniciado: bool = False


@dataclass
class Cadeia:
    """Itera os provedores em ordem; erro de acesso/transitório/indisponível tira o provedor da execução."""

    classificadores: Sequence[Classificador]
    tentadas: int = 0
    validas: int = 0
    erros: int = 0
    limite: Optional[int] = None                 # máximo de ações tentadas (FR-014)
    orcamento_segundos: Optional[float] = None   # tempo máximo desde a criação da cadeia
    relogio: Callable[[], float] = time.monotonic
    parada: Optional[str] = None                 # "limite" | "orcamento" quando a cadeia parou por isso
    _slots: list[_Slot] = field(init=False, default_factory=list)
    _inicio: float = field(init=False, default=0.0)

    def __post_init__(self) -> None:
        self._slots = [_Slot(c) for c in self.classificadores]
        self._inicio = self.relogio()

    def _verificar_limites(self) -> None:
        """Antes de iniciar uma ação: levanta :class:`LimiteAtingido` e encerra os provedores."""
        if self.limite is not None and self.tentadas >= self.limite:
            self.parada = "limite"
        elif self.orcamento_segundos is not None and self.relogio() - self._inicio >= self.orcamento_segundos:
            self.parada = "orcamento"
        else:
            return
        self.encerrar()
        raise LimiteAtingido(
            f"limite de {self.limite} ação(ões) tentada(s) atingido" if self.parada == "limite"
            else f"orçamento de {self.orcamento_segundos}s esgotado"
        )

    @property
    def provedores(self) -> list[Classificador]:
        return [s.classificador for s in self._slots]

    @property
    def esgotada(self) -> bool:
        return all(s.estado != "ok" for s in self._slots)

    def estados(self) -> list[dict[str, Any]]:
        """Estado de cada provedor para o relatório (FR-016)."""
        return [
            {"nome": s.classificador.nome, "estado": s.estado, "motivo": s.motivo or None}
            for s in self._slots
        ]

    def _abrir(self, slot: _Slot, estado: EstadoProvedor, exc: Exception) -> None:
        slot.estado, slot.motivo = estado, str(exc)
        log.warning("provedor %s fora da cadeia (%s): %s", slot.classificador.nome, estado, exc)

    def classificar(self, titulo: str, resumo: str, campos: frozenset[Campo]) -> ResultadoCadeia:
        """Classifica uma ação no primeiro provedor utilizável.

        ``ErroResposta`` é erro **da ação** (propaga, sem fallback, provedor mantido);
        ``CadeiaEsgotada`` quando nenhum provedor restou; ``LimiteAtingido`` ao esgotar
        ``limite``/``orcamento_segundos`` (nenhum provedor é acionado nessa ação).
        """
        self._verificar_limites()
        contou = False
        for slot in self._slots:
            if slot.estado != "ok":
                continue
            c = slot.classificador
            if not slot.iniciado:
                try:
                    c.iniciar()
                except (ErroIndisponivel, ErroAcesso) as exc:
                    self._abrir(slot, "indisponivel" if isinstance(exc, ErroIndisponivel) else "disjuntor_aberto", exc)
                    continue
                slot.iniciado = True
            if not contou:
                self.tentadas += 1
                contou = True
            try:
                resposta, modelo = c.classificar(titulo, resumo, campos)
            except ErroResposta:
                self.erros += 1
                raise
            except ErroIndisponivel as exc:
                self._abrir(slot, "indisponivel", exc)
                continue
            except (ErroAcesso, ErroTransitorio) as exc:
                self._abrir(slot, "disjuntor_aberto", exc)
                continue
            self.validas += 1
            return ResultadoCadeia(resposta, modelo, c.origem, c.nome)
        raise CadeiaEsgotada("nenhum provedor de inferência disponível")

    def encerrar(self) -> None:
        """Encerra os provedores iniciados; falha de um não impede os demais."""
        for slot in self._slots:
            if slot.iniciado:
                slot.iniciado = False
                try:
                    slot.classificador.encerrar()
                except Exception:  # noqa: BLE001 - encerramento nunca derruba a execução
                    log.warning("falha ao encerrar %s", slot.classificador.nome, exc_info=True)


def montar_cadeia(
    modo: str, *, llamacpp: Classificador, mistral: Optional[Classificador] = None
) -> Cadeia:
    """Cadeia do ``modo``: ``ci`` = ``[llamacpp]`` (nunca Mistral); ``local`` = ``[mistral, llamacpp]``."""
    if modo == "ci":
        return Cadeia([llamacpp])
    if modo == "local":
        if mistral is None:
            raise ValueError("o modo local exige o provedor mistral")
        return Cadeia([mistral, llamacpp])
    raise ValueError(f"modo inválido: {modo!r}")
