"""Provedor atual: API de chat da Mistral (contracts/classificador.md §Provedor atual).

Porta o cliente do antigo ``enriquecer._classificar`` para a interface ``Classificador``,
com classificação de erros para a cadeia: sem chave ou HTTP 401/402/403 => ``ErroAcesso``
(disjuntor abre já); 429, 5xx, timeout e falha de transporte => ``ErroTransitorio`` após
``tenacity`` (4 tentativas, backoff exponencial, ``Retry-After`` respeitado); outros 4xx e
respostas fora do schema => ``ErroResposta`` (erro da ação). A chave nunca é registrada em log.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Optional

import httpx
from pydantic import ValidationError
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from ..models import OPCOES, Campo, Origem, RespostaModelo
from .base import ErroAcesso, ErroResposta, ErroTransitorio
from .prompt import montar_prompt

log = logging.getLogger("src_etl.categorias")

API_URL = "https://api.mistral.ai/v1/chat/completions"
MODELO_PADRAO = "mistral-small-latest"
TIMEOUT_S = 60
TENTATIVAS = 4
ESPERA_MAXIMA_S = 30.0
RETRY_AFTER_MAXIMO_S = 60.0
MAX_CHARS_RESUMO = 2000
_STATUS_ACESSO = frozenset({401, 402, 403})


class _Transitorio(ErroTransitorio):
    """``ErroTransitorio`` com a espera pedida pelo servidor (``Retry-After``), se houver."""

    def __init__(self, mensagem: str, retry_after: Optional[float] = None) -> None:
        super().__init__(mensagem)
        self.retry_after = retry_after


def _retry_after(resp: httpx.Response) -> Optional[float]:
    bruto = resp.headers.get("Retry-After")
    try:
        return min(max(float(bruto), 0.0), RETRY_AFTER_MAXIMO_S) if bruto is not None else None
    except ValueError:  # formato HTTP-date: usa o backoff exponencial
        return None


def _casar(valor: Any, permitidas: list[str]) -> Any:
    """Casa (sem caixa) o valor do modelo com o conjunto fechado; o que não casa segue intacto
    para a validação rejeitar. Tolera o aninhamento ``{"categoria": ...}``."""
    if isinstance(valor, dict):
        valor = valor.get("categoria") or valor.get("valor") or valor.get("nome")
    if isinstance(valor, str):
        v = valor.strip().lower()
        for c in permitidas:
            if c.lower() == v:
                return c
    return valor


class ClassificadorMistral:
    """Provedor ``mistral`` (origem ``provedor-atual``)."""

    nome = "mistral"
    origem: Origem = "provedor-atual"

    def __init__(
        self,
        chave: Optional[str],
        *,
        modelo: str = MODELO_PADRAO,
        max_chars_resumo: int = MAX_CHARS_RESUMO,
        cliente: Optional[httpx.Client] = None,
        dormir: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._chave = chave
        self._modelo = modelo
        self._max_chars = max_chars_resumo
        self._cliente = cliente
        self._cliente_proprio = cliente is None
        self._dormir = dormir
        self._wait_exp = wait_exponential(multiplier=1, max=ESPERA_MAXIMA_S)

    def __repr__(self) -> str:  # nunca expõe a chave
        return f"ClassificadorMistral(modelo={self._modelo!r}, chave={'definida' if self._chave else 'ausente'})"

    # ------------------------------------------------------------------ ciclo de vida

    def iniciar(self) -> None:
        """Sem chave levanta ``ErroAcesso("sem chave")`` (a cadeia abre o disjuntor, sem requisição)."""
        if not self._chave:
            raise ErroAcesso("sem chave")

    def encerrar(self) -> None:
        if self._cliente_proprio and self._cliente is not None:
            self._cliente.close()
            self._cliente = None

    # ------------------------------------------------------------------ classificação

    def classificar(
        self, titulo: str, resumo: str, campos: frozenset[Campo]
    ) -> tuple[RespostaModelo, str]:
        """Classifica uma ação; devolve ``(resposta validada, modelo da resposta ou o pedido)``."""
        self.iniciar()
        sistema, usuario = montar_prompt(titulo, resumo, campos, self._max_chars)
        corpo: dict[str, Any] = {
            "model": self._modelo,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
        }
        kw: dict[str, Any] = {} if self._dormir is None else {"sleep": self._dormir}
        retentar = Retrying(
            stop=stop_after_attempt(TENTATIVAS),
            wait=self._esperar,
            retry=retry_if_exception_type(ErroTransitorio),
            before_sleep=lambda rs: log.warning(
                "Mistral indisponível (tentativa %d/%d): %s", rs.attempt_number, TENTATIVAS, rs.outcome.exception()
            ),
            reraise=True,
            **kw,
        )
        resp = retentar(self._postar, corpo)
        dados = self._extrair(resp)
        return self._validar(dados, campos), self._id_modelo(resp)

    def _esperar(self, estado: RetryCallState) -> float:
        exc = estado.outcome.exception() if estado.outcome else None
        pedida = getattr(exc, "retry_after", None)
        return float(pedida) if pedida is not None else float(self._wait_exp(estado))

    def _http(self) -> httpx.Client:
        if self._cliente is None:
            self._cliente = httpx.Client()
        return self._cliente

    def _postar(self, corpo: dict[str, Any]) -> httpx.Response:
        try:
            resp = self._http().post(
                API_URL, json=corpo, headers={"Authorization": f"Bearer {self._chave}"}, timeout=TIMEOUT_S
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise _Transitorio(f"Mistral sem resposta: {type(exc).__name__}") from exc
        code = resp.status_code
        if code in _STATUS_ACESSO:
            raise ErroAcesso(f"Mistral recusou o acesso (HTTP {code})")
        if code == 429 or code >= 500:
            raise _Transitorio(f"Mistral respondeu HTTP {code}", _retry_after(resp))
        if code >= 400:
            raise ErroResposta(f"Mistral respondeu HTTP {code}")
        return resp

    @staticmethod
    def _extrair(resp: httpx.Response) -> dict[str, Any]:
        try:
            conteudo = resp.json()["choices"][0]["message"]["content"]
            dados = json.loads(conteudo) if isinstance(conteudo, str) else conteudo
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ErroResposta(f"resposta da Mistral ilegível: {str(exc)[:120]}") from exc
        if not isinstance(dados, dict):
            raise ErroResposta(f"esperava objeto JSON, veio {type(dados).__name__}")
        return dados

    def _id_modelo(self, resp: httpx.Response) -> str:
        try:
            m = resp.json().get("model")
        except ValueError:  # pragma: no cover - já lido com sucesso em _extrair
            m = None
        return m if isinstance(m, str) and m else self._modelo

    @staticmethod
    def _validar(dados: dict[str, Any], campos: frozenset[Campo]) -> RespostaModelo:
        normal = dict(dados)
        for c in campos:
            if c in normal:
                normal[c] = _casar(normal[c], [*OPCOES[c], "INDEFINIDO"])
        try:
            resposta = RespostaModelo.model_validate(normal)
        except ValidationError as exc:
            raise ErroResposta(f"resposta fora do schema: {str(exc)[:120]}") from exc
        for c in campos:
            if getattr(resposta, c) is None or getattr(resposta, f"confianca_{c}") is None:
                raise ErroResposta(f"resposta sem o campo pedido {c!r}")
        return resposta
