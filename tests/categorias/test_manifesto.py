"""ManifestoModelo (data-model.md): validação e arquivo real config/modelo-aberto.json."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src_etl.categorias.models import ManifestoModelo

MANIFESTO_REAL = Path(__file__).resolve().parents[2] / "config" / "modelo-aberto.json"
H = "a" * 64


def _base() -> dict:
    return {
        "versao_manifesto": 1,
        "modelo": {
            "id_registro": "x/y@abc123:m.gguf", "repo": "x/y", "revisao": "abc123", "arquivo": "m.gguf",
            "tamanho": 10, "sha256": H, "licenca": "Apache-2.0",
            "url": "https://exemplo.org/x/y/resolve/abc123/m.gguf", "espelhos": [],
        },
        "runtime": {
            "nome": "llama.cpp", "build": "b1", "arquivo": "rt.tar.gz", "tamanho": 5, "sha256": H,
            "licenca": "MIT", "url": "https://exemplo.org/rel/download/b1/rt.tar.gz",
        },
        "parametros": {},
    }


def _com(**caminhos: object) -> dict:
    d = copy.deepcopy(_base())
    for caminho, valor in caminhos.items():
        alvo = d
        *pais, folha = caminho.split("__")
        for p in pais:
            alvo = alvo[p]
        alvo[folha] = valor
    return d


def test_base_valida_com_parametros_padrao():
    m = ManifestoModelo.model_validate(_base())
    p = m.parametros
    assert (p.ctx, p.temperatura, p.seed, p.max_tokens) == (4096, 0, 42, 128)
    assert (p.timeout_requisicao_s, p.timeout_carga_s, p.max_chars_resumo) == (180, 120, 2000)
    assert p.threads is None


@pytest.mark.parametrize("url", [
    "https://huggingface.co/x/y/resolve/main/m.gguf",
    "https://github.com/ggml-org/llama.cpp/releases/latest/download/rt.tar.gz",
    "https://huggingface.co/x/y/resolve/master/m.gguf",
])
def test_url_nao_fixada_rejeitada(url: str):
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(modelo__url=url))
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(runtime__url=url))


@pytest.mark.parametrize("h", ["abc", "A" * 64, "g" * 64, "a" * 63, "a" * 65])
def test_sha256_exige_64_hex(h: str):
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(modelo__sha256=h))
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(runtime__sha256=h))


@pytest.mark.parametrize("lic", ["Apache-2.0", "MIT"])
def test_licencas_permissivas_aceitas(lic: str):
    ManifestoModelo.model_validate(_com(modelo__licenca=lic, runtime__licenca=lic))


@pytest.mark.parametrize("lic", ["Llama-3", "gemma", "qwen-research", "GPL-3.0", ""])
def test_licenca_nao_permissiva_rejeitada(lic: str):
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(modelo__licenca=lic))
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(runtime__licenca=lic))


def test_versao_desconhecida_rejeitada():
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(versao_manifesto=2))


def test_espelho_com_partes_e_hash():
    partes = [
        {"url": "https://exemplo.org/rel/download/v1/m.part-aa", "sha256": H},
        {"url": "https://exemplo.org/rel/download/v1/m.part-ab", "sha256": "b" * 64},
    ]
    m = ManifestoModelo.model_validate(_com(modelo__espelhos=[{"partes": partes}]))
    assert [p.sha256 for p in m.modelo.espelhos[0].partes] == [H, "b" * 64]


def test_espelho_sem_partes_ou_sem_hash_rejeitado():
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(modelo__espelhos=[{"partes": []}]))
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(
            _com(modelo__espelhos=[{"partes": [{"url": "https://exemplo.org/rel/download/v1/p"}]}])
        )
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(
            _com(modelo__espelhos=[{"partes": [{"url": "https://exemplo.org/x/latest/p", "sha256": H}]}])
        )


def test_campo_extra_rejeitado():
    with pytest.raises(ValidationError):
        ManifestoModelo.model_validate(_com(extra=1))


def test_manifesto_real_valida():
    m = ManifestoModelo.model_validate(json.loads(MANIFESTO_REAL.read_text("utf-8")))
    assert m.modelo.repo == "Qwen/Qwen3-4B-GGUF"
    assert m.modelo.revisao == "bc640142c66e1fdd12af0bd68f40445458f3869b"
    assert m.modelo.arquivo == "Qwen3-4B-Q4_K_M.gguf"
    assert m.modelo.tamanho == 2497280256
    assert m.modelo.sha256 == "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"
    assert m.modelo.licenca == "Apache-2.0"
    assert m.modelo.id_registro == (
        "Qwen/Qwen3-4B-GGUF@bc640142c66e1fdd12af0bd68f40445458f3869b:Qwen3-4B-Q4_K_M.gguf"
    )
    assert m.modelo.espelhos == []
    assert (m.runtime.nome, m.runtime.build) == ("llama.cpp", "b13098")
    assert m.runtime.arquivo == "llama-b13098-bin-ubuntu-x64.tar.gz"
    assert m.runtime.tamanho == 23835603
    assert m.runtime.sha256 == "6e9891c4d3af850a1f879aae301e2cc0c45f30d5da2efae9551788cfe2e627e8"
    assert m.runtime.licenca == "MIT"
    assert m.modelo.revisao in str(m.modelo.url) and m.runtime.build in str(m.runtime.url)
