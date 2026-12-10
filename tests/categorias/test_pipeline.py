"""Orquestração do US1, offline: reaplicar, candidatas, relatório."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

import pytest

from src_etl.categorias import pipeline
from src_etl.categorias.models import ArquivoCategoriasInvalido
from src_etl.etl.consolidar import consolidar

from .conftest import FIXTURES

GA_INF = "Grande área conhecimento (inferida)"
AT_INF = "Área temática principal (inferida)"


@pytest.fixture
def estado(tmp_path: Path) -> Path:
    destino = tmp_path / "estado" / "categorias_inferidas.json"
    destino.parent.mkdir()
    shutil.copy(FIXTURES / "estado.json", destino)
    return destino


def _acao(acoes_dir: Path, i: str) -> dict:
    return json.loads((acoes_dir / f"acao_{i}.json").read_text("utf-8"))


def test_reaplicar_grava_inferida_sem_alterar_estado(acoes_dir: Path, estado: Path):
    antes = estado.read_bytes()
    rel = pipeline.reaplicar(acoes_dir, estado)
    assert estado.read_bytes() == antes  # byte a byte
    a = _acao(acoes_dir, "1006")
    assert a[GA_INF] == "Linguística, Letras e Artes" and a[AT_INF] == "Cultura"
    assert set(a["_inferencia"]) == {"grande_area", "area_tematica"}
    assert _acao(acoes_dir, "1003")[GA_INF] == "Ciências da Saúde"
    assert AT_INF not in _acao(acoes_dir, "1003")          # negativo
    assert GA_INF not in _acao(acoes_dir, "1001")          # SRC prevalece
    assert AT_INF not in _acao(acoes_dir, "1001")          # categoria inválida
    assert GA_INF not in _acao(acoes_dir, "1002")          # processo divergente
    assert GA_INF not in _acao(acoes_dir, "1007")          # residual removido (SRC preenchido)
    assert rel.reaplicadas == {"grande_area": 2, "area_tematica": 1}
    assert rel.hash_divergente == ["1003"] and rel.orfaos == ["9999"]


def test_reaplicar_idempotente(acoes_dir: Path, estado: Path):
    pipeline.reaplicar(acoes_dir, estado)
    snapshot = {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")}
    pipeline.reaplicar(acoes_dir, estado)
    assert {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")} == snapshot


def test_reaplicar_arquivo_ausente_avisa_e_segue(
    acoes_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.WARNING, logger="src_etl.categorias")
    rel = pipeline.reaplicar(acoes_dir, tmp_path / "nao-existe.json")
    assert rel.reaplicadas == {"grande_area": 0, "area_tematica": 0}
    assert any("ausente ou vazio" in r.message for r in caplog.records)
    assert not (tmp_path / "nao-existe.json").exists()  # reaplicar nunca cria o arquivo


def test_reaplicar_arquivo_corrompido_nao_sobrescreve(acoes_dir: Path, tmp_path: Path):
    ruim = tmp_path / "ruim.json"
    ruim.write_text("{quebrado", encoding="utf-8")
    antes = {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")}
    with pytest.raises(ArquivoCategoriasInvalido):
        pipeline.reaplicar(acoes_dir, ruim)
    assert ruim.read_text("utf-8") == "{quebrado"
    assert {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")} == antes


def test_reaplicar_grava_relatorio(acoes_dir: Path, estado: Path, tmp_path: Path):
    destino = tmp_path / "data" / "rel.json"
    pipeline.reaplicar(acoes_dir, estado, relatorio_path=destino)
    assert json.loads(destino.read_text("utf-8"))["total_acoes"] == 7


def test_reaplicar_resumo_github(
    acoes_dir: Path, estado: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    resumo = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(resumo))
    pipeline.reaplicar(acoes_dir, estado, github_summary=True)
    assert "Categorias persistidas" in resumo.read_text("utf-8")


def test_candidatas_so_acoes_novas(acoes_dir: Path, estado: Path):
    res = pipeline.candidatas(acoes_dir, estado)
    assert [c.acao_id for c in res.candidatas] == ["1004"]
    assert res.sem_texto == 1


def test_candidatas_github_output(
    acoes_dir: Path, estado: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    saida = tmp_path / "out.txt"
    saida.write_text("x=1\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(saida))
    pipeline.candidatas(acoes_dir, estado, github_output=True)
    assert saida.read_text("utf-8") == "x=1\ncandidatas=1\n"


def test_candidatas_fixture_sem_candidatas(estado: Path):
    res = pipeline.candidatas(FIXTURES / "acoes_sem_candidatas", estado)
    assert res.candidatas == []


def test_relatorio_nao_escreve_acoes(acoes_dir: Path, estado: Path):
    antes = {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")}
    rel = pipeline.relatorio(acoes_dir, estado)
    assert {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")} == antes
    assert rel.candidatas == 1 and rel.reaplicadas["grande_area"] == 2


def test_end_to_end_consolidacao_contem_inferidas(acoes_dir: Path, estado: Path, tmp_path: Path):
    pipeline.reaplicar(acoes_dir, estado)
    out = consolidar(acoes_dir, tmp_path / "sem-part", tmp_path / "cons.json")
    acoes = {a["acao_id"]: a for a in json.loads(out.read_text("utf-8"))["acoes"]}
    assert acoes["1006"][GA_INF] == "Linguística, Letras e Artes"
    assert acoes["1003"][GA_INF] == "Ciências da Saúde"
    assert "_inferencia" in acoes["1006"]


# ------------------------------------------------------------------ inferir (US2, modo ci)

from datetime import datetime  # noqa: E402

from src_etl.categorias.extract import ler_arquivo  # noqa: E402
from src_etl.categorias.inferencia.base import ErroIndisponivel, ErroResposta  # noqa: E402
from src_etl.categorias.inferencia.cadeia import Cadeia  # noqa: E402
from src_etl.categorias.models import (  # noqa: E402
    InferenciaCampo,
    RegistroCategoria,
    RespostaModelo,
)
from src_etl.categorias.transform import hash_conteudo  # noqa: E402

MODELO_FALSO = "Qwen/Qwen3-4B-GGUF@bc640142:Qwen3-4B-Q4_K_M.gguf"


def _resposta(ga: str = "Engenharias", cga: float = 0.9, at: str = "Educação", cat: float = 0.8) -> RespostaModelo:
    return RespostaModelo(
        grande_area=ga, confianca_grande_area=cga, area_tematica=at, confianca_area_tematica=cat
    )


class Provedor:
    """Classificador falso com respostas roteirizadas (``Exception`` na fila é levantada)."""

    nome = "llamacpp"
    origem = "ci-modelo-aberto"

    def __init__(self, roteiro: list | None = None, erro_iniciar: Exception | None = None) -> None:
        self.roteiro = list(roteiro or [])
        self.erro_iniciar = erro_iniciar
        self.iniciado = self.encerrado = 0
        self.vistos: list[tuple[str, frozenset]] = []

    def iniciar(self) -> None:
        self.iniciado += 1
        if self.erro_iniciar:
            raise self.erro_iniciar

    def classificar(self, titulo: str, resumo: str, campos: frozenset):
        self.vistos.append((titulo, campos))
        item = self.roteiro.pop(0) if self.roteiro else _resposta()
        if isinstance(item, BaseException):
            raise item
        return item, MODELO_FALSO

    def encerrar(self) -> None:
        self.encerrado += 1


def _nova_acao(acoes_dir: Path, i: str, titulo: str = "Título novo", resumo: str = "Resumo novo") -> None:
    dados = {
        "acao_id": i, "Processo nº": f"23158.0{i}/2026-01", "Título ação": titulo, "Resumo": resumo,
        "Grande área conhecimento": "", "Área temática principal": "",
    }
    (acoes_dir / f"acao_{i}.json").write_text(json.dumps(dados, ensure_ascii=False, indent=2), "utf-8")


def _inferir(acoes_dir: Path, estado: Path, prov: Provedor, agora: datetime, **kw):
    return pipeline.inferir(acoes_dir, estado, modo="ci", cadeia=Cadeia([prov]), agora=agora, **kw)


def test_inferir_so_candidatas_grava_origem_modelo_e_aplica(acoes_dir: Path, estado: Path, agora: datetime):
    outras = {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json") if p.name != "acao_1004.json"}
    prov = Provedor()
    rel = _inferir(acoes_dir, estado, prov, agora)
    assert [v[1] for v in prov.vistos] == [frozenset({"grande_area", "area_tematica"})] and len(prov.vistos) == 1
    reg = {r.acao_id: r for r in ler_arquivo(estado).registros}["1004"]
    acao = _acao(acoes_dir, "1004")
    for campo, cat in (("grande_area", "Engenharias"), ("area_tematica", "Educação")):
        inf = getattr(reg, campo)
        assert (inf.status, inf.categoria, inf.origem, inf.modelo, inf.data) == (
            "positivo", cat, "ci-modelo-aberto", MODELO_FALSO, agora
        )
    assert reg.hash_conteudo == hash_conteudo(acao["Título ação"], acao["Resumo"])
    assert acao[GA_INF] == "Engenharias" and acao[AT_INF] == "Educação"
    assert acao["_inferencia"]["grande_area"]["origem"] == "ci-modelo-aberto"
    assert acao["_inferencia"]["area_tematica"]["modelo"] == MODELO_FALSO
    assert rel.candidatas == 1 and rel.tentadas == 1 and rel.erros == 0 and rel.codigo_saida == 0
    assert rel.inferidas_agora == {"ci-modelo-aberto": {"grande_area": 1, "area_tematica": 1}}
    # nenhuma outra ação foi tocada além das reaplicações já feitas antes
    assert {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json") if p.name in outras} == outras
    assert prov.iniciado == 1 and prov.encerrado == 1


def test_inferir_sem_candidatas_nao_chama_provedor_nem_carrega_manifesto(
    tmp_path: Path, estado: Path, agora: datetime
):
    acoes = tmp_path / "acoes"
    shutil.copytree(FIXTURES / "acoes_sem_candidatas", acoes)
    prov = Provedor()
    rel = _inferir(acoes, estado, prov, agora)
    assert prov.iniciado == 0 and prov.vistos == [] and prov.encerrado == 0
    assert rel.candidatas == 0 and rel.tentadas == 0 and rel.codigo_saida == 0
    # sem cadeia injetada e sem manifesto: nada é carregado nem baixado
    rel2 = pipeline.inferir(acoes, estado, modo="ci", manifesto=tmp_path / "nao-existe.json", agora=agora)
    assert rel2.candidatas == 0


def test_inferir_grava_arquivo_a_cada_acao_concluida(acoes_dir: Path, estado: Path, agora: datetime):
    _nova_acao(acoes_dir, "1010")
    _nova_acao(acoes_dir, "1011")
    prov = Provedor(roteiro=[_resposta(), _resposta(ga="Ciências Humanas"), RuntimeError("timeout do job")])
    with pytest.raises(RuntimeError):
        _inferir(acoes_dir, estado, prov, agora)
    ids = {r.acao_id for r in ler_arquivo(estado).registros}
    assert {"1004", "1010"} <= ids and "1011" not in ids  # o já inferido não se perde
    assert _acao(acoes_dir, "1010")[GA_INF] == "Ciências Humanas"
    assert prov.encerrado == 1  # servidor encerrado mesmo na falha (finally)


def test_inferir_falha_do_modelo_deixa_candidatas_sem_categoria_sem_excecao(
    acoes_dir: Path, estado: Path, agora: datetime
):
    antes = estado.read_bytes()
    prov = Provedor(erro_iniciar=ErroIndisponivel("sem modelo"))
    rel = _inferir(acoes_dir, estado, prov, agora)
    assert estado.read_bytes() == antes
    assert GA_INF not in _acao(acoes_dir, "1004")
    assert rel.candidatas == 1 and rel.tentadas == 0
    assert rel.inferidas_agora == {} and rel.provedores[0]["estado"] == "indisponivel"


def test_inferir_erro_de_resposta_conta_e_segue(acoes_dir: Path, estado: Path, agora: datetime):
    _nova_acao(acoes_dir, "1010")
    prov = Provedor(roteiro=[ErroResposta("json ruim"), _resposta()])
    rel = _inferir(acoes_dir, estado, prov, agora)
    assert rel.erros == 1 and rel.tentadas == 2
    ids = {r.acao_id for r in ler_arquivo(estado).registros}
    assert "1010" in ids and "1004" not in ids  # a que falhou segue candidata
    assert GA_INF not in _acao(acoes_dir, "1004")


def test_inferir_negativo_e_registrado_e_nao_e_reenviado(acoes_dir: Path, estado: Path, agora: datetime):
    prov = Provedor(roteiro=[_resposta(ga="INDEFINIDO", at="Cultura", cat=0.3)])
    rel = _inferir(acoes_dir, estado, prov, agora)
    reg = {r.acao_id: r for r in ler_arquivo(estado).registros}["1004"]
    assert (reg.grande_area.status, reg.grande_area.motivo) == ("negativo", "indefinido")
    assert (reg.area_tematica.status, reg.area_tematica.motivo) == ("negativo", "confianca_baixa")
    assert rel.negativas_agora == {"ci-modelo-aberto": {"grande_area": 1, "area_tematica": 1}}
    assert GA_INF not in _acao(acoes_dir, "1004")
    prov2 = Provedor()
    _inferir(acoes_dir, estado, prov2, agora)
    assert prov2.iniciado == 0 and prov2.vistos == []  # FR-003: nunca reenviado


def test_inferir_idempotente(acoes_dir: Path, estado: Path, agora: datetime):
    _inferir(acoes_dir, estado, Provedor(), agora)
    arquivo = estado.read_bytes()
    acoes = {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")}
    _inferir(acoes_dir, estado, Provedor(), agora)
    assert estado.read_bytes() == arquivo
    assert {p.name: p.read_bytes() for p in acoes_dir.glob("acao_*.json")} == acoes


def test_inferir_cria_arquivo_quando_ausente(acoes_dir: Path, tmp_path: Path, agora: datetime):
    destino = tmp_path / "novo" / "categorias.json"
    _inferir(acoes_dir, destino, Provedor(), agora)
    assert {r.acao_id for r in ler_arquivo(destino).registros} >= {"1004"}


def test_inferir_hash_divergente_vai_ao_relatorio(acoes_dir: Path, tmp_path: Path, agora: datetime):
    _nova_acao(acoes_dir, "1010", titulo="Texto novo", resumo="Resumo novo")
    ga = InferenciaCampo(
        status="positivo", categoria="Outros", motivo=None, origem="ci-modelo-aberto", modelo="m",
        data=agora, confianca=0.9, ref_commit=None,
    )
    reg = RegistroCategoria(
        acao_id="1010", processo="23158.01010/2026-01", hash_conteudo="sha256:" + "0" * 64,
        grande_area=ga, area_tematica=None,
    )
    from src_etl.categorias.models import ArquivoCategorias
    from src_etl.categorias import load

    estado = tmp_path / "e.json"
    load.gravar_arquivo(estado, ArquivoCategorias(versao_schema=1, registros=[reg]))
    prov = Provedor()
    rel = _inferir(acoes_dir, estado, prov, agora)
    assert [v[1] for v in prov.vistos if v[0] == "Texto novo"] == [frozenset({"area_tematica"})]
    novo = {r.acao_id: r for r in ler_arquivo(estado).registros}["1010"]
    assert novo.hash_conteudo == hash_conteudo("Texto novo", "Resumo novo")
    assert novo.grande_area == ga and novo.area_tematica.categoria == "Educação"
    assert "1010" in rel.hash_divergente


def test_inferir_emite_relatorio_e_resumo(
    acoes_dir: Path, estado: Path, agora: datetime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    resumo = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(resumo))
    destino = tmp_path / "rel.json"
    _inferir(acoes_dir, estado, Provedor(), agora, relatorio_path=destino)
    dados = json.loads(destino.read_text("utf-8"))
    assert dados["inferidas_agora"] == {"ci-modelo-aberto": {"grande_area": 1, "area_tematica": 1}}
    assert resumo.exists()


def test_inferir_arquivo_corrompido_nao_sobrescreve(acoes_dir: Path, tmp_path: Path, agora: datetime):
    ruim = tmp_path / "ruim.json"
    ruim.write_text("{quebrado", encoding="utf-8")
    prov = Provedor()
    with pytest.raises(ArquivoCategoriasInvalido):
        _inferir(acoes_dir, ruim, prov, agora)
    assert ruim.read_text("utf-8") == "{quebrado" and prov.iniciado == 0


# ------------------------------------------------------------------ inferir, modo local (US3)

from src_etl.categorias import config as config_mod  # noqa: E402
from src_etl.categorias.inferencia import llamacpp as llamacpp_mod  # noqa: E402
from src_etl.categorias.inferencia.base import ErroAcesso  # noqa: E402

MANIFESTO_REAL = FIXTURES.parent.parent.parent / "config" / "modelo-aberto.json"


class ProvedorMistral(Provedor):
    nome = "mistral"
    origem = "provedor-atual"


class ProvedorLocal(Provedor):
    origem = "modelo-local"


def _inferir_local(acoes_dir: Path, estado: Path, mistral: Provedor, local: Provedor, agora: datetime, **kw):
    from src_etl.categorias.inferencia.cadeia import montar_cadeia

    cadeia = montar_cadeia("local", llamacpp=local, mistral=mistral)
    return pipeline.inferir(acoes_dir, estado, modo="local", cadeia=cadeia, agora=agora, **kw)


def test_local_mistral_saudavel_grava_provedor_atual_e_nao_inicia_local(
    acoes_dir: Path, estado: Path, agora: datetime
):
    m, l = ProvedorMistral(), ProvedorLocal()
    rel = _inferir_local(acoes_dir, estado, m, l, agora)
    reg = {r.acao_id: r for r in ler_arquivo(estado).registros}["1004"]
    assert reg.grande_area.origem == "provedor-atual" and reg.area_tematica.origem == "provedor-atual"
    assert l.iniciado == 0 and rel.inferidas_agora == {"provedor-atual": {"grande_area": 1, "area_tematica": 1}}


def test_local_fallback_grava_origem_modelo_local(acoes_dir: Path, estado: Path, agora: datetime):
    m = ProvedorMistral(roteiro=[ErroAcesso("402")])
    l = ProvedorLocal()
    rel = _inferir_local(acoes_dir, estado, m, l, agora)
    reg = {r.acao_id: r for r in ler_arquivo(estado).registros}["1004"]
    assert reg.grande_area.origem == "modelo-local" and reg.grande_area.modelo == MODELO_FALSO
    assert _acao(acoes_dir, "1004")[GA_INF] == "Engenharias"
    assert rel.inferidas_agora == {"modelo-local": {"grande_area": 1, "area_tematica": 1}}
    assert rel.codigo_saida == 0 and rel.tentadas == 1
    estados = {p["nome"]: p["estado"] for p in rel.provedores}
    assert estados == {"mistral": "disjuntor_aberto", "llamacpp": "ok"}
    assert m.encerrado == 1 and l.encerrado == 1


def test_local_todos_indisponiveis_termina_sem_excecao_e_sem_corromper(
    acoes_dir: Path, estado: Path, agora: datetime
):
    _nova_acao(acoes_dir, "1010")
    antes = estado.read_bytes()
    m = ProvedorMistral(roteiro=[ErroAcesso("401")])
    l = ProvedorLocal(erro_iniciar=ErroIndisponivel("sem modelo"))
    rel = _inferir_local(acoes_dir, estado, m, l, agora)
    assert estado.read_bytes() == antes
    ler_arquivo(estado)  # segue válido
    for i in ("1004", "1010"):
        assert GA_INF not in _acao(acoes_dir, i) and AT_INF not in _acao(acoes_dir, i)
    assert rel.candidatas == 2 and rel.inferidas_agora == {}
    assert {p["estado"] for p in rel.provedores} == {"disjuntor_aberto", "indisponivel"}


def test_local_sem_chave_nao_aborta_e_vai_ao_modelo_local(
    acoes_dir: Path, estado: Path, agora: datetime, monkeypatch: pytest.MonkeyPatch
):
    # FR-008: _cadeia_padrao real, sem chave; llama.cpp substituído por falso (nada baixado/iniciado)
    for k in ("MISTRAL_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config_mod, "obter_chave_mistral", lambda env_path=".env": None)
    criados: list[ProvedorLocal] = []

    def fabrica(manifesto, *, origem, baixar):
        p = ProvedorLocal()
        p.origem_recebida, p.baixar = origem, baixar  # type: ignore[attr-defined]
        criados.append(p)
        return p

    monkeypatch.setattr(llamacpp_mod, "ClassificadorLlamaCpp", fabrica)
    rel = pipeline.inferir(acoes_dir, estado, modo="local", manifesto=MANIFESTO_REAL, agora=agora)
    assert criados[0].origem_recebida == "modelo-local"  # type: ignore[attr-defined]
    assert rel.inferidas_agora == {"modelo-local": {"grande_area": 1, "area_tematica": 1}}
    assert rel.provedores[0]["nome"] == "mistral" and "sem chave" in rel.provedores[0]["motivo"]


def test_local_usa_chave_e_modelo_informados(
    acoes_dir: Path, estado: Path, agora: datetime, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(config_mod, "obter_chave_mistral", lambda env_path=".env": "k")
    monkeypatch.setattr(llamacpp_mod, "ClassificadorLlamaCpp", lambda m, *, origem, baixar: ProvedorLocal())
    visto: dict = {}

    def espiao(chave, **kw):
        visto.update(chave=chave, **kw)
        return ProvedorMistral()

    from src_etl.categorias.inferencia import mistral as mistral_mod

    monkeypatch.setattr(mistral_mod, "ClassificadorMistral", espiao)
    pipeline.inferir(acoes_dir, estado, modo="local", manifesto=MANIFESTO_REAL, agora=agora, modelo_mistral="mistral-large")
    assert visto == {"chave": "k", "modelo": "mistral-large"}


def test_ci_nao_le_a_chave_da_mistral(
    acoes_dir: Path, estado: Path, agora: datetime, monkeypatch: pytest.MonkeyPatch
):
    def proibido(*a, **k):
        raise AssertionError("modo ci não deve ler a chave da Mistral")

    monkeypatch.setattr(config_mod, "obter_chave_mistral", proibido)
    monkeypatch.setattr(llamacpp_mod, "ClassificadorLlamaCpp", lambda m, *, origem, baixar: ProvedorLocal())
    rel = pipeline.inferir(acoes_dir, estado, modo="ci", manifesto=MANIFESTO_REAL, agora=agora)
    assert rel.inferidas_agora == {"modelo-local": {"grande_area": 1, "area_tematica": 1}}


# ------------------------------------------------------------------ US4: confiança, limite, código de saída


def test_indefinido_e_confianca_baixa_persistem_negativos_e_nao_sao_reenviados(
    acoes_dir: Path, estado: Path, agora: datetime
):
    prov = Provedor(roteiro=[_resposta(ga="INDEFINIDO", cga=0.95, at="Educação", cat=0.4)])
    rel = _inferir(acoes_dir, estado, prov, agora)
    reg = {r.acao_id: r for r in ler_arquivo(estado).registros}["1004"]
    assert reg.grande_area.status == "negativo" and reg.area_tematica.status == "negativo"
    assert GA_INF not in _acao(acoes_dir, "1004") and AT_INF not in _acao(acoes_dir, "1004")
    assert rel.negativas_agora == {"ci-modelo-aberto": {"grande_area": 1, "area_tematica": 1}}
    assert rel.inferidas_agora == {} and rel.codigo_saida == 0  # resposta válida: não é falha total
    segunda = Provedor()
    rel2 = _inferir(acoes_dir, estado, segunda, agora)
    assert segunda.vistos == [] and rel2.candidatas == 0 and rel2.codigo_saida == 0


def test_confianca_minima_configuravel(acoes_dir: Path, estado: Path, agora: datetime):
    _inferir(acoes_dir, estado, Provedor(roteiro=[_resposta(cga=0.7, cat=0.7)]), agora, min_conf=0.8)
    reg = {r.acao_id: r for r in ler_arquivo(estado).registros}["1004"]
    assert reg.grande_area.motivo == "confianca_baixa" and reg.area_tematica.motivo == "confianca_baixa"


def test_limite_conta_acoes_tentadas_inclusive_erros(acoes_dir: Path, estado: Path, agora: datetime):
    for i in ("1010", "1011", "1012"):
        _nova_acao(acoes_dir, i)
    prov = Provedor(roteiro=[ErroResposta("a"), _resposta(), ErroResposta("b"), _resposta()])
    rel = _inferir(acoes_dir, estado, prov, agora, limite=2)
    assert len(prov.vistos) == 2 and rel.tentadas == 2 and rel.erros == 1
    assert rel.candidatas == 4 and prov.encerrado == 1
    assert rel.codigo_saida == 0  # ≥1 resposta válida


def test_orcamento_esgotado_com_resposta_valida_e_sucesso(acoes_dir: Path, estado: Path, agora: datetime):
    _nova_acao(acoes_dir, "1010")
    t = {"v": 0.0}

    class P(Provedor):
        def classificar(self, titulo, resumo, campos):
            t["v"] += 100.0
            return super().classificar(titulo, resumo, campos)

    prov = P()
    cadeia = Cadeia([prov], relogio=lambda: t["v"])
    rel = pipeline.inferir(
        acoes_dir, estado, modo="ci", cadeia=cadeia, agora=agora, orcamento_segundos=50
    )
    assert len(prov.vistos) == 1 and rel.tentadas == 1 and rel.codigo_saida == 0 and prov.encerrado == 1


def test_falha_total_todas_as_respostas_invalidas_codigo_4(acoes_dir: Path, estado: Path, agora: datetime):
    prov = Provedor(roteiro=[ErroResposta("ruim")])
    rel = _inferir(acoes_dir, estado, prov, agora)
    assert rel.candidatas == 1 and rel.erros == 1 and rel.codigo_saida == 4


def test_falha_total_provedor_indisponivel_codigo_4(acoes_dir: Path, estado: Path, agora: datetime):
    rel = _inferir(acoes_dir, estado, Provedor(erro_iniciar=ErroIndisponivel("sem modelo")), agora)
    assert rel.candidatas == 1 and rel.codigo_saida == 4


def test_zero_candidatas_codigo_0(tmp_path: Path, estado: Path, agora: datetime):
    acoes = tmp_path / "acoes"
    shutil.copytree(FIXTURES / "acoes_sem_candidatas", acoes)
    assert _inferir(acoes, estado, Provedor(), agora).codigo_saida == 0


def test_relatorio_traz_contagens_da_us4(acoes_dir: Path, estado: Path, agora: datetime):
    rel = _inferir(acoes_dir, estado, Provedor(), agora)
    dados = rel.model_dump(mode="json")
    for chave in ("inferidas_agora", "negativas_agora", "tentadas", "erros", "codigo_saida"):
        assert chave in dados


def _reg_positivo(agora: datetime, cat: str, campo_ga: bool = True) -> InferenciaCampo:
    return InferenciaCampo(
        status="positivo", categoria=cat, motivo=None, origem="ci-modelo-aberto", modelo="m",
        data=agora, confianca=0.9, ref_commit=None,
    )


def test_reinferir_forcar_substitui_e_atualiza_hash_e_acao(acoes_dir: Path, estado: Path, agora: datetime):
    antes = {r.acao_id: r for r in ler_arquivo(estado).registros}["1003"]
    prov = Provedor(roteiro=[_resposta(ga="Engenharias", at="Cultura")])
    rel = _inferir(acoes_dir, estado, prov, agora, reinferir=["1003"], forcar=True)
    novo = {r.acao_id: r for r in ler_arquivo(estado).registros}["1003"]
    acao = _acao(acoes_dir, "1003")
    assert novo.grande_area.categoria == "Engenharias" and novo.area_tematica.categoria == "Cultura"
    assert novo.hash_conteudo == hash_conteudo(acao["Título ação"], acao["Resumo"]) != antes.hash_conteudo
    assert acao[GA_INF] == "Engenharias" and acao[AT_INF] == "Cultura"
    assert len(prov.vistos) == 1 and rel.candidatas == 1 and "1003" in rel.hash_divergente


def test_reinferir_sem_forcar_nao_substitui(acoes_dir: Path, estado: Path, agora: datetime):
    antes = estado.read_bytes()
    prov = Provedor()
    _inferir(acoes_dir, estado, prov, agora, reinferir=["1003"], forcar=False)
    assert estado.read_bytes() == antes and prov.vistos == []


def test_reinferir_erro_mantem_registro_antigo_inteiro_inclusive_hash(
    acoes_dir: Path, estado: Path, agora: datetime
):
    antes = estado.read_bytes()
    rel = _inferir(
        acoes_dir, estado, Provedor(roteiro=[ErroResposta("ruim")]), agora, reinferir=["1003"], forcar=True
    )
    assert estado.read_bytes() == antes and rel.erros == 1 and rel.codigo_saida == 4


def test_reinferir_campo_restringe_e_positivo_vira_negativo_limpa_a_acao(
    acoes_dir: Path, estado: Path, agora: datetime
):
    pipeline.reaplicar(acoes_dir, estado)
    assert _acao(acoes_dir, "1006")[GA_INF]
    prov = Provedor(roteiro=[_resposta(ga="INDEFINIDO", cga=0.9)])
    _inferir(acoes_dir, estado, prov, agora, reinferir=["1006"], campos=["grande_area"], forcar=True)
    assert prov.vistos[0][1] == frozenset({"grande_area"})
    reg = {r.acao_id: r for r in ler_arquivo(estado).registros}["1006"]
    assert reg.grande_area.status == "negativo" and reg.area_tematica.categoria == "Cultura"
    a = _acao(acoes_dir, "1006")
    assert GA_INF not in a and a[AT_INF] == "Cultura"


def test_reinferir_id_inexistente_avisa(acoes_dir: Path, estado: Path, agora: datetime, caplog):
    caplog.set_level(logging.WARNING, logger="src_etl.categorias")
    prov = Provedor()
    _inferir(acoes_dir, estado, prov, agora, reinferir=["777777"], forcar=True)
    assert prov.vistos == [] and any("777777" in r.message for r in caplog.records)
