"""Asserções de texto sobre .github/workflows/atualizar.yml (sem depender de YAML)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "atualizar.yml"


@pytest.fixture(scope="module")
def texto() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _passo(texto: str, nome: str) -> str:
    """Bloco de um passo (de ``- name: <nome>`` até o próximo ``- name:``/``- uses:``)."""
    inicio = texto.index(f"- name: {nome}")
    resto = texto[inicio + 1:]
    fim = re.search(r"\n      - (name|uses):", resto)
    return texto[inicio: inicio + 1 + (fim.start() if fim else len(resto))]


def test_sem_mistral_key(texto: str):
    assert "MISTRAL_KEY" not in texto


def test_passo_reaplicar(texto: str):
    assert "src-etl-categorias reaplicar --acoes data/serra" in _passo(texto, "Reaplicar categorias persistidas")


def test_ci_nao_faz_inferencia(texto: str):
    """FR-009 (decisão de 2026-12-09): o CI só reaplica; nenhuma inferência no runner."""
    sem_comentarios = "\n".join(l for l in texto.splitlines() if not l.lstrip().startswith("#"))
    for proibido in ("src-etl-enrich", "categorias inferir", "categorias reinferir",
                     "actions/cache", "modelo-aberto", "llama", "--modo ci"):
        assert proibido not in sem_comentarios, proibido


def test_ordem_dos_passos(texto: str):
    ordem = [
        "Raspar ações públicas",
        "Reaplicar categorias persistidas",
        "Raspar participações",
        "Consolidar",
        "Exportar API JSON",
        "Validar arquivo de categorias",
        "Commit + push",
    ]
    posicoes = [texto.index(f"- name: {n}") for n in ordem]
    assert posicoes == sorted(posicoes)


def test_commit_nao_inclui_arquivo_de_categorias(texto: str):
    """O CI nunca escreve o arquivo de categorias; quem o atualiza é o fluxo local."""
    assert re.search(r"git add docs/api docs/llms\.txt\n", texto)
    assert "estado/categorias_inferidas.json" not in texto.split("git add", 1)[1].split("\n", 1)[0]
    assert "[skip ci]" in texto


def test_csv_do_horizon_baixado_antes_do_export_e_nao_bloqueante(texto: str):
    p = _passo(texto, "Baixar produção acadêmica (CSV do Horizon)")
    assert "ifesserra-lab/horizon_etl/main/output/por_coordenador.csv" in p
    assert "curl -fsSL" in p and "::warning" in p
    # mesmo caminho em que agregar_forproex procura o arquivo
    forproex = (WORKFLOW.parents[2] / "src/src_etl/dashboard/forproex.py").read_text("utf-8")
    assert "destino=../horizon/horizon_etl/output" in p
    assert "../horizon/horizon_etl/output/por_coordenador.csv" in forproex
    assert texto.index("Baixar produção acadêmica") < texto.index("- name: Exportar API JSON")


def test_concorrencia_mantida(texto: str):
    assert "group: atualizar-dados" in texto
    assert "cancel-in-progress: false" in texto


def test_passo_validar_categorias_bloqueante_entre_exportar_e_commit(texto: str):
    p = _passo(texto, "Validar arquivo de categorias")
    assert "src-etl-categorias validar" in p
    assert "continue-on-error" not in p and "if:" not in p
    assert texto.index("- name: Exportar API JSON") < texto.index("- name: Validar arquivo de categorias")
    assert texto.index("- name: Validar arquivo de categorias") < texto.index("- name: Commit + push")


# ------------------------------------------------------------------ linhas de comando reais x parser da CLI

import shlex  # noqa: E402

from src_etl.categorias import cli  # noqa: E402

SCRIPT_SH = Path(__file__).resolve().parents[2] / "scripts" / "atualizar.sh"
_CMD = re.compile(
    r"(?:(?<=\$VENV/)|^[ \t]*(?:run:[ \t]*)?)src-etl-(?P<nome>categorias|enrich)\"?(?P<resto>(?:[^\n\\|>]|\\\n)*)",
    re.M,
)


def _comandos(texto: str) -> list[list[str]]:
    """Argumentos de cada invocação ``src-etl-categorias``/``src-etl-enrich`` (sem redirecionamentos)."""
    saida: list[list[str]] = []
    for m in _CMD.finditer(texto):
        resto = m.group("resto").replace("\\\n", " ")
        args = shlex.split(resto)
        saida.append((["inferir"] if m.group("nome") == "enrich" else []) + args)
    return saida


@pytest.mark.parametrize("arquivo", [WORKFLOW, SCRIPT_SH], ids=["workflow", "atualizar.sh"])
def test_linhas_de_comando_reais_sao_aceitas_pelo_parser_da_cli(arquivo: Path):
    linhas = [
        l for l in arquivo.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("#")
    ]
    comandos = _comandos("\n".join(linhas))
    assert comandos, "nenhuma chamada src-etl-categorias/src-etl-enrich encontrada"
    parser = cli._parser()
    for args in comandos:
        parser.parse_args(args)  # uso inválido levantaria SystemExit(2)


def test_comando_inferir_do_atualizar_sh():
    args = next(c for c in _comandos(SCRIPT_SH.read_text(encoding="utf-8")) if c[0] == "inferir")
    ns = cli._parser().parse_args(args)
    assert ns.modo == "local" and ns.min_conf == 0.6
