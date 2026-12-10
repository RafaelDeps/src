"""Cache, download verificado e extração do runtime (só transportes falsos e arquivos sintéticos)."""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
from pathlib import Path

import httpx
import pytest

from src_etl.categorias.inferencia import modelo
from src_etl.categorias.inferencia.base import ErroIndisponivel
from src_etl.categorias.models import ManifestoModelo

GGUF = b"GGUF-sintetico-" * 40
SERVIDOR = b"#!/bin/sh\necho llama-server\n"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _tarball(raiz: str | None = "llama-b1", extra: list[tuple[str, bytes]] | None = None) -> bytes:
    buf = io.BytesIO()
    prefixo = f"{raiz}/" if raiz else ""
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for nome, dados, modo in [("llama-server", SERVIDOR, 0o755), ("libggml.so", b"so", 0o644)]:
            info = tarfile.TarInfo(prefixo + nome)
            info.size, info.mode = len(dados), modo
            tar.addfile(info, io.BytesIO(dados))
        for nome, dados in extra or []:
            info = tarfile.TarInfo(nome)
            info.size = len(dados)
            tar.addfile(info, io.BytesIO(dados))
    return buf.getvalue()


class Servidor:
    """Transporte falso: serve ``arquivos`` por caminho e conta as requisições."""

    def __init__(self, arquivos: dict[str, bytes | int]) -> None:
        self.arquivos = arquivos
        self.pedidos: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.pedidos.append(req.url.path)
        item = self.arquivos.get(req.url.path)
        if item is None:
            return httpx.Response(404)
        if isinstance(item, int):
            return httpx.Response(item)
        return httpx.Response(200, content=item)

    def cliente(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def _manifesto(tar: bytes, gguf: bytes = GGUF, espelhos: list | None = None) -> ManifestoModelo:
    return ManifestoModelo.model_validate({
        "versao_manifesto": 1,
        "modelo": {
            "id_registro": "t/m@rev1:m.gguf", "repo": "t/m", "revisao": "rev1", "arquivo": "m.gguf",
            "tamanho": len(gguf), "sha256": sha(gguf), "licenca": "Apache-2.0",
            "url": "https://hf.test/t/m/resolve/rev1/m.gguf", "espelhos": espelhos or [],
        },
        "runtime": {
            "nome": "llama.cpp", "build": "b1", "arquivo": "rt.tar.gz", "tamanho": len(tar),
            "sha256": sha(tar), "licenca": "MIT", "url": "https://gh.test/rel/download/b1/rt.tar.gz",
        },
        "parametros": {},
    })


@pytest.fixture(autouse=True)
def _cache_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setattr(modelo, "ESPERA_BASE_S", 0)
    return cache


@pytest.fixture
def tar() -> bytes:
    return _tarball()


@pytest.fixture
def servidor(tar: bytes) -> Servidor:
    return Servidor({"/t/m/resolve/rev1/m.gguf": GGUF, "/rel/download/b1/rt.tar.gz": tar})


def test_caminhos_ficam_no_cache_xdg(tar: bytes, _cache_tmp: Path):
    c = modelo.caminhos(_manifesto(tar))
    assert _cache_tmp / "src-etl" in c.gguf.parents
    assert c.gguf.name == "m.gguf" and c.servidor.name == "llama-server"
    assert c.servidor.parent == c.runtime_dir


def test_download_com_hash_conferido_e_extracao(tar: bytes, servidor: Servidor):
    m = _manifesto(tar)
    c = modelo.garantir(m, cliente=servidor.cliente())
    assert c.gguf.read_bytes() == GGUF
    assert c.servidor.read_bytes() == SERVIDOR
    assert os.access(c.servidor, os.X_OK)
    assert (c.runtime_dir / "libggml.so").exists()  # raiz única do tar removida
    assert not list(c.gguf.parent.glob("*.part"))
    assert modelo.verificar(m) == []


def test_cache_valido_nao_faz_requisicao(tar: bytes, servidor: Servidor):
    m = _manifesto(tar)
    modelo.garantir(m, cliente=servidor.cliente())
    servidor.pedidos.clear()
    modelo.garantir(m, cliente=servidor.cliente())
    assert servidor.pedidos == []


def test_hash_divergente_remove_parcial_e_levanta(tar: bytes):
    srv = Servidor({"/t/m/resolve/rev1/m.gguf": b"X" * len(GGUF), "/rel/download/b1/rt.tar.gz": tar})
    m = _manifesto(tar)
    with pytest.raises(ErroIndisponivel):
        modelo.garantir(m, cliente=srv.cliente())
    c = modelo.caminhos(m)
    assert not c.gguf.exists()
    assert not list(c.gguf.parent.glob("*"))  # nem o .part sobrou
    assert len(srv.pedidos) <= 2  # divergência de hash não é repetida


def test_erro_5xx_e_repetido_e_4xx_nao(tar: bytes):
    respostas = iter([503, 503, 200])

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("m.gguf"):
            codigo = next(respostas)
            return httpx.Response(codigo, content=GGUF if codigo == 200 else b"")
        return httpx.Response(200, content=tar)

    m = _manifesto(tar)
    c = modelo.garantir(m, cliente=httpx.Client(transport=httpx.MockTransport(handler)))
    assert c.gguf.read_bytes() == GGUF

    cont = {"n": 0}

    def handler404(req: httpx.Request) -> httpx.Response:
        cont["n"] += 1
        return httpx.Response(404)

    c.gguf.unlink()
    with pytest.raises(ErroIndisponivel):
        modelo.garantir(m, cliente=httpx.Client(transport=httpx.MockTransport(handler404)))
    assert cont["n"] == 1


def test_espelho_em_partes_concatenado_e_verificado(tar: bytes):
    p1, p2 = GGUF[:200], GGUF[200:]
    srv = Servidor({
        "/rel/download/v1/m.part-aa": p1, "/rel/download/v1/m.part-ab": p2,
        "/rel/download/b1/rt.tar.gz": tar,
        # fonte primária ausente (404)
    })
    espelhos = [{"partes": [
        {"url": "https://gh.test/rel/download/v1/m.part-aa", "sha256": sha(p1)},
        {"url": "https://gh.test/rel/download/v1/m.part-ab", "sha256": sha(p2)},
    ]}]
    m = _manifesto(tar, espelhos=espelhos)
    c = modelo.garantir(m, cliente=srv.cliente())
    assert c.gguf.read_bytes() == GGUF
    assert srv.pedidos[:3] == ["/t/m/resolve/rev1/m.gguf", "/rel/download/v1/m.part-aa", "/rel/download/v1/m.part-ab"]


def test_espelho_com_parte_corrompida_e_rejeitado(tar: bytes):
    p1, p2 = GGUF[:200], GGUF[200:]
    srv = Servidor({
        "/rel/download/v1/m.part-aa": p1, "/rel/download/v1/m.part-ab": b"ruim",
        "/rel/download/b1/rt.tar.gz": tar,
    })
    espelhos = [{"partes": [
        {"url": "https://gh.test/rel/download/v1/m.part-aa", "sha256": sha(p1)},
        {"url": "https://gh.test/rel/download/v1/m.part-ab", "sha256": sha(p2)},
    ]}]
    m = _manifesto(tar, espelhos=espelhos)
    with pytest.raises(ErroIndisponivel):
        modelo.garantir(m, cliente=srv.cliente())
    assert not modelo.caminhos(m).gguf.exists()


def test_url_nao_fixada_rejeitada(tar: bytes, servidor: Servidor):
    m = _manifesto(tar)
    movel = m.model_copy(update={"modelo": m.modelo.model_construct(
        **{**m.modelo.model_dump(), "url": "https://hf.test/t/m/resolve/main/m.gguf"}
    )})
    with pytest.raises(ErroIndisponivel, match="fixada"):
        modelo.garantir(movel, cliente=servidor.cliente())
    assert servidor.pedidos == []


def test_sem_baixar_com_cache_ausente_indisponivel(tar: bytes, servidor: Servidor):
    with pytest.raises(ErroIndisponivel, match="ausente"):
        modelo.garantir(_manifesto(tar), baixar=False, cliente=servidor.cliente())
    assert servidor.pedidos == []


def test_sem_baixar_com_cache_valido_funciona(tar: bytes, servidor: Servidor):
    m = _manifesto(tar)
    modelo.garantir(m, cliente=servidor.cliente())
    c = modelo.garantir(m, baixar=False, cliente=servidor.cliente())
    assert c.servidor.exists()


def test_verificar_ausente_e_divergente(tar: bytes, servidor: Servidor):
    m = _manifesto(tar)
    assert modelo.verificar(m)  # tudo ausente
    c = modelo.garantir(m, cliente=servidor.cliente())
    assert modelo.verificar(m) == []
    c.gguf.write_bytes(b"corrompido")
    problemas = modelo.verificar(m)
    assert len(problemas) == 1 and "m.gguf" in problemas[0]


def test_extracao_rejeita_caminho_fora_do_destino(servidor: Servidor):
    ruim = _tarball(raiz=None, extra=[("../fuga.txt", b"x")])
    srv = Servidor({"/t/m/resolve/rev1/m.gguf": GGUF, "/rel/download/b1/rt.tar.gz": ruim})
    m = _manifesto(ruim)
    with pytest.raises(ErroIndisponivel, match="inseguro"):
        modelo.garantir(m, cliente=srv.cliente())


def test_tar_sem_servidor_indisponivel():
    sem = io.BytesIO()
    with tarfile.open(fileobj=sem, mode="w:gz") as t:
        info = tarfile.TarInfo("leiame.txt")
        info.size = 1
        t.addfile(info, io.BytesIO(b"x"))
    dados = sem.getvalue()
    srv = Servidor({"/t/m/resolve/rev1/m.gguf": GGUF, "/rel/download/b1/rt.tar.gz": dados})
    with pytest.raises(ErroIndisponivel, match="llama-server"):
        modelo.garantir(_manifesto(dados), cliente=srv.cliente())
