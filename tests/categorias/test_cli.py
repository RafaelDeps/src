"""Esqueleto da CLI: opções comuns e mapeamento de exceções para códigos de saída."""

from __future__ import annotations

import argparse
import json
import logging
import shutil
from pathlib import Path

import pytest

from src_etl.categorias import cli
from src_etl.categorias.models import AcoesIlegiveis, ArquivoCategoriasInvalido


@pytest.fixture
def sub(monkeypatch: pytest.MonkeyPatch):
    """Registra um subcomando de teste que guarda os argumentos recebidos."""
    visto: dict[str, argparse.Namespace] = {}
    comportamento: dict[str, BaseException | int] = {"saida": 0}

    def executar(args: argparse.Namespace) -> int:
        visto["args"] = args
        saida = comportamento["saida"]
        if isinstance(saida, BaseException):
            raise saida
        return saida

    monkeypatch.setattr(cli, "_SUBCOMANDOS", dict(cli._SUBCOMANDOS))
    cli.registrar("teste", "subcomando de teste", None, executar)
    return visto, comportamento


def test_opcoes_comuns_aceitas(sub, tmp_path: Path):
    visto, _ = sub
    codigo = cli.main([
        "teste", "--acoes", str(tmp_path), "--arquivo", str(tmp_path / "a.json"),
        "--relatorio", str(tmp_path / "r.json"), "--github-summary", "-v",
    ])
    assert codigo == 0
    a = visto["args"]
    assert a.acoes == tmp_path and a.arquivo == tmp_path / "a.json"
    assert a.relatorio == tmp_path / "r.json"
    assert a.github_summary is True and a.verbose is True


def test_padroes(sub):
    visto, _ = sub
    assert cli.main(["teste"]) == 0
    a = visto["args"]
    assert a.acoes == Path("data/serra")
    assert a.arquivo == Path("estado/categorias_inferidas.json")
    assert a.relatorio == Path("data/categorias_relatorio.json")
    assert a.github_summary is False and a.verbose is False


def test_verbose_antes_do_subcomando(sub):
    visto, _ = sub
    assert cli.main(["-v", "teste"]) == 0
    assert visto["args"].verbose is True


def test_verbose_ativa_debug(sub):
    cli.main(["-v", "teste"])
    assert logging.getLogger("src_etl.categorias").level == logging.DEBUG
    cli.main(["teste"])
    assert logging.getLogger("src_etl.categorias").level == logging.INFO


def test_subcomando_inexistente_retorna_2(sub, capsys: pytest.CaptureFixture[str]):
    assert cli.main(["nao-existe"]) == 2
    assert capsys.readouterr().err


def test_sem_subcomando_retorna_2(sub):
    assert cli.main([]) == 2


def test_opcao_invalida_retorna_2(sub):
    assert cli.main(["teste", "--nao-existe"]) == 2


def test_arquivo_invalido_vira_3(sub, capsys: pytest.CaptureFixture[str]):
    _, comp = sub
    comp["saida"] = ArquivoCategoriasInvalido("JSON inválido em x.json")
    assert cli.main(["teste"]) == 3
    err = capsys.readouterr().err
    assert "JSON inválido em x.json" in err and "[src_etl.categorias]" in err


def test_acoes_ilegiveis_vira_3(sub):
    _, comp = sub
    comp["saida"] = AcoesIlegiveis("acao_1.json ilegível")
    assert cli.main(["teste"]) == 3


def test_excecao_inesperada_vira_1(sub, capsys: pytest.CaptureFixture[str]):
    _, comp = sub
    comp["saida"] = RuntimeError("bug")
    assert cli.main(["teste"]) == 1
    assert "bug" in capsys.readouterr().err


def test_codigo_do_subcomando_propagado(sub):
    _, comp = sub
    comp["saida"] = 4
    assert cli.main(["teste"]) == 4


def test_arquivo_nao_tocado_em_erro(sub, tmp_path: Path):
    _, comp = sub
    alvo = tmp_path / "a.json"
    alvo.write_text("{quebrado", encoding="utf-8")
    comp["saida"] = ArquivoCategoriasInvalido("x")
    assert cli.main(["teste", "--arquivo", str(alvo)]) == 3
    assert alvo.read_text(encoding="utf-8") == "{quebrado"


# ------------------------------------------------- subcomandos do US1 (T041)

from .conftest import FIXTURES  # noqa: E402


@pytest.fixture
def estado(tmp_path: Path) -> Path:
    destino = tmp_path / "estado" / "c.json"
    destino.parent.mkdir()
    shutil.copy(FIXTURES / "estado.json", destino)
    return destino


def _comum(acoes_dir: Path, estado: Path, tmp_path: Path) -> list[str]:
    return ["--acoes", str(acoes_dir), "--arquivo", str(estado),
            "--relatorio", str(tmp_path / "rel.json")]


def test_reaplicar_stdout_e_codigo(acoes_dir, estado, tmp_path, capsys):
    assert cli.main(["reaplicar", *_comum(acoes_dir, estado, tmp_path)]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out[-1] == "reaplicadas: grande_área=2 área_temática=1 | divergências=2 | inválidas=1"
    assert (tmp_path / "rel.json").exists()


def test_reaplicar_arquivo_ausente_zero(acoes_dir, tmp_path):
    assert cli.main(["reaplicar", "--acoes", str(acoes_dir),
                     "--arquivo", str(tmp_path / "nao.json"),
                     "--relatorio", str(tmp_path / "rel.json")]) == 0


def test_reaplicar_arquivo_corrompido_3(acoes_dir, tmp_path):
    ruim = tmp_path / "ruim.json"
    ruim.write_text("{x", encoding="utf-8")
    assert cli.main(["reaplicar", "--acoes", str(acoes_dir), "--arquivo", str(ruim),
                     "--relatorio", str(tmp_path / "rel.json")]) == 3
    assert ruim.read_text("utf-8") == "{x"


def test_candidatas_stdout(acoes_dir, estado, tmp_path, capsys):
    assert cli.main(["candidatas", *_comum(acoes_dir, estado, tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == (
        "candidatas=1 (grande_área=1, área_temática=1, sem_texto=1)"
    )


def test_candidatas_listar_sem_titulo_nem_resumo(acoes_dir, estado, tmp_path, capsys):
    assert cli.main(["candidatas", "--listar", *_comum(acoes_dir, estado, tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "1004 grande_area,area_tematica" in out
    assert "memória oral" not in out and "histórias" not in out


def test_candidatas_github_output(acoes_dir, estado, tmp_path, monkeypatch):
    saida = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(saida))
    assert cli.main(["candidatas", "--github-output", *_comum(acoes_dir, estado, tmp_path)]) == 0
    assert saida.read_text("utf-8") == "candidatas=1\n"


def test_relatorio_json(acoes_dir, estado, tmp_path, capsys):
    assert cli.main(["relatorio", "--json", *_comum(acoes_dir, estado, tmp_path)]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["hash_divergente"] == ["1003"] and d["processo_divergente"] == ["1002"]


def test_relatorio_texto(acoes_dir, estado, tmp_path, capsys):
    assert cli.main(["relatorio", *_comum(acoes_dir, estado, tmp_path)]) == 0
    assert "hash_divergente" in capsys.readouterr().out


def test_seed_historico_commit_inexistente_5(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # fora de qualquer repositório git
    assert cli.main(["seed-historico", "--commit", "deadbeef",
                     "--arquivo", str(tmp_path / "c.json")]) == 5
    assert not (tmp_path / "c.json").exists()


def test_seed_historico_dry_run_e_escrever(tmp_path, monkeypatch, capsys):
    from .test_seed import _acao, _commit, _git, GA

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    c = _commit(repo, [_acao("10", "T", "R", **{f"{GA} (inferida)": "Engenharias"})],
                "2026-08-30T11:55:11+00:00")
    monkeypatch.chdir(repo)
    alvo = tmp_path / "estado" / "c.json"
    assert cli.main(["seed-historico", "--commit", c, "--arquivo", str(alvo)]) == 0
    linha = capsys.readouterr().out.strip()
    assert "ações=1" in linha and "grande_área=1" in linha and "dry-run" in linha
    assert not alvo.exists()
    assert cli.main(["seed-historico", "--commit", c, "--escrever", "--arquivo", str(alvo)]) == 0
    assert alvo.exists() and "gravado" in capsys.readouterr().out
    primeiro = alvo.read_bytes()
    assert cli.main(["seed-historico", "--commit", c, "--escrever", "--arquivo", str(alvo)]) == 0
    assert alvo.read_bytes() == primeiro


def test_seed_historico_padrao_6240c302():
    p = cli._parser()
    args = p.parse_args(["seed-historico"])
    assert args.commit is None or args.commit == ["6240c302"]
    assert cli.COMMITS_SEED_PADRAO == ["6240c302"]


# ------------------------------------------------- inferir, src-etl-enrich e modelo (US2)

import hashlib  # noqa: E402
import os  # noqa: E402

from src_etl.categorias import pipeline  # noqa: E402
from src_etl.categorias.config import MANIFESTO_PADRAO  # noqa: E402
from src_etl.categorias.inferencia import modelo as modelo_mod  # noqa: E402
from src_etl.categorias.inferencia.base import ErroIndisponivel  # noqa: E402
from src_etl.categorias.models import RelatorioExecucao  # noqa: E402



def _rel(**kw) -> RelatorioExecucao:
    from datetime import datetime, timezone

    return RelatorioExecucao(quando=datetime(2026, 12, 13, tzinfo=timezone.utc), fonte="x", **kw)


@pytest.fixture
def capturar_inferir(monkeypatch: pytest.MonkeyPatch):
    chamadas: list[dict] = []

    def falso(acoes, arquivo, **kw):
        chamadas.append({"acoes": acoes, "arquivo": arquivo, **kw})
        return _rel(
            candidatas=3, tentadas=2, erros=1,
            inferidas_agora={"ci-modelo-aberto": {"grande_area": 2, "area_tematica": 1}},
            negativas_agora={"ci-modelo-aberto": {"area_tematica": 1}},
        )

    monkeypatch.setattr(pipeline, "inferir", falso)
    return chamadas


def test_inferir_padroes_e_linha_de_resumo(capturar_inferir, capsys: pytest.CaptureFixture[str]):
    assert cli.main(["inferir"]) == 0
    c = capturar_inferir[0]
    assert c["acoes"] == Path("data/serra") and c["arquivo"] == Path("estado/categorias_inferidas.json")
    assert c["min_conf"] == 0.6 and c["manifesto"] == MANIFESTO_PADRAO
    assert c["baixar_modelo"] is True and c["modo"] in ("ci", "local")
    assert capsys.readouterr().out.strip() == (
        "inferidas: grande_área=2 área_temática=1 | negativas=1 | erros=1 | tentadas=2/3 | origem=ci-modelo-aberto"
    )


def test_inferir_opcoes(capturar_inferir, tmp_path: Path):
    m = tmp_path / "m.json"
    assert cli.main([
        "inferir", "--modo", "local", "--min-conf", "0.75", "--manifesto", str(m),
        "--sem-baixar-modelo", "--acoes", str(tmp_path),
    ]) == 0
    c = capturar_inferir[0]
    assert (c["modo"], c["min_conf"], c["manifesto"], c["baixar_modelo"]) == ("local", 0.75, m, False)
    assert c["acoes"] == tmp_path


@pytest.mark.parametrize("env,esperado", [("true", "ci"), (None, "local"), ("false", "local")])
def test_modo_auto_resolve_por_github_actions(
    capturar_inferir, monkeypatch: pytest.MonkeyPatch, env: str | None, esperado: str
):
    if env is None:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    else:
        monkeypatch.setenv("GITHUB_ACTIONS", env)
    assert cli.main(["inferir", "--modo", "auto"]) == 0
    assert capturar_inferir[0]["modo"] == esperado


def test_modo_explicito_prevalece_sobre_ambiente(capturar_inferir, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    cli.main(["inferir", "--modo", "local"])
    assert capturar_inferir[0]["modo"] == "local"


def test_modo_invalido_retorna_2(capturar_inferir):
    assert cli.main(["inferir", "--modo", "xyz"]) == 2


def test_enrich_e_alias_de_inferir(capturar_inferir, tmp_path: Path):
    assert cli.main_enrich(["--acoes", str(tmp_path), "--modo", "ci", "--min-conf", "0.6"]) == 0
    assert capturar_inferir[0]["acoes"] == tmp_path and capturar_inferir[0]["modo"] == "ci"


def test_inferir_sem_candidatas_retorna_0_sem_baixar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    # quickstart Cenário 5: 0 candidatas não carrega manifesto nem baixa nada
    def proibido(*a, **k):
        raise AssertionError("não deveria baixar o modelo")

    monkeypatch.setattr(modelo_mod, "garantir", proibido)
    estado = tmp_path / "estado.json"
    estado.write_bytes((FIXTURES / "estado.json").read_bytes())
    codigo = cli.main([
        "inferir", "--modo", "ci", "--acoes", str(FIXTURES / "acoes_sem_candidatas"),
        "--arquivo", str(estado), "--manifesto", str(tmp_path / "nao-existe.json"),
        "--relatorio", str(tmp_path / "rel.json"),
    ])
    assert codigo == 0
    assert "tentadas=0/0" in capsys.readouterr().out


def test_manifesto_invalido_vira_3(tmp_path: Path):
    ruim = tmp_path / "m.json"
    ruim.write_text("{}", encoding="utf-8")
    codigo = cli.main([
        "inferir", "--modo", "ci", "--acoes", str(FIXTURES / "acoes"),
        "--arquivo", str(tmp_path / "e.json"), "--manifesto", str(ruim),
        "--relatorio", str(tmp_path / "r.json"),
    ])
    assert codigo == 3


def test_falha_de_gravacao_vira_3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def quebra(*a, **k):
        raise PermissionError("sem permissão")

    monkeypatch.setattr(pipeline, "inferir", quebra)
    assert cli.main(["inferir"]) == 3


def _manifesto_sintetico(tmp_path: Path, gguf: bytes = b"gguf", tar: bytes = b"tar") -> Path:
    h = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    caminho = tmp_path / "manifesto.json"
    caminho.write_text(json.dumps({
        "versao_manifesto": 1,
        "modelo": {
            "id_registro": "t/m@r:m.gguf", "repo": "t/m", "revisao": "r", "arquivo": "m.gguf",
            "tamanho": len(gguf), "sha256": h(gguf), "licenca": "Apache-2.0",
            "url": "https://hf.test/t/m/resolve/r/m.gguf",
        },
        "runtime": {
            "nome": "llama.cpp", "build": "b1", "arquivo": "rt.tar.gz", "tamanho": len(tar),
            "sha256": h(tar), "licenca": "MIT", "url": "https://gh.test/rel/download/b1/rt.tar.gz",
        },
    }), encoding="utf-8")
    return caminho


@pytest.fixture
def cache_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    return cache


def test_modelo_caminho_imprime_diretorio_de_cache(cache_tmp: Path, capsys: pytest.CaptureFixture[str]):
    assert cli.main(["modelo", "caminho"]) == 0
    assert capsys.readouterr().out.strip() == str(cache_tmp / "src-etl")


def test_modelo_verificar_ausente_retorna_3(cache_tmp: Path, tmp_path: Path):
    assert cli.main(["modelo", "verificar", "--manifesto", str(_manifesto_sintetico(tmp_path))]) == 3


def test_modelo_verificar_ok_e_divergente(cache_tmp: Path, tmp_path: Path):
    from src_etl.categorias.extract import ler_manifesto

    caminho = _manifesto_sintetico(tmp_path)
    c = modelo_mod.caminhos(ler_manifesto(caminho))
    c.gguf.parent.mkdir(parents=True)
    c.gguf.write_bytes(b"gguf")
    c.tarball.parent.mkdir(parents=True)
    c.tarball.write_bytes(b"tar")
    c.runtime_dir.mkdir(parents=True)
    c.servidor.write_bytes(b"#!/bin/sh\n")
    os.chmod(c.servidor, 0o755)
    assert cli.main(["modelo", "verificar", "--manifesto", str(caminho)]) == 0
    c.gguf.write_bytes(b"GGUF")
    assert cli.main(["modelo", "verificar", "--manifesto", str(caminho)]) == 3


def test_modelo_baixar_delega_a_garantir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    visto: dict = {}

    def falso(manifesto, baixar=True, **kw):
        visto.update(baixar=baixar, repo=manifesto.modelo.repo)
        return modelo_mod.caminhos(manifesto)

    monkeypatch.setattr(modelo_mod, "garantir", falso)
    assert cli.main(["modelo", "baixar", "--manifesto", str(_manifesto_sintetico(tmp_path))]) == 0
    assert visto == {"baixar": True, "repo": "t/m"}


def test_modelo_baixar_falha_vira_3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def falha(*a, **k):
        raise ErroIndisponivel("sem rede")

    monkeypatch.setattr(modelo_mod, "garantir", falha)
    assert cli.main(["modelo", "baixar", "--manifesto", str(_manifesto_sintetico(tmp_path))]) == 3


def test_modelo_exige_acao(cache_tmp: Path):
    assert cli.main(["modelo"]) == 2


# ------------------------------------------------------------------ validar (US5)


def test_validar_arquivo_valido_retorna_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    assert cli.main(["validar", "--arquivo", str(FIXTURES / "estado.json")]) == 0
    assert "categorias válidas" in capsys.readouterr().out


def test_validar_arquivo_invalido_retorna_3(tmp_path: Path):
    ruim = tmp_path / "ruim.json"
    ruim.write_text('{"versao_schema": 1, "registros": [{"acao_id": "1"}]}', encoding="utf-8")
    assert cli.main(["validar", "--arquivo", str(ruim)]) == 3
    assert ruim.read_text("utf-8").startswith('{"versao_schema"')  # nunca sobrescrito


def test_validar_com_pii_retorna_3(tmp_path: Path):
    dados = json.loads((FIXTURES / "estado.json").read_text("utf-8"))
    campo = next(r[c] for r in dados["registros"] for c in ("grande_area", "area_tematica")
                 if r[c] and r[c]["modelo"])
    campo["modelo"] = "contato fulano@exemplo.com"
    p = tmp_path / "pii.json"
    p.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert cli.main(["validar", "--arquivo", str(p)]) == 3


def test_validar_nao_chama_modelo_nem_escreve_relatorio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pipeline, "inferir", lambda *a, **k: pytest.fail("não deveria inferir"))
    rel = tmp_path / "rel.json"
    assert cli.main(["validar", "--arquivo", str(FIXTURES / "estado.json"), "--relatorio", str(rel)]) == 0
    assert not rel.exists()


# ------------------------------------------------------------------ inferir --model e --modo local (US3)


def test_inferir_model_padrao_e_mistral_small_latest(capturar_inferir):
    assert cli.main(["inferir"]) == 0
    assert capturar_inferir[0]["modelo_mistral"] == "mistral-small-latest"


def test_inferir_model_repassado_a_cadeia(capturar_inferir):
    assert cli.main(["inferir", "--model", "mistral-large-latest", "--modo", "local"]) == 0
    c = capturar_inferir[0]
    assert c["modelo_mistral"] == "mistral-large-latest" and c["modo"] == "local"


def test_enrich_aceita_model(capturar_inferir, tmp_path: Path):
    assert cli.main_enrich(["--acoes", str(tmp_path), "--model", "mistral-tiny", "--min-conf", "0.6"]) == 0
    assert capturar_inferir[0]["modelo_mistral"] == "mistral-tiny"


def test_modo_local_retorna_codigo_do_relatorio(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setattr(pipeline, "inferir", lambda *a, **k: _rel(candidatas=2, tentadas=2, codigo_saida=4))
    assert cli.main(["inferir", "--modo", "local"]) == 4


# ------------------------------------------------------------------ US4 (T103)


def test_inferir_opcoes_us4(capturar_inferir, tmp_path: Path):
    assert cli.main([
        "inferir", "--limite", "5", "--orcamento-segundos", "90.5", "--reinferir", "108", "5677",
        "--campo", "grande_area", "--forcar",
    ]) == 0
    c = capturar_inferir[0]
    assert (c["limite"], c["orcamento_segundos"], c["forcar"]) == (5, 90.5, True)
    assert list(c["reinferir"]) == ["108", "5677"] and list(c["campos"]) == ["grande_area"]


def test_inferir_us4_padroes(capturar_inferir):
    cli.main(["inferir"])
    c = capturar_inferir[0]
    assert c["limite"] is None and c["orcamento_segundos"] is None and c["forcar"] is False
    assert list(c["reinferir"]) == [] and c["campos"] is None


def test_campo_ambos_equivale_a_sem_restricao(capturar_inferir):
    cli.main(["inferir", "--reinferir", "1", "--campo", "ambos"])
    assert capturar_inferir[0]["campos"] is None


def test_campo_invalido_retorna_2(capturar_inferir):
    assert cli.main(["inferir", "--campo", "xyz"]) == 2


def test_limite_invalido_retorna_2(capturar_inferir):
    assert cli.main(["inferir", "--limite", "abc"]) == 2
    assert cli.main(["inferir", "--limite", "-1"]) == 2


def test_enrich_aceita_limite_e_orcamento(capturar_inferir):
    assert cli.main_enrich(["--limite", "25", "--orcamento-segundos", "1200"]) == 0
    assert capturar_inferir[0]["limite"] == 25 and capturar_inferir[0]["orcamento_segundos"] == 1200


def test_codigo_4_nunca_0_em_falha_total(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setattr(pipeline, "inferir", lambda *a, **k: _rel(candidatas=2, tentadas=2, erros=2, codigo_saida=4))
    assert cli.main(["inferir", "--modo", "ci"]) == 4
    assert cli.main_enrich(["--modo", "ci"]) == 4


def test_reinferir_atalho_equivale_a_inferir_com_forcar(capturar_inferir):
    assert cli.main(["reinferir", "--acao", "108", "--acao", "5677", "--campo", "area_tematica"]) == 0
    c = capturar_inferir[0]
    assert list(c["reinferir"]) == ["108", "5677"] and list(c["campos"]) == ["area_tematica"]
    assert c["forcar"] is True


def test_reinferir_exige_acao(capturar_inferir):
    assert cli.main(["reinferir"]) == 2
    assert capturar_inferir == []


def test_reinferir_repassa_demais_opcoes_do_inferir(capturar_inferir):
    cli.main(["reinferir", "--acao", "1", "--modo", "ci", "--min-conf", "0.7", "--limite", "3"])
    c = capturar_inferir[0]
    assert (c["modo"], c["min_conf"], c["limite"]) == ("ci", 0.7, 3)


def test_podar_dry_run_por_padrao(monkeypatch: pytest.MonkeyPatch, capsys):
    chamadas: list[dict] = []

    def falso(arquivo, **kw):
        chamadas.append({"arquivo": arquivo, **kw})
        return pipeline.ResultadoPoda(invalidas=[("1001", "area_tematica")], orfaos=["9999"], escrito=False)

    monkeypatch.setattr(pipeline, "podar", falso)
    assert cli.main(["podar"]) == 0
    c = chamadas[0]
    assert c["escrever"] is False and c["invalidas"] is False and c["orfaos"] is False
    assert "dry-run" in capsys.readouterr().out


def test_podar_opcoes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys):
    chamadas: list[dict] = []
    monkeypatch.setattr(
        pipeline, "podar", lambda arquivo, **kw: chamadas.append(kw) or pipeline.ResultadoPoda(escrito=True)
    )
    assert cli.main(["podar", "--invalidas", "--orfaos", "--escrever", "--acoes", str(tmp_path)]) == 0
    assert (chamadas[0]["invalidas"], chamadas[0]["orfaos"], chamadas[0]["escrever"]) == (True, True, True)
    assert chamadas[0]["acoes_dir"] == tmp_path
    assert "gravado" in capsys.readouterr().out


def test_podar_arquivo_corrompido_vira_3(tmp_path: Path):
    ruim = tmp_path / "ruim.json"
    ruim.write_text("{quebrado", encoding="utf-8")
    assert cli.main(["podar", "--invalidas", "--arquivo", str(ruim), "--acoes", str(tmp_path)]) == 3
    assert ruim.read_text("utf-8") == "{quebrado"
