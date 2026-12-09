"""Textos neutros quanto à origem das categorias inferidas (FR-023, quickstart Cenário 11)."""

from __future__ import annotations

import re
from pathlib import Path

from src_etl.dashboard import relatorio

RAIZ = Path(__file__).resolve().parents[2]
INICIO = '"Grande área e área temática"'
FIM = "# seções de participação"


def _bloco_categorias() -> str:
    texto = Path(relatorio.__file__).read_text("utf-8")
    i = texto.index(INICIO)
    return texto[i: texto.index(FIM, i)]


def test_relatorio_py_textos_de_categorias_inferidas_sao_neutros():
    bloco = _bloco_categorias()
    assert "Mistral" not in bloco
    assert not re.search(r"\b85\b", bloco)
    # o número vem do cálculo, não de um valor fixo, e a origem é neutra
    assert 'a["n_ga_inferida"]' in bloco and 'a["n_at_inferida"]' in bloco
    assert bloco.count("modelo de IA") >= 3


def test_resumo_dos_extensionistas_continua_atribuido_a_mistral():
    # fora do escopo da FR-023: esse texto não muda
    extensionistas = (RAIZ / "site" / "src" / "pages" / "extensionistas" / "[slug].astro").read_text("utf-8")
    assert "Resumo gerado por IA (Mistral)" in extensionistas


def test_painel_textos_ts_sem_mistral_nem_85_categorias():
    ts = (RAIZ / "site" / "src" / "lib" / "painelTextos.ts").read_text("utf-8")
    assert "Mistral" not in ts
    assert "85 categorias" not in ts
    assert "Grande área e área temática" in ts
