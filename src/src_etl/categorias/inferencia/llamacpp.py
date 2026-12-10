"""Classificador local: ``llama-server`` (llama.cpp) gerenciado como subprocesso.

Ciclo de vida: :meth:`iniciar` (preguiçoso) garante modelo e runtime no cache, sobe o
servidor em ``127.0.0.1:<porta livre>`` e espera ``GET /health`` = 200; :meth:`classificar`
faz ``POST /v1/chat/completions`` com a saída restringida pelo JSON Schema;
:meth:`encerrar` faz ``terminate`` e, passados 10 s, ``kill``.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
from typing import Any, Callable, Optional

import httpx
from pydantic import ValidationError

from ..models import Campo, ManifestoModelo, Origem, RespostaModelo
from . import modelo as _modelo
from .base import ErroIndisponivel, ErroResposta, ErroTransitorio
from .prompt import montar_prompt, schema_resposta

log = logging.getLogger("src_etl.categorias")

TENTATIVAS_REQUISICAO = 2
INTERVALO_HEALTH_S = 0.5
ESPERA_ENCERRAR_S = 10


def _porta_livre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _repassar_log(proc: Any) -> None:
    """Envia a saída do servidor ao log em nível DEBUG (evita o pipe encher e travar)."""
    try:
        for linha in proc.stdout:
            log.debug("llama-server: %s", linha.rstrip())
    except (ValueError, OSError):  # pragma: no cover - pipe fechado no encerramento
        pass


class ClassificadorLlamaCpp:
    """Provedor ``llamacpp`` (origem ``ci-modelo-aberto`` ou ``modelo-local``)."""

    nome = "llamacpp"

    def __init__(
        self,
        manifesto: ManifestoModelo,
        *,
        origem: Origem = "ci-modelo-aberto",
        baixar: bool = True,
        cliente: Optional[httpx.Client] = None,
        popen: Callable[..., Any] = subprocess.Popen,
        porta_livre: Callable[[], int] = _porta_livre,
        garantir: Callable[..., _modelo.Caminhos] = _modelo.garantir,
        dormir: Callable[[float], None] = time.sleep,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self.origem: Origem = origem
        self._manifesto = manifesto
        self._baixar = baixar
        self._cliente = cliente
        self._cliente_proprio = cliente is None
        self._popen = popen
        self._porta_livre = porta_livre
        self._garantir = garantir
        self._dormir = dormir
        self._relogio = relogio
        self._proc: Any = None
        self._base: str = ""

    # ------------------------------------------------------------------ ciclo de vida

    def _http(self) -> httpx.Client:
        if self._cliente is None:
            self._cliente = httpx.Client()
        return self._cliente

    def iniciar(self) -> None:
        """Garante modelo/runtime, sobe o servidor e espera ``/health``; falha => ``ErroIndisponivel``."""
        if self._proc is not None:
            return
        p = self._manifesto.parametros
        caminhos = self._garantir(self._manifesto, baixar=self._baixar)
        porta = self._porta_livre()
        self._base = f"http://127.0.0.1:{porta}"
        args = [
            str(caminhos.servidor), "-m", str(caminhos.gguf), "--host", "127.0.0.1", "--port", str(porta),
            "-c", str(p.ctx), "-t", str(p.threads or os.cpu_count() or 1), "-np", "1",
            "--jinja", "--reasoning-budget", "0", "--no-webui",
        ]
        env = dict(os.environ)
        antigo = env.get("LD_LIBRARY_PATH")
        env["LD_LIBRARY_PATH"] = str(caminhos.runtime_dir) + (f":{antigo}" if antigo else "")
        log.info("iniciando llama-server na porta %d", porta)
        try:
            self._proc = self._popen(
                args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
        except OSError as exc:
            raise ErroIndisponivel(f"não foi possível executar o llama-server: {exc}") from exc
        if getattr(self._proc, "stdout", None) is not None:
            threading.Thread(target=_repassar_log, args=(self._proc,), daemon=True).start()
        try:
            self._esperar_health(p.timeout_carga_s)
        except BaseException:
            self.encerrar()
            raise

    def _esperar_health(self, timeout_s: float) -> None:
        inicio = self._relogio()
        while True:
            codigo = self._proc.poll()
            if codigo is not None:
                raise ErroIndisponivel(f"llama-server encerrou (código {codigo}) durante a carga")
            try:
                if self._http().get(f"{self._base}/health", timeout=5).status_code == 200:
                    log.info("llama-server pronto")
                    return
            except httpx.TransportError:
                pass
            if self._relogio() - inicio >= timeout_s:
                raise ErroIndisponivel(f"/health não chegou a 200 em {timeout_s:g} s")
            self._dormir(INTERVALO_HEALTH_S)

    def encerrar(self) -> None:
        """``terminate``, espera 10 s e ``kill``; idempotente e seguro sem ``iniciar``."""
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=ESPERA_ENCERRAR_S)
            except subprocess.TimeoutExpired:
                log.warning("llama-server não encerrou em %d s; kill", ESPERA_ENCERRAR_S)
                proc.kill()
                proc.wait()
        if self._cliente_proprio and self._cliente is not None:
            self._cliente.close()
            self._cliente = None

    # ------------------------------------------------------------------ classificação

    def classificar(
        self, titulo: str, resumo: str, campos: frozenset[Campo]
    ) -> tuple[RespostaModelo, str]:
        """Classifica uma ação; devolve ``(resposta validada, id do modelo no manifesto)``."""
        p = self._manifesto.parametros
        sistema, usuario = montar_prompt(titulo, resumo, campos, p.max_chars_resumo)
        corpo: dict[str, Any] = {
            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
            "temperature": p.temperatura,
            "seed": p.seed,
            "max_tokens": p.max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "categorias", "schema": schema_resposta(campos)},
            },
            "chat_template_kwargs": {"enable_thinking": False},
        }
        resp = self._postar(corpo, p.timeout_requisicao_s)
        return self._validar(resp, campos), self._manifesto.modelo.id_registro

    def _postar(self, corpo: dict[str, Any], timeout_s: float) -> httpx.Response:
        if self._proc is None:
            raise ErroIndisponivel("llama-server não foi iniciado")
        ultimo: Optional[Exception] = None
        for tentativa in range(1, TENTATIVAS_REQUISICAO + 1):
            try:
                resp = self._http().post(f"{self._base}/v1/chat/completions", json=corpo, timeout=timeout_s)
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                ultimo = exc
                log.warning("llama-server sem resposta (tentativa %d/%d): %s", tentativa, TENTATIVAS_REQUISICAO, exc)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                raise ErroTransitorio(f"llama-server respondeu HTTP {resp.status_code}")
            if resp.status_code >= 400:
                raise ErroResposta(f"llama-server respondeu HTTP {resp.status_code}")
            return resp
        raise ErroTransitorio(f"llama-server não respondeu em {TENTATIVAS_REQUISICAO} tentativas: {ultimo}")

    @staticmethod
    def _validar(resp: httpx.Response, campos: frozenset[Campo]) -> RespostaModelo:
        try:
            conteudo = resp.json()["choices"][0]["message"]["content"]
            dados = json.loads(conteudo) if isinstance(conteudo, str) else conteudo
            if not isinstance(dados, dict):
                raise TypeError(f"esperava objeto JSON, veio {type(dados).__name__}")
            resposta = RespostaModelo.model_validate(dados)
        except (ValueError, KeyError, IndexError, TypeError, ValidationError) as exc:
            raise ErroResposta(f"resposta fora do schema: {str(exc)[:120]}") from exc
        for c in campos:
            if getattr(resposta, c) is None or getattr(resposta, f"confianca_{c}") is None:
                raise ErroResposta(f"resposta sem o campo pedido {c!r}")
        return resposta
