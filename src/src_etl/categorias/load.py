"""Bordas de escrita: arquivo de categorias (estável e atômico)."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable, Optional

from .models import (
    ArquivoCategorias,
    CAMPOS,
    CHAVE_INFERIDA,
    CHAVE_SRC,
    RelatorioExecucao,
    chave_natural,
)
from .transform import CamposAcao

log = logging.getLogger("src_etl.categorias")


def serializar(arquivo: ArquivoCategorias) -> str:
    """JSON canônico: ordem fixa das chaves, indent 2, UTF-8 real, ``\\n`` final."""
    ordenado = arquivo.model_copy(
        update={"registros": sorted(arquivo.registros, key=lambda r: chave_natural(r.acao_id))}
    )
    return json.dumps(ordenado.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


def escrever_atomico(caminho: Path | str, texto: str) -> None:
    """Grava ``texto`` via temporário no mesmo diretório + ``os.replace`` (UTF-8, sem BOM)."""
    destino = Path(caminho)
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=destino.parent, prefix=f".{destino.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(texto)
        try:
            modo = destino.stat().st_mode & 0o777
        except FileNotFoundError:
            umask = os.umask(0)
            os.umask(umask)
            modo = 0o666 & ~umask
        os.chmod(tmp, modo)  # mkstemp cria 0600; preserva o modo do arquivo (ou o padrão do umask)
        os.replace(tmp, destino)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def gravar_arquivo(caminho: Path | str, arquivo: ArquivoCategorias) -> None:
    """Grava ``estado/categorias_inferidas.json`` de forma estável e atômica."""
    escrever_atomico(caminho, serializar(arquivo))



def aplicar_acao(caminho: Path | str, campos: CamposAcao, *, limpar: Iterable[str] = ()) -> bool:
    """Grava ``(inferida)`` e ``_inferencia`` na ação, sem tocar os campos do SRC (FR-004).

    Campo com SRC preenchido nunca recebe ``(inferida)`` e perde o residual. Idempotente:
    só escreve (atomicamente) quando o conteúdo muda. Devolve ``True`` se escreveu.
    ``limpar`` remove o ``(inferida)`` dos campos indicados (reinferência que virou negativa).
    """
    p = Path(caminho)
    dados = json.loads(p.read_text(encoding="utf-8"))
    novo: dict[str, Any] = dict(dados)
    aplicados: list[str] = []
    for c in limpar:
        if c not in campos.inferidas:
            novo.pop(CHAVE_INFERIDA[c], None)
    for c in CAMPOS:
        src = novo.get(CHAVE_SRC[c])
        if isinstance(src, str) and src.strip():
            novo.pop(CHAVE_INFERIDA[c], None)
        elif c in campos.inferidas:
            novo[CHAVE_INFERIDA[c]] = campos.inferidas[c]
            aplicados.append(c)

    atual = novo.get("_inferencia")
    novo_formato = isinstance(atual, dict) and bool(atual) and set(atual) <= set(CAMPOS)
    if aplicados or novo_formato:
        meta: dict[str, Any] = dict(atual) if novo_formato else {}
        for c in aplicados:
            meta[c] = campos.inferencia[c]
        ordenado = {c: meta[c] for c in CAMPOS if c in meta and CHAVE_INFERIDA[c] in novo}
        if ordenado:
            novo["_inferencia"] = ordenado
        else:
            novo.pop("_inferencia", None)
    elif "_inferencia" in novo and not any(CHAVE_INFERIDA[c] in novo for c in CAMPOS):
        novo.pop("_inferencia")  # formato antigo órfão

    if novo == dados:
        return False
    escrever_atomico(p, json.dumps(novo, ensure_ascii=False, indent=2))
    return True


def gravar_relatorio(caminho: Path | str, relatorio: RelatorioExecucao) -> None:
    """Grava o :class:`RelatorioExecucao` em JSON (``data/categorias_relatorio.json``)."""
    texto = json.dumps(relatorio.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    escrever_atomico(caminho, texto)


def _ids(titulo: str, ids: list[str], limite: int = 30) -> str:
    if not ids:
        return ""
    amostra = ", ".join(ids[:limite]) + (f" … (+{len(ids) - limite})" if len(ids) > limite else "")
    return f"- {titulo} ({len(ids)}): {amostra}\n"


def resumo_markdown(r: RelatorioExecucao) -> str:
    """Resumo em Markdown do relatório (para o ``$GITHUB_STEP_SUMMARY``)."""
    linhas = [
        "## Categorias persistidas\n\n",
        "| Métrica | Grande área | Área temática |\n|---|---:|---:|\n",
        f"| Reaplicadas | {r.reaplicadas.get('grande_area', 0)} | {r.reaplicadas.get('area_tematica', 0)} |\n",
        f"| Sem categoria | {r.sem_categoria.get('grande_area', 0)} | {r.sem_categoria.get('area_tematica', 0)} |\n\n",
        f"- Ações lidas: {r.total_acoes}\n",
        f"- Candidatas a inferência: {r.candidatas} (sem texto: {r.sem_texto})\n",
    ]
    linhas.append(_ids("SRC preenchido (registro obsoleto)", r.obsoletos_src))
    linhas.append(_ids("Processo divergente", r.processo_divergente))
    linhas.append(_ids("Texto alterado desde a inferência (hash divergente)", r.hash_divergente))
    linhas.append(_ids("Categoria inválida", [f"{x['acao_id']}/{x['campo']}" for x in r.categoria_invalida]))
    linhas.append(_ids("Registros órfãos", r.orfaos))
    return "".join(linhas)


def escrever_resumo_github(relatorio: RelatorioExecucao, destino: Optional[Path | str] = None) -> bool:
    """Acrescenta o resumo Markdown a ``destino`` ou a ``$GITHUB_STEP_SUMMARY``.

    Devolve ``False`` (sem erro) se nenhum destino estiver definido.
    """
    alvo = destino or os.environ.get("GITHUB_STEP_SUMMARY")
    if not alvo:
        return False
    with open(alvo, "a", encoding="utf-8") as f:
        f.write(resumo_markdown(relatorio))
    return True
