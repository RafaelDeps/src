"""Bordas de leitura: ações em ``data/serra`` e arquivo de categorias."""

from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from pydantic import ValidationError

from .models import (
    AcaoVista,
    AcaoHistorica,
    AcoesIlegiveis,
    ArquivoCategorias,
    ArquivoCategoriasInvalido,
    CAMPOS,
    CHAVE_INFERIDA,
    CHAVE_SRC,
    CommitHistorico,
    ErroGit,
    ManifestoInvalido,
    ManifestoModelo,
)

log = logging.getLogger("src_etl.categorias")


def _texto(valor: Any) -> str:
    return valor.strip() if isinstance(valor, str) else ""


def ler_acoes(diretorio: Path | str) -> list[AcaoVista]:
    """Lê ``acao_*.json`` (ignorando ``_index.json``) e devolve as projeções ``AcaoVista``."""
    base = Path(diretorio)
    if not base.is_dir():
        raise AcoesIlegiveis(f"diretório de ações inexistente: {base}")
    acoes: list[AcaoVista] = []
    for caminho in sorted(base.glob("acao_*.json")):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
            if not isinstance(dados, dict):
                raise ValueError("a ação não é um objeto JSON")
        except (OSError, ValueError) as exc:
            raise AcoesIlegiveis(f"ação ilegível: {caminho} ({exc})") from exc
        acao_id = _texto(dados.get("acao_id")) or caminho.stem.removeprefix("acao_")
        acoes.append(
            AcaoVista(
                acao_id=acao_id,
                processo=_texto(dados.get("Processo nº")),
                titulo=_texto(dados.get("Título ação")),
                resumo=_texto(dados.get("Resumo")),
                ga_src=_texto(dados.get(CHAVE_SRC["grande_area"])),
                at_src=_texto(dados.get(CHAVE_SRC["area_tematica"])),
                caminho=caminho,
            )
        )
    return acoes


def ler_arquivo(caminho: Path | str) -> ArquivoCategorias:
    """Lê o arquivo de categorias (FR-017). Ausente ou vazio: aviso e conjunto vazio."""
    p = Path(caminho)
    try:
        texto = p.read_text(encoding="utf-8") if p.exists() else ""
    except OSError as exc:
        raise ArquivoCategoriasInvalido(f"não foi possível ler {p}: {exc}") from exc
    if not texto.strip():
        log.warning("arquivo de categorias ausente ou vazio (%s): nada a reaplicar", p)
        return ArquivoCategorias(versao_schema=1, registros=[])
    try:
        return ArquivoCategorias.model_validate(json.loads(texto))
    except json.JSONDecodeError as exc:
        raise ArquivoCategoriasInvalido(f"JSON inválido em {p}: {exc}") from exc
    except ValidationError as exc:
        raise ArquivoCategoriasInvalido(f"schema inválido em {p}: {exc}") from exc


def ler_manifesto(caminho: Path | str) -> ManifestoModelo:
    """Lê e valida ``config/modelo-aberto.json`` (``ManifestoInvalido`` se ausente ou inválido)."""
    p = Path(caminho)
    try:
        return ManifestoModelo.model_validate(json.loads(p.read_text(encoding="utf-8")))
    except OSError as exc:
        raise ManifestoInvalido(f"não foi possível ler o manifesto {p}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ManifestoInvalido(f"JSON inválido em {p}: {exc}") from exc
    except ValidationError as exc:
        raise ManifestoInvalido(f"manifesto inválido em {p}: {exc}") from exc


_PASTA_ACOES_GIT = "docs/api/acoes/"


def _git(repo: Optional[Path], *args: str, entrada: Optional[bytes] = None) -> bytes:
    try:
        r = subprocess.run(
            ["git", *args], cwd=repo, input=entrada, capture_output=True, check=False
        )
    except OSError as exc:
        raise ErroGit(f"não foi possível executar o git: {exc}") from exc
    if r.returncode != 0:
        detalhe = r.stderr.decode("utf-8", "replace").strip() or f"código {r.returncode}"
        raise ErroGit(f"git {' '.join(args[:2])} falhou: {detalhe}")
    return r.stdout


def _acao_historica(dados: dict[str, Any]) -> Optional[AcaoHistorica]:
    acao_id = _texto(dados.get("acao_id"))
    processo = _texto(dados.get("Processo nº"))
    if not acao_id or not processo:
        return None
    return AcaoHistorica(
        acao_id=acao_id,
        processo=processo,
        titulo=_texto(dados.get("Título ação")),
        resumo=_texto(dados.get("Resumo")),
        src={c: _texto(dados.get(CHAVE_SRC[c])) for c in CAMPOS},
        inferida={c: _texto(dados.get(CHAVE_INFERIDA[c])) for c in CAMPOS},
    )


def _blobs(repo: Optional[Path], commit: str, caminhos: list[str]) -> list[bytes]:
    """Lê vários blobs com um único ``git cat-file --batch`` (sem checkout)."""
    if not caminhos:
        return []
    entrada = "".join(f"{commit}:{c}\n" for c in caminhos).encode("utf-8")
    saida = _git(repo, "cat-file", "--batch", entrada=entrada)
    blobs: list[bytes] = []
    pos = 0
    for caminho in caminhos:
        fim = saida.index(b"\n", pos)
        cab = saida[pos:fim].split()
        if len(cab) != 3 or cab[1] != b"blob":
            raise ErroGit(f"objeto git inesperado para {caminho}: {saida[pos:fim].decode('utf-8', 'replace')}")
        tam = int(cab[2])
        blobs.append(saida[fim + 1 : fim + 1 + tam])
        pos = fim + 1 + tam + 1  # conteúdo + "\n"
    return blobs


def ler_historico_git(
    commits: Sequence[str], repo: Optional[Path | str] = None
) -> list[CommitHistorico]:
    """Lê as ações de ``docs/api/acoes/`` em cada commit (sem checkout e sem rede).

    A ordem de ``commits`` é preservada (precedência do seed). Levanta :class:`ErroGit`
    para commit inexistente ou qualquer falha do ``git``.
    """
    base = Path(repo) if repo is not None else None
    saida: list[CommitHistorico] = []
    for ref in commits:
        try:
            completo = _git(base, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip()
        except ErroGit as exc:
            raise ErroGit(f"commit inexistente ou git indisponível: {ref} ({exc})") from exc
        curto = _git(base, "rev-parse", "--short=8", completo).decode().strip()
        data = datetime.fromisoformat(
            _git(base, "show", "-s", "--format=%aI", completo).decode().strip()
        ).astimezone(timezone.utc)
        nomes = [
            n for n in _git(base, "ls-tree", "-r", "--name-only", completo, "--", _PASTA_ACOES_GIT)
            .decode("utf-8").splitlines()
            if n.endswith(".json")
        ]
        acoes: list[AcaoHistorica] = []
        for nome, bruto in zip(nomes, _blobs(base, completo, nomes)):
            try:
                dados = json.loads(bruto.decode("utf-8"))
            except ValueError:
                log.debug("blob não é JSON, ignorado: %s", nome)
                continue
            if not isinstance(dados, dict):  # p.ex. index.json (lista)
                continue
            acao = _acao_historica(dados)
            if acao is not None:
                acoes.append(acao)
        saida.append(CommitHistorico(ref=curto, data=data, acoes=acoes))
    return saida
