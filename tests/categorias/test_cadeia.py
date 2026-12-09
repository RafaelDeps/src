"""Cadeia de classificadores (modo ci) com provedores falsos: sem rede, sem Mistral, sem modelo."""

from __future__ import annotations

from typing import Optional

import pytest

from src_etl.categorias.inferencia.base import (
    ErroAcesso,
    ErroIndisponivel,
    ErroResposta,
    ErroTransitorio,
)
from src_etl.categorias.inferencia.cadeia import Cadeia, CadeiaEsgotada, montar_cadeia
from src_etl.categorias.models import RespostaModelo

AMBOS = frozenset({"grande_area", "area_tematica"})
OK = RespostaModelo(
    grande_area="Engenharias", confianca_grande_area=0.9, area_tematica="Educação", confianca_area_tematica=0.8
)


class Falso:
    def __init__(self, nome: str = "llamacpp", origem: str = "ci-modelo-aberto",
                 erro_iniciar: Optional[Exception] = None, erros: Optional[list[Exception]] = None) -> None:
        self.nome, self.origem = nome, origem
        self.erro_iniciar = erro_iniciar
        self.erros = list(erros or [])
        self.iniciado = self.chamadas = self.encerrado = 0
        self.erro_ao_encerrar: Optional[Exception] = None

    def iniciar(self) -> None:
        self.iniciado += 1
        if self.erro_iniciar:
            raise self.erro_iniciar

    def classificar(self, titulo: str, resumo: str, campos: frozenset[str]):
        self.chamadas += 1
        if self.erros:
            e = self.erros.pop(0)
            if e is not None:
                raise e
        return OK, f"modelo-{self.nome}"

    def encerrar(self) -> None:
        self.encerrado += 1
        if self.erro_ao_encerrar:
            raise self.erro_ao_encerrar


def test_cadeia_ci_so_tem_llamacpp_mesmo_com_chave_no_ambiente(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MISTRAL_KEY", "segredo-falso")
    monkeypatch.setenv("MISTRAL_API_KEY", "segredo-falso")
    llama = Falso()
    cadeia = montar_cadeia("ci", llamacpp=llama)
    assert [p.nome for p in cadeia.provedores] == ["llamacpp"]
    res = cadeia.classificar("T", "R", AMBOS)
    assert res.provedor == "llamacpp" and res.origem == "ci-modelo-aberto" and res.modelo == "modelo-llamacpp"


def test_iniciar_so_na_primeira_classificacao_e_uma_vez():
    f = Falso()
    cadeia = Cadeia([f])
    assert f.iniciado == 0  # montar a cadeia não inicia nada (FR-009c)
    cadeia.classificar("T", "R", AMBOS)
    cadeia.classificar("T2", "R2", AMBOS)
    assert f.iniciado == 1 and f.chamadas == 2
    assert (cadeia.tentadas, cadeia.validas, cadeia.erros) == (2, 2, 0)


def test_cadeia_sem_candidatas_nunca_inicia():
    f = Falso()
    cadeia = Cadeia([f])
    cadeia.encerrar()
    assert f.iniciado == 0 and f.encerrado == 0


def test_erro_resposta_conta_como_erro_da_acao_sem_encerrar_a_execucao():
    f = Falso(erros=[ErroResposta("json ruim")])
    cadeia = Cadeia([f])
    with pytest.raises(ErroResposta):
        cadeia.classificar("T", "R", AMBOS)
    assert (cadeia.tentadas, cadeia.erros, cadeia.validas) == (1, 1, 0)
    assert not cadeia.esgotada
    cadeia.classificar("T2", "R2", AMBOS)  # a execução segue com o mesmo provedor
    assert (cadeia.tentadas, cadeia.erros, cadeia.validas) == (2, 1, 1)
    assert f.iniciado == 1


def test_erro_indisponivel_esvazia_a_cadeia_e_nao_tenta_de_novo():
    f = Falso(erro_iniciar=ErroIndisponivel("sem modelo"))
    cadeia = Cadeia([f])
    with pytest.raises(CadeiaEsgotada):
        cadeia.classificar("T", "R", AMBOS)
    assert cadeia.esgotada and cadeia.tentadas == 0  # candidata "não tentada"
    with pytest.raises(CadeiaEsgotada):
        cadeia.classificar("T2", "R2", AMBOS)
    assert f.iniciado == 1 and f.chamadas == 0
    estado = cadeia.estados()[0]
    assert estado["nome"] == "llamacpp" and estado["estado"] == "indisponivel" and "sem modelo" in estado["motivo"]


@pytest.mark.parametrize("erro", [ErroTransitorio("lento"), ErroAcesso("401"), ErroIndisponivel("morreu")])
def test_erro_do_provedor_abre_o_disjuntor(erro: Exception):
    f = Falso(erros=[erro])
    cadeia = Cadeia([f])
    with pytest.raises(CadeiaEsgotada):
        cadeia.classificar("T", "R", AMBOS)
    assert cadeia.esgotada and cadeia.validas == 0 and cadeia.tentadas == 1
    with pytest.raises(CadeiaEsgotada):
        cadeia.classificar("T2", "R2", AMBOS)
    assert f.chamadas == 1  # o provedor não volta mais na execução
    assert cadeia.estados()[0]["estado"] in {"disjuntor_aberto", "indisponivel"}


def test_fallback_para_o_proximo_provedor():
    a = Falso("a", erros=[ErroAcesso("402")])
    b = Falso("b", origem="modelo-local")
    cadeia = Cadeia([a, b])
    r1 = cadeia.classificar("T", "R", AMBOS)
    r2 = cadeia.classificar("T2", "R2", AMBOS)
    assert (r1.provedor, r2.provedor) == ("b", "b") and r1.origem == "modelo-local"
    assert a.chamadas == 1 and b.chamadas == 2
    assert [e["estado"] for e in cadeia.estados()] == ["disjuntor_aberto", "ok"]


def test_encerrar_so_os_iniciados_e_tolera_falha():
    a, b = Falso("a"), Falso("b")
    a.erro_ao_encerrar = RuntimeError("falha")
    cadeia = Cadeia([a, b])
    cadeia.classificar("T", "R", AMBOS)
    cadeia.encerrar()
    assert a.encerrado == 1 and b.encerrado == 0


def test_modo_invalido():
    with pytest.raises(ValueError):
        montar_cadeia("xyz", llamacpp=Falso())  # type: ignore[arg-type]


# ------------------------------------------------------------------ modo local (US3)

from src_etl.categorias.inferencia.mistral import ClassificadorMistral  # noqa: E402


def _local(mistral: Falso, llama: Falso) -> Cadeia:
    return montar_cadeia("local", llamacpp=llama, mistral=mistral)


def _mistral(**kw) -> Falso:
    return Falso("mistral", "provedor-atual", **kw)


def _llama(**kw) -> Falso:
    return Falso("llamacpp", "modelo-local", **kw)


def test_cadeia_local_e_mistral_depois_llamacpp():
    cadeia = _local(_mistral(), _llama())
    assert [p.nome for p in cadeia.provedores] == ["mistral", "llamacpp"]


def test_modo_ci_ignora_mistral_passada():
    cadeia = montar_cadeia("ci", llamacpp=_llama(), mistral=_mistral())
    assert [p.nome for p in cadeia.provedores] == ["llamacpp"]


def test_modo_local_exige_mistral():
    with pytest.raises(ValueError):
        montar_cadeia("local", llamacpp=_llama())


def test_mistral_saudavel_nao_inicia_o_modelo_local():
    m, l = _mistral(), _llama()
    cadeia = _local(m, l)
    r = cadeia.classificar("T", "R", AMBOS)
    cadeia.classificar("T2", "R2", AMBOS)
    assert r.provedor == "mistral" and r.origem == "provedor-atual"
    assert l.iniciado == 0 and l.chamadas == 0 and m.chamadas == 2
    cadeia.encerrar()
    assert l.encerrado == 0  # nunca iniciado, nada a encerrar


@pytest.mark.parametrize("erro", [ErroAcesso("401"), ErroAcesso("402 billing_no_api_budget_configured"),
                                  ErroTransitorio("5xx esgotado")])
def test_erro_da_mistral_abre_disjuntor_e_a_mesma_acao_vai_ao_modelo_local(erro: Exception):
    m, l = _mistral(erros=[erro]), _llama()
    cadeia = _local(m, l)
    r1 = cadeia.classificar("T", "R", AMBOS)
    r2 = cadeia.classificar("T2", "R2", AMBOS)
    r3 = cadeia.classificar("T3", "R3", AMBOS)
    assert (r1.provedor, r1.origem) == ("llamacpp", "modelo-local")
    assert r2.provedor == r3.provedor == "llamacpp"
    assert m.chamadas == 1  # nenhuma nova requisição à Mistral pelo resto da execução
    assert l.iniciado == 1 and l.chamadas == 3
    assert cadeia.tentadas == 3  # a ação que caiu no fallback conta uma vez só
    assert [e["estado"] for e in cadeia.estados()] == ["disjuntor_aberto", "ok"]


def test_sem_chave_segue_direto_ao_local_sem_requisicao():
    import httpx

    pedidos: list[httpx.Request] = []

    def servidor(req: httpx.Request) -> httpx.Response:
        pedidos.append(req)
        return httpx.Response(200)

    mistral = ClassificadorMistral(None, cliente=httpx.Client(transport=httpx.MockTransport(servidor)))
    l = _llama()
    cadeia = montar_cadeia("local", llamacpp=l, mistral=mistral)
    r = cadeia.classificar("T", "R", AMBOS)
    assert r.provedor == "llamacpp" and r.origem == "modelo-local" and pedidos == []
    estado = cadeia.estados()[0]
    assert estado["nome"] == "mistral" and estado["estado"] == "disjuntor_aberto" and "sem chave" in estado["motivo"]


def test_modelo_local_indisponivel_com_mistral_falhando_esvazia_a_cadeia():
    m = _mistral(erros=[ErroAcesso("403")])
    l = _llama(erro_iniciar=ErroIndisponivel("sem modelo"))
    cadeia = _local(m, l)
    with pytest.raises(CadeiaEsgotada):
        cadeia.classificar("T", "R", AMBOS)
    assert cadeia.esgotada and cadeia.validas == 0
    with pytest.raises(CadeiaEsgotada):
        cadeia.classificar("T2", "R2", AMBOS)
    assert m.chamadas == 1 and l.iniciado == 1
    assert [e["estado"] for e in cadeia.estados()] == ["disjuntor_aberto", "indisponivel"]


def test_erro_de_resposta_da_mistral_nao_aciona_fallback():
    m, l = _mistral(erros=[ErroResposta("json ruim")]), _llama()
    cadeia = _local(m, l)
    with pytest.raises(ErroResposta):
        cadeia.classificar("T", "R", AMBOS)
    assert l.iniciado == 0 and cadeia.erros == 1
    assert cadeia.classificar("T2", "R2", AMBOS).provedor == "mistral"  # disjuntor fechado


# ------------------------------------------------------------------ limite e orçamento (US4, T097)

from src_etl.categorias.inferencia.cadeia import LimiteAtingido  # noqa: E402


class Relogio:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_limite_conta_acoes_tentadas_com_todos_os_provedores_falhando():
    f = Falso(erros=[ErroResposta("ruim")] * 10)
    cadeia = Cadeia([f], limite=3)
    for _ in range(3):
        with pytest.raises(ErroResposta):
            cadeia.classificar("T", "R", AMBOS)
    with pytest.raises(LimiteAtingido):
        cadeia.classificar("T", "R", AMBOS)
    assert cadeia.tentadas == 3 and cadeia.erros == 3 and f.chamadas == 3
    assert cadeia.parada == "limite" and f.encerrado == 1


def test_limite_conta_acao_e_nao_requisicao_com_fallback():
    a = Falso("a", erros=[ErroAcesso("402")])
    b = Falso("b", origem="modelo-local")
    cadeia = Cadeia([a, b], limite=2)
    cadeia.classificar("T", "R", AMBOS)  # a falha, b responde: 2 requisições, 1 ação
    cadeia.classificar("T2", "R2", AMBOS)
    with pytest.raises(LimiteAtingido):
        cadeia.classificar("T3", "R3", AMBOS)
    assert cadeia.tentadas == 2 and a.chamadas + b.chamadas == 3


def test_sem_limite_nunca_levanta_limite():
    cadeia = Cadeia([Falso()])
    for _ in range(5):
        cadeia.classificar("T", "R", AMBOS)
    assert cadeia.parada is None


def test_orcamento_esgotado_nao_inicia_nova_acao_e_encerra_o_provedor():
    rel = Relogio()
    f = Falso()
    cadeia = Cadeia([f], orcamento_segundos=60, relogio=rel)
    cadeia.classificar("T", "R", AMBOS)
    rel.t = 59.9
    cadeia.classificar("T2", "R2", AMBOS)
    rel.t = 60.0
    with pytest.raises(LimiteAtingido):
        cadeia.classificar("T3", "R3", AMBOS)
    assert f.chamadas == 2 and f.encerrado == 1 and cadeia.parada == "orcamento"
