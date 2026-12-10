"""Fachada de compatibilidade do enriquecimento de categorias.

A lógica vive em :mod:`src_etl.categorias` (persistência, cadeia de inferência, CLI).
Este módulo preserva a API antiga: ``API_URL``, ``MODELO_PADRAO``, ``carregar_chave``,
``GRANDES_AREAS``/``AREAS_TEMATICAS`` e ``enriquecer_acoes`` (que delega a
``categorias.pipeline.inferir``). Credenciais da Mistral: MISTRAL_KEY (ou
MISTRAL_API_KEY) no .env / ambiente.

CLI:  src-etl-enrich --acoes data/serra --min-conf 0.6   (alias de ``src-etl-categorias inferir``)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from ..categorias import config as _config
from ..categorias import pipeline as _pipeline
from ..categorias.cli import main_enrich as _cli
from ..categorias.config import ARQUIVO_PADRAO
from ..categorias.models import AREAS_TEMATICAS, GRANDES_AREAS

__all__ = [
    "API_URL", "MODELO_PADRAO", "AREAS_TEMATICAS", "GRANDES_AREAS",
    "carregar_chave", "enriquecer_acoes", "_cli",
]

log = logging.getLogger("src_etl.categorias")

API_URL = "https://api.mistral.ai/v1/chat/completions"
MODELO_PADRAO = "mistral-small-latest"


def carregar_chave(env_path: str | Path = ".env") -> str:
    """Lê MISTRAL_KEY / MISTRAL_API_KEY do .env (autoritativo, quote-aware) ou do ambiente.

    Levanta ``RuntimeError`` sem chave (contrato usado por temas, relatorio_odt e extensionistas).
    """
    chave = _config.obter_chave_mistral(env_path)
    if not chave:
        raise RuntimeError("Defina MISTRAL_KEY (ou MISTRAL_API_KEY) no .env")
    return chave


def enriquecer_acoes(
    acoes_dir: str | Path = "data/serra",
    *,
    modelo: str = MODELO_PADRAO,
    min_conf: float = 0.6,
    limite: Optional[int] = None,
    on_progress: Optional[Callable[[str], None]] = None,
    arquivo: str | Path = ARQUIVO_PADRAO,
) -> dict:  # type: ignore[type-arg]
    """Preenche categorias vazias delegando a ``categorias.pipeline.inferir`` (modo ``auto``).

    Devolve as chaves antigas (``total``, ``inferidos_ga``, ``inferidos_at``, ``pulados``,
    ``erros``) mais as do relatório da execução. ``modelo`` é o modelo da Mistral (modo local); ``limite``
    é o máximo de ações **tentadas** (FR-014).
    """
    progresso = on_progress or (lambda _m: None)
    rel = _pipeline.inferir(
        Path(acoes_dir), Path(arquivo), modo="auto", min_conf=min_conf, modelo_mistral=modelo,
        limite=limite,
    )
    soma = lambda d, c: sum(por_campo.get(c, 0) for por_campo in d.values())  # noqa: E731
    stats = {
        **rel.model_dump(mode="json"),
        "total": rel.tentadas,
        "inferidos_ga": soma(rel.inferidas_agora, "grande_area"),
        "inferidos_at": soma(rel.inferidas_agora, "area_tematica"),
        "pulados": rel.total_acoes - rel.candidatas,
        "erros": rel.erros,
    }
    progresso(f"stats: { {k: stats[k] for k in ('total', 'inferidos_ga', 'inferidos_at', 'pulados', 'erros')} }")
    return stats


if __name__ == "__main__":
    raise SystemExit(_cli())
