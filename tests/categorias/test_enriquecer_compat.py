"""Fachada compatível de src_etl.etl.enriquecer (plan.md §Structure Decision)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

import src_etl
from src_etl.categorias import cli, models, pipeline
from src_etl.categorias.models import RelatorioExecucao
from src_etl.etl import enriquecer


def test_constantes_e_funcoes_continuam_importaveis():
    assert enriquecer.API_URL == "https://api.mistral.ai/v1/chat/completions"
    assert enriquecer.MODELO_PADRAO == "mistral-small-latest"
    assert callable(enriquecer.carregar_chave)
    assert enriquecer.GRANDES_AREAS == models.GRANDES_AREAS and len(enriquecer.GRANDES_AREAS) == 9
    assert enriquecer.AREAS_TEMATICAS == models.AREAS_TEMATICAS and len(enriquecer.AREAS_TEMATICAS) == 8


def test_importacoes_dos_consumidores_externos():
    # dashboard/temas.py, extensionistas.py e relatorio_odt.py importam estes nomes
    from src_etl.etl.enriquecer import API_URL, MODELO_PADRAO, carregar_chave  # noqa: F401


def test_carregar_chave_mantem_comportamento_atual(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for k in ("MISTRAL_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text("# c\nMISTRAL_KEY=abc  # inline\n", encoding="utf-8")
    assert enriquecer.carregar_chave(env) == "abc"
    with pytest.raises(RuntimeError):
        enriquecer.carregar_chave(tmp_path / "nao-existe")


def test_enriquecer_acoes_exportada_no_pacote():
    assert src_etl.enriquecer_acoes is enriquecer.enriquecer_acoes
    from src_etl import etl

    assert etl.enriquecer_acoes is enriquecer.enriquecer_acoes


def test_enriquecer_acoes_delega_e_devolve_chaves_antigas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    visto: dict = {}

    def falso(acoes, arquivo, **kw):
        visto.update(acoes=acoes, arquivo=arquivo, **kw)
        return RelatorioExecucao(
            quando=datetime(2026, 12, 13, tzinfo=timezone.utc), fonte="x", total_acoes=10, candidatas=4,
            tentadas=3, erros=1,
            inferidas_agora={"ci-modelo-aberto": {"grande_area": 2, "area_tematica": 1}},
            negativas_agora={"ci-modelo-aberto": {"area_tematica": 1}},
        )

    monkeypatch.setattr(pipeline, "inferir", falso)
    mensagens: list[str] = []
    stats = enriquecer.enriquecer_acoes(tmp_path, min_conf=0.7, on_progress=mensagens.append)
    assert visto["acoes"] == tmp_path and visto["modo"] == "auto" and visto["min_conf"] == 0.7
    assert (stats["total"], stats["inferidos_ga"], stats["inferidos_at"], stats["erros"]) == (3, 2, 1, 1)
    assert stats["pulados"] == 6  # total_acoes - candidatas (ações sem trabalho)
    # chaves do relatório também presentes
    assert stats["candidatas"] == 4 and stats["tentadas"] == 3 and "inferidas_agora" in stats
    assert mensagens  # on_progress recebe ao menos o resumo


def test_cli_antigo_aponta_para_main_enrich():
    assert enriquecer._cli is cli.main_enrich


def test_enriquecer_acoes_repassa_limite_sem_aviso(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog):
    visto: dict = {}

    def falso(acoes, arquivo, **kw):
        visto.update(kw)
        return RelatorioExecucao(quando=datetime(2026, 12, 13, tzinfo=timezone.utc), fonte="x")

    monkeypatch.setattr(pipeline, "inferir", falso)
    enriquecer.enriquecer_acoes(tmp_path, limite=7)
    assert visto["limite"] == 7
    assert not [r for r in caplog.records if "ignorado" in r.message]
