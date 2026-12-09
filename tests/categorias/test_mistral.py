"""Provedor Mistral (provedor atual) com ``httpx.MockTransport``: sem rede, sem chave real."""

from __future__ import annotations

import json
from typing import Callable

import httpx
import pytest

from src_etl.categorias.inferencia.base import ErroAcesso, ErroResposta, ErroTransitorio
from src_etl.categorias.inferencia.mistral import API_URL, ClassificadorMistral
from src_etl.categorias.models import RespostaModelo

AMBOS = frozenset({"grande_area", "area_tematica"})
BOA = {
    "grande_area": "Engenharias", "confianca_grande_area": 0.9,
    "area_tematica": "Educação", "confianca_area_tematica": 0.8,
}


def _ok(conteudo: object = BOA, modelo: str | None = "mistral-small-2506") -> httpx.Response:
    corpo: dict = {"choices": [{"message": {"content": json.dumps(conteudo)}}]}
    if modelo:
        corpo["model"] = modelo
    return httpx.Response(200, json=corpo)


class Servidor:
    """Roteiro de respostas (ou exceções) servido pelo MockTransport."""

    def __init__(self, *roteiro: httpx.Response | Exception) -> None:
        self.roteiro = list(roteiro)
        self.requisicoes: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requisicoes.append(req)
        item = self.roteiro.pop(0) if len(self.roteiro) > 1 else self.roteiro[0]
        if isinstance(item, Exception):
            raise item
        return item


def _clf(servidor: Callable, chave: str | None = "segredo-falso", esperas: list[float] | None = None,
         **kw) -> ClassificadorMistral:
    return ClassificadorMistral(
        chave, cliente=httpx.Client(transport=httpx.MockTransport(servidor)),
        dormir=(esperas.append if esperas is not None else (lambda _s: None)), **kw,
    )


def test_200_valido_grava_o_modelo_da_resposta():
    s = Servidor(_ok())
    clf = _clf(s, modelo="mistral-small-latest")
    clf.iniciar()
    resp, modelo = clf.classificar("Título", "Resumo", AMBOS)
    assert isinstance(resp, RespostaModelo) and resp.grande_area == "Engenharias"
    assert modelo == "mistral-small-2506"  # identificador da resposta, não o pedido
    assert clf.nome == "mistral" and clf.origem == "provedor-atual"


def test_sem_model_na_resposta_usa_o_pedido():
    clf = _clf(Servidor(_ok(modelo=None)), modelo="mistral-small-latest")
    assert clf.classificar("T", "R", AMBOS)[1] == "mistral-small-latest"


def test_requisicao_conforme_o_contrato():
    s = Servidor(_ok())
    _clf(s, modelo="mistral-small-latest").classificar("Meu título", "Meu resumo", frozenset({"area_tematica"}))
    req = s.requisicoes[0]
    assert str(req.url) == API_URL == "https://api.mistral.ai/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer segredo-falso"
    corpo = json.loads(req.content)
    assert corpo["model"] == "mistral-small-latest" and corpo["temperature"] == 0
    assert corpo["response_format"] == {"type": "json_object"}
    assert [m["role"] for m in corpo["messages"]] == ["system", "user"]
    assert "Meu título" in corpo["messages"][1]["content"] and "area_tematica" in corpo["messages"][1]["content"]
    assert "grande_area" not in corpo["messages"][1]["content"]  # só os campos pedidos
    assert req.extensions["timeout"]["read"] == 60


def test_resposta_com_caixa_diferente_e_normalizada():
    clf = _clf(Servidor(_ok({**BOA, "grande_area": " engenharias "})))
    assert clf.classificar("T", "R", AMBOS)[0].grande_area == "Engenharias"


@pytest.mark.parametrize("status,corpo", [
    (401, {"message": "Unauthorized"}),
    (402, {"object": "error", "message": "billing_no_api_budget_configured"}),
    (403, {"message": "Forbidden"}),
])
def test_401_402_403_levam_a_erro_de_acesso_sem_repetir(status: int, corpo: dict):
    s = Servidor(httpx.Response(status, json=corpo))
    with pytest.raises(ErroAcesso):
        _clf(s).classificar("T", "R", AMBOS)
    assert len(s.requisicoes) == 1


def test_sem_chave_levanta_erro_de_acesso_sem_requisicao():
    s = Servidor(_ok())
    clf = _clf(s, chave=None)
    for chamada in (clf.iniciar, lambda: clf.classificar("T", "R", AMBOS)):
        with pytest.raises(ErroAcesso, match="sem chave"):
            chamada()
    assert s.requisicoes == []


def test_429_seguido_de_200_e_repetido():
    s = Servidor(httpx.Response(429), _ok())
    esperas: list[float] = []
    resp, _ = _clf(s, esperas=esperas).classificar("T", "R", AMBOS)
    assert resp.area_tematica == "Educação" and len(s.requisicoes) == 2 and len(esperas) == 1


def test_retry_after_e_respeitado():
    s = Servidor(httpx.Response(429, headers={"Retry-After": "7"}), _ok())
    esperas: list[float] = []
    _clf(s, esperas=esperas).classificar("T", "R", AMBOS)
    assert esperas == [7.0]


def test_5xx_persistente_esgota_4_tentativas_e_vira_transitorio():
    s = Servidor(httpx.Response(503))
    esperas: list[float] = []
    with pytest.raises(ErroTransitorio):
        _clf(s, esperas=esperas).classificar("T", "R", AMBOS)
    assert len(s.requisicoes) == 4 and len(esperas) == 3
    assert all(e <= 30 for e in esperas)


def test_timeout_esgota_e_vira_transitorio():
    s = Servidor(httpx.ReadTimeout("lento"))
    with pytest.raises(ErroTransitorio):
        _clf(s).classificar("T", "R", AMBOS)
    assert len(s.requisicoes) == 4


def test_erro_de_transporte_vira_transitorio():
    s = Servidor(httpx.ConnectError("sem rota"))
    with pytest.raises(ErroTransitorio):
        _clf(s).classificar("T", "R", AMBOS)


def test_400_vira_erro_de_resposta_sem_repetir():
    s = Servidor(httpx.Response(400, json={"message": "bad"}))
    with pytest.raises(ErroResposta):
        _clf(s).classificar("T", "R", AMBOS)
    assert len(s.requisicoes) == 1


@pytest.mark.parametrize("corpo", [
    httpx.Response(200, json={"choices": [{"message": {"content": "isto não é JSON"}}]}),
    httpx.Response(200, json={"choices": []}),
    httpx.Response(200, text="<html>"),
    _ok({**BOA, "grande_area": "Astrologia"}),                       # fora da lista
    _ok({"grande_area": "Engenharias", "confianca_grande_area": 0.9}),  # falta campo pedido
    _ok({**BOA, "confianca_grande_area": 7}),                         # confiança fora de 0..1
    _ok(["lista"]),
])
def test_resposta_fora_do_schema_vira_erro_de_resposta(corpo: httpx.Response):
    s = Servidor(corpo)
    with pytest.raises(ErroResposta):
        _clf(s).classificar("T", "R", AMBOS)
    assert len(s.requisicoes) == 1


def test_encerrar_e_idempotente_e_fecha_o_cliente_proprio():
    clf = ClassificadorMistral("k")
    clf.encerrar()
    clf.encerrar()
