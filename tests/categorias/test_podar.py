"""``podar``: única operação que remove registros, só por pedido explícito (FR-017, FR-021)."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from src_etl.categorias import pipeline
from src_etl.categorias.extract import ler_arquivo

from .conftest import FIXTURES


@pytest.fixture
def estado(tmp_path: Path) -> Path:
    destino = tmp_path / "estado" / "categorias_inferidas.json"
    destino.parent.mkdir()
    shutil.copy(FIXTURES / "estado.json", destino)
    return destino


def _por_id(estado: Path) -> dict:
    return {r.acao_id: r for r in ler_arquivo(estado).registros}


def test_dry_run_nao_escreve(acoes_dir: Path, estado: Path):
    antes = estado.read_bytes()
    res = pipeline.podar(estado, acoes_dir=acoes_dir, invalidas=True, orfaos=True, escrever=False)
    assert estado.read_bytes() == antes and res.escrito is False
    assert ("1001", "area_tematica") in res.invalidas and res.orfaos == ["9999"]


def test_sem_flags_nao_remove_nada(acoes_dir: Path, estado: Path):
    antes = estado.read_bytes()
    res = pipeline.podar(estado, acoes_dir=acoes_dir, invalidas=False, orfaos=False, escrever=True)
    assert estado.read_bytes() == antes and not res.invalidas and not res.orfaos


def test_invalidas_remove_so_positivos_fora_das_opcoes(acoes_dir: Path, estado: Path):
    res = pipeline.podar(estado, acoes_dir=acoes_dir, invalidas=True, orfaos=False, escrever=True)
    por_id = _por_id(estado)
    assert res.invalidas == [("1001", "area_tematica")] and res.escrito is True
    r = por_id["1001"]
    assert r.area_tematica is None and r.grande_area is not None  # o campo válido permanece
    assert "9999" in por_id  # órfão intocado
    assert por_id["1003"].area_tematica.status == "negativo"  # negativo nunca é removido


def test_orfaos_remove_so_acoes_ausentes(acoes_dir: Path, estado: Path):
    res = pipeline.podar(estado, acoes_dir=acoes_dir, invalidas=False, orfaos=True, escrever=True)
    por_id = _por_id(estado)
    assert res.orfaos == ["9999"] and "9999" not in por_id
    assert por_id["1001"].area_tematica is not None  # inválida intocada


def test_registro_sem_campos_restantes_e_removido(acoes_dir: Path, estado: Path):
    dados = json.loads(estado.read_text("utf-8"))
    for r in dados["registros"]:
        if r["acao_id"] == "1001":
            r["grande_area"] = None
    estado.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", "utf-8")
    pipeline.podar(estado, acoes_dir=acoes_dir, invalidas=True, orfaos=False, escrever=True)
    assert "1001" not in _por_id(estado)


def test_reexecucao_idempotente_bytes_identicos(acoes_dir: Path, estado: Path):
    pipeline.podar(estado, acoes_dir=acoes_dir, invalidas=True, orfaos=True, escrever=True)
    depois = estado.read_bytes()
    res = pipeline.podar(estado, acoes_dir=acoes_dir, invalidas=True, orfaos=True, escrever=True)
    assert estado.read_bytes() == depois and not res.invalidas and not res.orfaos and res.escrito is False


def test_reaplicar_e_inferir_nunca_removem_em_silencio(acoes_dir: Path, estado: Path, agora: datetime):
    from src_etl.categorias.inferencia.cadeia import Cadeia
    from .test_pipeline import Provedor

    pipeline.reaplicar(acoes_dir, estado)
    pipeline.inferir(acoes_dir, estado, modo="ci", cadeia=Cadeia([Provedor()]), agora=agora)
    por_id = _por_id(estado)
    assert "9999" in por_id and por_id["1001"].area_tematica is not None


def test_arquivo_ausente_nao_cria(acoes_dir: Path, tmp_path: Path):
    destino = tmp_path / "nada.json"
    res = pipeline.podar(destino, acoes_dir=acoes_dir, invalidas=True, orfaos=True, escrever=True)
    assert not destino.exists() and res.escrito is False
