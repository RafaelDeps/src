"""Seed histórico: lê inferências antigas do git local (sem rede) e cria o arquivo."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from src_etl.categorias.extract import ler_arquivo, ler_historico_git
from src_etl.categorias.models import ArquivoCategorias, ErroGit
from src_etl.categorias.pipeline import seed_historico
from src_etl.categorias.transform import hash_conteudo, mesclar_seed

from .conftest import FIXTURES

GA = "Grande área conhecimento"
AT = "Área temática principal"


def _git(repo: Path, *args: str, data: str = "2026-08-30T11:55:11+00:00") -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_AUTHOR_DATE": data, "GIT_COMMITTER_DATE": data,
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    out = subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _acao(i: str, titulo: str, resumo: str, **extra: str) -> dict[str, str]:
    base = {
        "acao_id": i, "Processo nº": f"P-{i}", "Título ação": titulo, "Resumo": resumo,
        GA: "", AT: "",
    }
    return {**base, **extra}


def _commit(repo: Path, acoes: list[dict[str, str]], data: str) -> str:
    pasta = repo / "docs" / "api" / "acoes"
    pasta.mkdir(parents=True, exist_ok=True)
    for f in pasta.glob("*.json"):
        f.unlink()
    (pasta / "index.json").write_text(json.dumps([{"acao_id": a["acao_id"]} for a in acoes]))
    for a in acoes:
        (pasta / f"{a['acao_id']}.json").write_text(json.dumps(a, ensure_ascii=False))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c", data=data)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    return r


@pytest.fixture
def c1(repo: Path) -> str:
    return _commit(
        repo,
        [
            _acao("10", "Titulo 10", "Resumo 10", **{f"{GA} (inferida)": "Engenharias",
                                                    f"{AT} (inferida)": "Cultura"}),
            _acao("11", "Titulo 11", "Resumo 11", **{f"{GA} (inferida)": "Ciências Humanas"}),
            _acao("12", "Titulo 12", "Resumo 12", **{f"{GA} (inferida)": "Astrologia"}),  # inválida
            _acao("13", "Titulo 13", "Resumo 13", **{GA: "Outros",
                                                    f"{GA} (inferida)": "Engenharias"}),  # SRC preenchido
            _acao("14", "Titulo 14", "Resumo 14"),  # sem inferência
        ],
        "2026-08-30T11:55:11+00:00",
    )


def test_ler_historico_le_acoes_e_ignora_index(repo: Path, c1: str):
    [commit] = ler_historico_git([c1], repo=repo)
    assert commit.ref == c1[:8]
    assert commit.data.isoformat() == "2026-08-30T11:55:11+00:00"
    assert sorted(a.acao_id for a in commit.acoes) == ["10", "11", "12", "13", "14"]
    a10 = next(a for a in commit.acoes if a.acao_id == "10")
    assert a10.inferida == {"grande_area": "Engenharias", "area_tematica": "Cultura"}
    assert a10.titulo == "Titulo 10" and a10.processo == "P-10"


def test_commit_inexistente_levanta_erro_git(repo: Path, c1: str):
    with pytest.raises(ErroGit):
        ler_historico_git(["deadbeef"], repo=repo)


def test_fora_de_repositorio_git_levanta_erro_git(tmp_path: Path):
    with pytest.raises(ErroGit):
        ler_historico_git(["HEAD"], repo=tmp_path)


def test_mesclar_so_categorias_validas(repo: Path, c1: str):
    res = mesclar_seed(ArquivoCategorias(versao_schema=1, registros=[]), ler_historico_git([c1], repo=repo))
    assert [r.acao_id for r in res.arquivo.registros] == ["10", "11"]
    assert res.acoes == 2 and res.campos == {"grande_area": 2, "area_tematica": 1}
    assert res.invalidas == 1 and res.conflitos == 0 and res.ignoradas_src == 1
    r10 = res.arquivo.registros[0]
    ga = r10.grande_area
    assert ga is not None
    assert (ga.status, ga.origem, ga.modelo, ga.confianca) == ("positivo", "histórica", None, None)
    assert ga.ref_commit == c1[:8] and ga.data.isoformat() == "2026-08-30T11:55:11+00:00"
    assert r10.hash_conteudo == hash_conteudo("Titulo 10", "Resumo 10")


def test_dry_run_nao_grava(repo: Path, c1: str, tmp_path: Path):
    alvo = tmp_path / "estado" / "c.json"
    res = seed_historico([c1], escrever=False, arquivo=alvo, repo=repo)
    assert res.acoes == 2 and not alvo.exists()


def test_escrever_e_segunda_execucao_identica(repo: Path, c1: str, tmp_path: Path):
    alvo = tmp_path / "estado" / "c.json"
    seed_historico([c1], escrever=True, arquivo=alvo, repo=repo)
    primeiro = alvo.read_bytes()
    assert ler_arquivo(alvo).registros[0].acao_id == "10"
    res2 = seed_historico([c1], escrever=True, arquivo=alvo, repo=repo)
    assert alvo.read_bytes() == primeiro
    assert res2.campos_novos == 0 and res2.conflitos == 0


def test_precedencia_hash_e_conflitos(repo: Path, c1: str, tmp_path: Path):
    c2 = _commit(
        repo,
        [
            _acao("10", "Titulo 10 novo", "Resumo 10 novo",
                  **{f"{GA} (inferida)": "Ciências Exatas e da Terra",   # conflito com c1
                     f"{AT} (inferida)": "Cultura"}),                     # igual
            _acao("11", "Titulo 11 novo", "Resumo 11 novo",
                  **{f"{GA} (inferida)": "Ciências Humanas",
                     f"{AT} (inferida)": "Educação"}),                    # acrescenta AT
            _acao("20", "Titulo 20", "Resumo 20", **{f"{AT} (inferida)": "Saúde"}),
        ],
        "2026-09-15T00:00:00+00:00",
    )
    # c1 tem precedência (vem primeiro): c2 só acrescenta campos ausentes
    res = mesclar_seed(
        ArquivoCategorias(versao_schema=1, registros=[]), ler_historico_git([c1, c2], repo=repo)
    )
    por_id = {r.acao_id: r for r in res.arquivo.registros}
    assert sorted(por_id) == ["10", "11", "20"]
    assert por_id["10"].grande_area.categoria == "Engenharias"  # type: ignore[union-attr]
    assert por_id["10"].hash_conteudo == hash_conteudo("Titulo 10", "Resumo 10")
    assert por_id["11"].area_tematica.categoria == "Educação"  # type: ignore[union-attr]
    assert por_id["11"].area_tematica.ref_commit == c2[:8]  # type: ignore[union-attr]
    assert por_id["11"].hash_conteudo == hash_conteudo("Titulo 11", "Resumo 11")  # hash de c1
    assert por_id["20"].hash_conteudo == hash_conteudo("Titulo 20", "Resumo 20")
    assert res.conflitos == 1
    # ordem inversa: c2 vence e define o hash
    inv = mesclar_seed(
        ArquivoCategorias(versao_schema=1, registros=[]), ler_historico_git([c2, c1], repo=repo)
    )
    r10 = {r.acao_id: r for r in inv.arquivo.registros}["10"]
    assert r10.grande_area.categoria == "Ciências Exatas e da Terra"  # type: ignore[union-attr]
    assert r10.hash_conteudo == hash_conteudo("Titulo 10 novo", "Resumo 10 novo")


def test_nao_altera_registro_existente(repo: Path, c1: str):
    existente = ler_arquivo(FIXTURES / "estado.json")
    # 1001 do fixture não existe no repo sintético: usa o id 10 com registro modelo-aberto
    reg = existente.registros[0].model_copy(
        update={"acao_id": "10", "processo": "P-10", "area_tematica": None,
                "hash_conteudo": "sha256:" + "a" * 64}
    )
    arq = ArquivoCategorias(versao_schema=1, registros=[reg])
    res = mesclar_seed(arq, ler_historico_git([c1], repo=repo))
    novo = {r.acao_id: r for r in res.arquivo.registros}["10"]
    assert novo.grande_area == reg.grande_area  # não substituído
    assert novo.area_tematica is not None and novo.area_tematica.origem == "histórica"
    assert novo.hash_conteudo == "sha256:" + "a" * 64  # hash intacto
    assert res.conflitos == 0  # GA histórica igual à existente
