"""Ciclo de vida e cliente do llama-server, só com transporte e subprocesso falsos."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest

from src_etl.categorias.inferencia.base import (
    ErroIndisponivel,
    ErroResposta,
    ErroTransitorio,
)
from src_etl.categorias.inferencia.llamacpp import ClassificadorLlamaCpp
from src_etl.categorias.inferencia.modelo import Caminhos
from src_etl.categorias.inferencia.prompt import schema_resposta
from src_etl.categorias.models import ManifestoModelo, RespostaModelo

H = "a" * 64
AMBOS = frozenset({"grande_area", "area_tematica"})
BOA = {
    "grande_area": "Engenharias", "confianca_grande_area": 0.9,
    "area_tematica": "Educação", "confianca_area_tematica": 0.8,
}


def _manifesto(timeout_carga: float = 10) -> ManifestoModelo:
    return ManifestoModelo.model_validate({
        "versao_manifesto": 1,
        "modelo": {
            "id_registro": "t/m@rev1:m.gguf", "repo": "t/m", "revisao": "rev1", "arquivo": "m.gguf",
            "tamanho": 1, "sha256": H, "licenca": "Apache-2.0", "url": "https://hf.test/t/m/resolve/rev1/m.gguf",
        },
        "runtime": {
            "nome": "llama.cpp", "build": "b1", "arquivo": "rt.tar.gz", "tamanho": 1, "sha256": H,
            "licenca": "MIT", "url": "https://gh.test/rel/download/b1/rt.tar.gz",
        },
        "parametros": {"timeout_carga_s": timeout_carga, "threads": 3},
    })


class ProcFalso:
    def __init__(self, vivo: bool = True, demora_em_terminar: bool = False) -> None:
        self.vivo, self.demora = vivo, demora_em_terminar
        self.chamadas: list[str] = []
        self.stdout = None

    def poll(self) -> int | None:
        return None if self.vivo else 1

    def terminate(self) -> None:
        self.chamadas.append("terminate")

    def wait(self, timeout: float | None = None) -> int:
        self.chamadas.append(f"wait({timeout})")
        if self.demora and "kill" not in self.chamadas:
            raise subprocess.TimeoutExpired("llama-server", timeout or 0)
        return 0

    def kill(self) -> None:
        self.chamadas.append("kill")


class Relogio:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.t += s


class Montagem:
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response], proc: ProcFalso | None = None,
                 timeout_carga: float = 10) -> None:
        self.proc = proc or ProcFalso()
        self.lancamentos: list[tuple[list[str], dict[str, Any]]] = []
        self.relogio = Relogio()
        self.pedidos: list[httpx.Request] = []

        def h(req: httpx.Request) -> httpx.Response:
            self.pedidos.append(req)
            return handler(req)

        def popen(args: list[str], **kw: Any) -> ProcFalso:
            self.lancamentos.append((args, kw))
            return self.proc

        caminhos = Caminhos(Path("/x"), Path("/x/m.gguf"), Path("/x/rt.tar.gz"), Path("/x/bin"), Path("/x/bin/llama-server"))
        self.garantir_chamadas: list[bool] = []

        def garantir(m: ManifestoModelo, baixar: bool = True, **kw: Any) -> Caminhos:
            self.garantir_chamadas.append(baixar)
            return caminhos

        self.c = ClassificadorLlamaCpp(
            _manifesto(timeout_carga), cliente=httpx.Client(transport=httpx.MockTransport(h)),
            popen=popen, porta_livre=lambda: 5555, garantir=garantir,
            dormir=self.relogio.dormir, relogio=self.relogio,
        )


def _chat(conteudo: Any) -> httpx.Response:
    texto = conteudo if isinstance(conteudo, str) else json.dumps(conteudo)
    return httpx.Response(200, json={"choices": [{"message": {"content": texto}}]})


def _health_depois(n_503: int, resto: Callable[[httpx.Request], httpx.Response]):
    estado = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/health":
            estado["n"] += 1
            return httpx.Response(503 if estado["n"] <= n_503 else 200, json={"status": "ok"})
        return resto(req)

    return handler


def test_iniciar_espera_health_503_depois_200_e_monta_comando():
    mt = Montagem(_health_depois(2, lambda r: _chat(BOA)))
    mt.c.iniciar()
    assert mt.garantir_chamadas == [True]
    args, kw = mt.lancamentos[0]
    assert args[0] == "/x/bin/llama-server"
    juntos = " ".join(args)
    for esperado in ("-m /x/m.gguf", "--host 127.0.0.1", "--port 5555", "-c 4096", "-t 3", "-np 1",
                     "--jinja", "--reasoning-budget 0", "--no-webui"):
        assert esperado in juntos
    assert kw["env"]["LD_LIBRARY_PATH"].startswith("/x/bin")
    assert [p.url.path for p in mt.pedidos].count("/health") == 3


def test_iniciar_respeita_baixar_false():
    mt = Montagem(_health_depois(0, lambda r: _chat(BOA)))
    mt.c._baixar = False
    mt.c.iniciar()
    assert mt.garantir_chamadas == [False]


def test_health_que_nunca_fica_200_leva_a_indisponivel_e_encerra():
    mt = Montagem(lambda r: httpx.Response(503), timeout_carga=3)
    with pytest.raises(ErroIndisponivel, match="/health"):
        mt.c.iniciar()
    assert "terminate" in mt.proc.chamadas  # não deixa o servidor órfão


def test_processo_que_morre_durante_a_carga_e_indisponivel():
    mt = Montagem(lambda r: httpx.Response(503), proc=ProcFalso(vivo=False))
    with pytest.raises(ErroIndisponivel, match="encerrou"):
        mt.c.iniciar()


def test_garantir_indisponivel_propaga():
    mt = Montagem(lambda r: httpx.Response(200))

    def ruim(*a: Any, **k: Any) -> Caminhos:
        raise ErroIndisponivel("sem modelo")

    mt.c._garantir = ruim
    with pytest.raises(ErroIndisponivel, match="sem modelo"):
        mt.c.iniciar()
    assert mt.lancamentos == []


def test_requisicao_com_schema_e_sem_raciocinio():
    mt = Montagem(_health_depois(0, lambda r: _chat(BOA)))
    mt.c.iniciar()
    resp, ident = mt.c.classificar("Título", "Resumo", AMBOS)
    corpo = json.loads(mt.pedidos[-1].content)
    assert mt.pedidos[-1].url.path == "/v1/chat/completions"
    assert corpo["response_format"]["type"] == "json_schema"
    assert corpo["response_format"]["json_schema"]["name"] == "categorias"
    assert corpo["response_format"]["json_schema"]["schema"] == schema_resposta(AMBOS)
    assert corpo["chat_template_kwargs"] == {"enable_thinking": False}
    assert (corpo["temperature"], corpo["seed"], corpo["max_tokens"]) == (0, 42, 128)
    assert [m["role"] for m in corpo["messages"]] == ["system", "user"]
    assert "Título: Título" in corpo["messages"][1]["content"]
    assert isinstance(resp, RespostaModelo) and resp.grande_area == "Engenharias"
    assert ident == "t/m@rev1:m.gguf"


def test_origem_configuravel():
    mt = Montagem(_health_depois(0, lambda r: _chat(BOA)))
    assert mt.c.origem == "ci-modelo-aberto" and mt.c.nome == "llamacpp"
    local = ClassificadorLlamaCpp(_manifesto(), origem="modelo-local")
    assert local.origem == "modelo-local"


@pytest.mark.parametrize("conteudo", [
    "isto não é json",
    {"grande_area": "Astrologia", "confianca_grande_area": 0.9, "area_tematica": "Educação", "confianca_area_tematica": 0.8},
    {"grande_area": "Engenharias", "confianca_grande_area": 7, "area_tematica": "Educação", "confianca_area_tematica": 0.8},
    {"grande_area": "Engenharias", "confianca_grande_area": 0.9},  # faltou o campo pedido
    ["lista"],
])
def test_json_fora_do_schema_leva_a_erro_resposta(conteudo: Any):
    mt = Montagem(_health_depois(0, lambda r: _chat(conteudo)))
    mt.c.iniciar()
    with pytest.raises(ErroResposta):
        mt.c.classificar("T", "R", AMBOS)


def test_corpo_http_inesperado_leva_a_erro_resposta():
    mt = Montagem(_health_depois(0, lambda r: httpx.Response(200, json={"foo": 1})))
    mt.c.iniciar()
    with pytest.raises(ErroResposta):
        mt.c.classificar("T", "R", AMBOS)


def test_http_4xx_e_erro_resposta_e_5xx_transitorio():
    mt = Montagem(_health_depois(0, lambda r: httpx.Response(400)))
    mt.c.iniciar()
    with pytest.raises(ErroResposta):
        mt.c.classificar("T", "R", AMBOS)
    mt2 = Montagem(_health_depois(0, lambda r: httpx.Response(503)))
    mt2.c.iniciar()
    with pytest.raises(ErroTransitorio):
        mt2.c.classificar("T", "R", AMBOS)


def test_timeout_apos_servidor_pronto_tenta_duas_vezes_e_leva_a_transitorio():
    def estoura(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lento", request=req)

    mt = Montagem(_health_depois(0, estoura))
    mt.c.iniciar()
    with pytest.raises(ErroTransitorio):
        mt.c.classificar("T", "R", AMBOS)
    assert [p.url.path for p in mt.pedidos].count("/v1/chat/completions") == 2


def test_timeout_na_primeira_e_sucesso_na_segunda():
    estado = {"n": 0}

    def resto(req: httpx.Request) -> httpx.Response:
        estado["n"] += 1
        if estado["n"] == 1:
            raise httpx.ConnectError("recusada", request=req)
        return _chat(BOA)

    mt = Montagem(_health_depois(0, resto))
    mt.c.iniciar()
    resp, _ = mt.c.classificar("T", "R", AMBOS)
    assert resp.area_tematica == "Educação"


def test_so_campo_pedido_e_exigido():
    mt = Montagem(_health_depois(0, lambda r: _chat({"area_tematica": "Cultura", "confianca_area_tematica": 0.7})))
    mt.c.iniciar()
    resp, _ = mt.c.classificar("T", "R", frozenset({"area_tematica"}))
    assert resp.area_tematica == "Cultura" and resp.grande_area is None


def test_encerrar_faz_terminate_e_depois_kill():
    proc = ProcFalso(demora_em_terminar=True)
    mt = Montagem(_health_depois(0, lambda r: _chat(BOA)), proc=proc)
    mt.c.iniciar()
    mt.c.encerrar()
    assert proc.chamadas[:3] == ["terminate", "wait(10)", "kill"]
    mt.c.encerrar()  # idempotente
    assert proc.chamadas.count("terminate") == 1


def test_encerrar_sem_iniciar_e_seguro():
    ClassificadorLlamaCpp(_manifesto()).encerrar()
