"""Cache, download verificado e extração do modelo aberto e do runtime llama.cpp.

Tudo fica em ``${XDG_CACHE_HOME:-~/.cache}/src-etl/`` (sem privilégios). Cada artefato
é baixado para ``<destino>.part``, tem o SHA-256 conferido com o manifesto e só então
vira o arquivo final (``os.replace``). Fonte primária primeiro, depois os espelhos.
"""

from __future__ import annotations

import copy
import hashlib
import logging
import os
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from ..config import dir_cache
from ..models import ArtefatoManifesto, ManifestoModelo, url_fixada
from .base import ErroIndisponivel

log = logging.getLogger("src_etl.categorias")

ESPERA_BASE_S = 1.0  # multiplicador do backoff exponencial (os testes zeram)
TENTATIVAS = 4
_BLOCO = 1024 * 1024
NOME_SERVIDOR = "llama-server"


class _FalhaFonte(Exception):
    """Fonte inutilizável (4xx, hash divergente, erro esgotado): passa à próxima."""


class _Transitorio(Exception):
    """5xx, 429, timeout ou erro de transporte: repetido com backoff."""


@dataclass(frozen=True)
class Caminhos:
    """Onde cada artefato fica no cache."""

    base: Path
    gguf: Path
    tarball: Path
    runtime_dir: Path
    servidor: Path


def caminhos(manifesto: ManifestoModelo) -> Caminhos:
    """Caminhos do cache XDG para o manifesto (não toca o disco)."""
    base = dir_cache()
    m, r = manifesto.modelo, manifesto.runtime
    gguf = base / "modelos" / m.repo.replace("/", "__") / m.revisao / m.arquivo
    pasta_rt = base / "runtime" / r.build
    runtime_dir = pasta_rt / "bin"
    return Caminhos(base, gguf, pasta_rt / r.arquivo, runtime_dir, runtime_dir / NOME_SERVIDOR)


def _sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as f:
        while bloco := f.read(_BLOCO):
            h.update(bloco)
    return h.hexdigest()


def _problema(caminho: Path, art: ArtefatoManifesto) -> Optional[str]:
    """Motivo pelo qual o arquivo do cache não confere com o manifesto (``None`` se confere)."""
    if not caminho.is_file():
        return f"{art.arquivo}: ausente no cache ({caminho})"
    if caminho.stat().st_size != art.tamanho:
        return f"{art.arquivo}: tamanho divergente ({caminho.stat().st_size} != {art.tamanho})"
    if _sha256(caminho) != art.sha256:
        return f"{art.arquivo}: SHA-256 divergente do manifesto"
    return None


def verificar(manifesto: ManifestoModelo) -> list[str]:
    """Recalcula os SHA-256 do cache; devolve a lista de problemas (vazia = tudo certo)."""
    c = caminhos(manifesto)
    problemas = [
        p for p in (_problema(c.gguf, manifesto.modelo), _problema(c.tarball, manifesto.runtime)) if p
    ]
    if not (c.servidor.is_file() and os.access(c.servidor, os.X_OK)):
        problemas.append(f"{NOME_SERVIDOR}: não extraído/executável em {c.servidor}")
    return problemas


# ------------------------------------------------------------------ download


def _baixar_uma_vez(cliente: httpx.Client, url: str, destino: Path) -> str:
    h = hashlib.sha256()
    try:
        with cliente.stream("GET", url) as resp:
            if resp.status_code == 429 or resp.status_code >= 500:
                raise _Transitorio(f"HTTP {resp.status_code}")
            if resp.status_code >= 400:
                raise _FalhaFonte(f"HTTP {resp.status_code} em {url}")
            with destino.open("wb") as f:
                for bloco in resp.iter_bytes(_BLOCO):
                    h.update(bloco)
                    f.write(bloco)
    except httpx.TransportError as exc:  # inclui timeouts
        raise _Transitorio(f"{type(exc).__name__}: {exc}") from exc
    return h.hexdigest()


def _obter(cliente: httpx.Client, url: str, destino: Path) -> str:
    """Baixa ``url`` para ``destino`` com retry (5xx/timeout/conexão); devolve o SHA-256."""
    try:
        for tentativa in Retrying(
            stop=stop_after_attempt(TENTATIVAS),
            wait=wait_exponential(multiplier=ESPERA_BASE_S, max=30),
            retry=retry_if_exception_type(_Transitorio),
            reraise=True,
        ):
            with tentativa:
                return _baixar_uma_vez(cliente, url, destino)
    except _Transitorio as exc:
        raise _FalhaFonte(f"{exc} (esgotadas {TENTATIVAS} tentativas em {url})") from exc
    raise AssertionError("inalcançável")  # pragma: no cover


def _baixar_fonte(
    cliente: httpx.Client, partes: list[tuple[str, Optional[str]]], art: ArtefatoManifesto, destino: Path
) -> None:
    """Baixa uma fonte (uma URL ou as partes de um espelho) e a promove se o hash conferir."""
    tmp = destino.with_name(destino.name + ".part")
    extras: list[Path] = []
    try:
        if len(partes) == 1 and partes[0][1] is None:
            obtido = _obter(cliente, partes[0][0], tmp)
        else:
            total = hashlib.sha256()
            with tmp.open("wb") as saida:
                for i, (url, esperado) in enumerate(partes):
                    parte = destino.with_name(f"{destino.name}.part{i}")
                    extras.append(parte)
                    if _obter(cliente, url, parte) != esperado:
                        raise _FalhaFonte(f"SHA-256 divergente na parte {i + 1} ({url})")
                    with parte.open("rb") as f:
                        while bloco := f.read(_BLOCO):
                            total.update(bloco)
                            saida.write(bloco)
                    parte.unlink()
            obtido = total.hexdigest()
        if obtido != art.sha256:
            raise _FalhaFonte("SHA-256 do arquivo baixado diverge do manifesto")
        if tmp.stat().st_size != art.tamanho:
            raise _FalhaFonte("tamanho do arquivo baixado diverge do manifesto")
        os.replace(tmp, destino)
    except BaseException:
        for resto in (tmp, *extras):
            resto.unlink(missing_ok=True)
        raise


def _baixar(cliente: httpx.Client, art: ArtefatoManifesto, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    fontes: list[list[tuple[str, Optional[str]]]] = [[(art.url, None)]]
    fontes += [[(p.url, p.sha256) for p in e.partes] for e in art.espelhos]
    motivos: list[str] = []
    for i, partes in enumerate(fontes):
        log.info("baixando %s (%s)", art.arquivo, "fonte primária" if i == 0 else f"espelho {i}")
        try:
            _baixar_fonte(cliente, partes, art, destino)
            return
        except _FalhaFonte as exc:
            log.warning("fonte %d de %s falhou: %s", i, art.arquivo, exc)
            motivos.append(str(exc))
    raise ErroIndisponivel(f"não foi possível obter {art.arquivo}: " + "; ".join(motivos))


# ------------------------------------------------------------------ extração do runtime


def _extrair(tarball: Path, runtime_dir: Path) -> None:
    """Extrai o ``tar.gz`` do runtime em ``runtime_dir`` (sem a pasta raiz única, se houver)."""
    tmp = runtime_dir.with_name(runtime_dir.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        with tarfile.open(tarball, "r:gz") as tar:
            membros = [m for m in tar.getmembers() if m.name not in (".", "./")]
            topos = {Path(m.name).parts[0] for m in membros if Path(m.name).parts}
            tem_filhos = any(len(Path(m.name).parts) > 1 for m in membros)
            tirar = len(topos) == 1 and tem_filhos
            for m in membros:
                partes = Path(m.name).parts
                if Path(m.name).is_absolute() or ".." in partes:
                    raise ErroIndisponivel(f"tar inseguro: caminho {m.name!r}")
                if not (m.isreg() or m.isdir() or m.issym() or m.islnk()):
                    raise ErroIndisponivel(f"tar inseguro: tipo especial em {m.name!r}")
            tmp.mkdir(parents=True)
            for m in membros:
                novo = copy.copy(m)
                partes = Path(m.name).parts
                if tirar:
                    if len(partes) == 1:
                        continue  # a própria pasta raiz
                    novo.name = str(Path(*partes[1:]))
                    if m.islnk():
                        lp = Path(m.linkname).parts
                        novo.linkname = str(Path(*lp[1:])) if len(lp) > 1 else m.linkname
                if hasattr(tarfile, "data_filter"):
                    tar.extract(novo, path=tmp, filter="data")
                else:  # pragma: no cover - Python < 3.11.4
                    tar.extract(novo, path=tmp)
        servidor = tmp / NOME_SERVIDOR
        if not servidor.is_file():
            raise ErroIndisponivel(f"{NOME_SERVIDOR} não encontrado no runtime {tarball.name}")
        servidor.chmod(servidor.stat().st_mode | 0o755)
        shutil.rmtree(runtime_dir, ignore_errors=True)
        os.replace(tmp, runtime_dir)
    except tarfile.TarError as exc:
        raise ErroIndisponivel(f"runtime ilegível ({tarball.name}): {exc}") from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _exigir_urls_fixadas(manifesto: ManifestoModelo) -> None:
    for art in (manifesto.modelo, manifesto.runtime):
        urls = [str(art.url), *(p.url for e in art.espelhos for p in e.partes)]
        for url in urls:
            if not url_fixada(url):
                raise ErroIndisponivel(f"URL não fixada em revisão/tag (main/latest): {url}")


def garantir(
    manifesto: ManifestoModelo,
    baixar: bool = True,
    *,
    cliente: Optional[httpx.Client] = None,
) -> Caminhos:
    """Garante runtime e GGUF no cache com SHA-256 conferido, ou levanta :class:`ErroIndisponivel`.

    Cache válido não faz requisição. Com ``baixar=False`` e cache ausente/divergente, levanta.
    ``cliente`` permite injetar um transporte falso nos testes.
    """
    c = caminhos(manifesto)
    falta_gguf = _problema(c.gguf, manifesto.modelo)
    falta_tar = _problema(c.tarball, manifesto.runtime)
    if falta_gguf or falta_tar:
        if not baixar:
            motivos = "; ".join(p for p in (falta_gguf, falta_tar) if p)
            raise ErroIndisponivel(f"modelo ausente ou divergente no cache e download desativado: {motivos}")
        _exigir_urls_fixadas(manifesto)
        proprio = cliente is None
        http = cliente or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(60.0, connect=30.0))
        try:
            if falta_gguf:
                _baixar(http, manifesto.modelo, c.gguf)
            if falta_tar:
                _baixar(http, manifesto.runtime, c.tarball)
        finally:
            if proprio:
                http.close()
    if falta_tar or not c.servidor.is_file():
        _extrair(c.tarball, c.runtime_dir)
    return c
