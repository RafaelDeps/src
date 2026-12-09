"""Configuração das categorias persistentes: caminhos padrão, cache e modo."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Optional

from ..credentials import CredentialsError, load_env_values

ACOES_PADRAO = Path("data/serra")
ARQUIVO_PADRAO = Path("estado/categorias_inferidas.json")
RELATORIO_PADRAO = Path("data/categorias_relatorio.json")
MANIFESTO_PADRAO = Path("config/modelo-aberto.json")

Modo = Literal["ci", "local"]


def dir_cache() -> Path:
    """``${XDG_CACHE_HOME:-~/.cache}/src-etl`` (avaliado a cada chamada)."""
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "src-etl"


def resolver_modo(modo: str) -> Modo:
    """``auto`` vira ``ci`` se ``GITHUB_ACTIONS=true``, senão ``local``; explícitos prevalecem."""
    if modo == "auto":
        return "ci" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
    if modo in ("ci", "local"):
        return modo  # type: ignore[return-value]
    raise ValueError(f"modo inválido: {modo!r} (use auto, local ou ci)")


def obter_chave_mistral(env_path: Path | str = ".env") -> Optional[str]:
    """Chave da Mistral (``MISTRAL_KEY`` ou ``MISTRAL_API_KEY``) ou ``None``; nunca levanta.

    Leitura quote-aware do ``.env`` (``credentials.load_env_values``); o ``.env`` é autoritativo e
    o ambiente é o recurso seguinte. Arquivo ilegível equivale a ausente.
    """
    try:
        arq = load_env_values(env_path)
    except (CredentialsError, OSError):
        arq = {}
    return (
        arq.get("MISTRAL_KEY")
        or arq.get("MISTRAL_API_KEY")
        or os.environ.get("MISTRAL_KEY")
        or os.environ.get("MISTRAL_API_KEY")
        or None
    )
