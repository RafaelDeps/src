"""Asserções de texto e ``bash -n`` sobre scripts/atualizar.sh (contracts/fluxo-pipeline.md §Local)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "atualizar.sh"


@pytest.fixture(scope="module")
def texto() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _pos(texto: str, trecho: str) -> int:
    i = texto.find(trecho)
    assert i >= 0, f"trecho ausente: {trecho!r}"
    return i


def test_sintaxe_bash_valida():
    r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_etapa_de_inferencia_modo_local_substitui_a_antiga(texto: str):
    assert "src-etl-enrich" in texto and "--modo local" in texto and "--min-conf 0.6" in texto
    assert 'falha "src-etl-enrich"' not in texto  # a etapa antiga abortava sempre
    assert "IA/Mistral" not in texto
    assert re.search(r'"\$VENV/src-etl-enrich" --acoes data/serra --modo local --min-conf 0\.6 >>"\$LOG" 2>&1 \|\| rc=\$\?', texto)


def test_tratamento_do_codigo_de_saida(texto: str):
    assert "rc=0" in texto
    assert 'case "$rc" in' in texto
    assert re.search(r"^\s*0\) ;;", texto, re.M)
    assert re.search(r"^\s*4\) log \"AVISO ALTO", texto, re.M)
    assert re.search(r'^\s*\*\) falha "src-etl-enrich \(código \$rc\)" ;;', texto, re.M)
    assert "esac" in texto


def test_inferencia_depois_das_participacoes_e_antes_de_consolidar(texto: str):
    ordem = [
        '"$VENV/src-etl-categorias" reaplicar', '"$VENV/src-etl-part"', '"$VENV/src-etl-enrich"',
        '"$VENV/src-etl-consolidate"', '"$VENV/src-etl-vinculadas"', '"$VENV/src-etl-export" \\',
        '"$VENV/src-etl-categorias" validar',
    ]
    posicoes = [_pos(texto, t) for t in ordem]
    assert posicoes == sorted(posicoes)


def test_validar_bloqueante(texto: str):
    assert '"$VENV/src-etl-categorias" validar >>"$LOG" 2>&1 || falha "categorias inválidas"' in texto


def test_numeracao_dos_logs_e_consecutiva(texto: str):
    nums = [(int(a), int(b)) for a, b in re.findall(r'log "(\d)/(\d) ', texto)]
    assert [a for a, _ in nums] == list(range(1, len(nums) + 1))
    assert {b for _, b in nums} == {len(nums)}


def test_git_add_inclui_arquivo_de_categorias(texto: str):
    assert re.search(r"git add docs/api docs/llms\.txt estado/categorias_inferidas\.json", texto)


def test_divergencia_com_origin_main_antes_do_commit(texto: str):
    fetch = _pos(texto, 'git fetch -q origin main >>"$LOG" 2>&1 || falha "git fetch"')
    anc = _pos(texto, "git merge-base --is-ancestor origin/main HEAD")
    assert "divergente de origin/main" in texto and "git pull --rebase" in texto
    commit = _pos(texto, "git commit -q")
    assert _pos(texto, "git add docs/api") < fetch < anc < commit


def test_variaveis_de_controle_preservadas(texto: str):
    assert "SRC_NO_PUSH" in texto and "SRC_SKIP_SCRAPE" in texto
    # SRC_NO_PUSH sai antes de qualquer fetch/commit/push
    assert _pos(texto, "SRC_NO_PUSH") < _pos(texto, "git fetch")


def test_sem_mistral_key_no_script(texto: str):
    assert "MISTRAL_KEY" not in texto
