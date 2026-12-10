"""Transforms puros das categorias persistentes (sem I/O)."""

from __future__ import annotations

import hashlib
import logging
import unicodedata
from datetime import datetime
from typing import Any, Collection, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from .models import (
    AcaoVista,
    ArquivoCategorias,
    CAMPOS,
    CommitHistorico,
    InferenciaCampo,
    OPCOES,
    Origem,
    RegistroCategoria,
    RelatorioExecucao,
    RespostaModelo,
    chave_natural,
)

log = logging.getLogger("src_etl.categorias")

Opcoes = Mapping[str, Sequence[str]]


def normaliza(texto: Optional[str]) -> str:
    """NFC + colapso de espaços + strip; ``None`` vira vazio."""
    return " ".join(unicodedata.normalize("NFC", texto or "").split())


def hash_conteudo(titulo: Optional[str], resumo: Optional[str]) -> str:
    """Hash do texto da ação: ``sha256:`` + sha256(título + ``\\n`` + resumo) normalizados."""
    base = normaliza(titulo) + "\n" + normaliza(resumo)
    return "sha256:" + hashlib.sha256(base.encode("utf-8")).hexdigest()


def _iso(valor: datetime) -> str:
    return valor.strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ reaplicar


class CamposAcao(BaseModel):
    """O que gravar numa ação: categorias ``(inferida)`` e metadados ``_inferencia``."""

    model_config = ConfigDict(frozen=True)

    inferidas: dict[str, str] = Field(default_factory=dict)
    inferencia: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ResultadoReaplicar(BaseModel):
    """Saída pura de :func:`reaplicar` (nada é escrito aqui)."""

    por_acao: dict[str, CamposAcao] = Field(default_factory=dict)
    reaplicadas: dict[str, int] = Field(default_factory=lambda: {c: 0 for c in CAMPOS})
    obsoletos_src: list[str] = Field(default_factory=list)
    processo_divergente: list[str] = Field(default_factory=list)
    hash_divergente: list[str] = Field(default_factory=list)
    categoria_invalida: list[dict[str, str]] = Field(default_factory=list)
    orfaos: list[str] = Field(default_factory=list)


def reaplicar(
    acoes: Sequence[AcaoVista],
    arquivo: ArquivoCategorias,
    opcoes: Optional[Opcoes] = None,
) -> ResultadoReaplicar:
    """Decide, por ação, as categorias persistidas a reaplicar (FR-002, FR-004, FR-006, FR-017, FR-024)."""
    opcoes = OPCOES if opcoes is None else opcoes
    por_id = {a.acao_id: a for a in acoes}
    res = ResultadoReaplicar()
    for reg in arquivo.registros:
        acao = por_id.get(reg.acao_id)
        if acao is None:
            res.orfaos.append(reg.acao_id)
            continue
        if reg.processo != acao.processo:
            res.processo_divergente.append(reg.acao_id)
            continue
        if reg.hash_conteudo != hash_conteudo(acao.titulo, acao.resumo):
            res.hash_divergente.append(reg.acao_id)
        inferidas: dict[str, str] = {}
        meta: dict[str, dict[str, Any]] = {}
        for campo in CAMPOS:
            inf: Optional[InferenciaCampo] = getattr(reg, campo)
            if inf is None:
                continue
            if acao.src(campo):
                if reg.acao_id not in res.obsoletos_src:
                    res.obsoletos_src.append(reg.acao_id)
                continue
            if inf.status != "positivo":
                continue
            if inf.categoria not in opcoes[campo]:
                res.categoria_invalida.append(
                    {"acao_id": reg.acao_id, "campo": campo, "categoria": str(inf.categoria)}
                )
                continue
            inferidas[campo] = str(inf.categoria)
            meta[campo] = {
                "origem": inf.origem,
                "modelo": inf.modelo,
                "data": _iso(inf.data),
                "confianca": inf.confianca,
            }
            res.reaplicadas[campo] += 1
        if inferidas:
            res.por_acao[reg.acao_id] = CamposAcao(inferidas=inferidas, inferencia=meta)
    return res


# ------------------------------------------------------------------ candidatas


class Candidata(BaseModel):
    """Ação a inferir e os campos pendentes."""

    model_config = ConfigDict(frozen=True)

    acao_id: str
    campos: frozenset[str]


class ResultadoCandidatas(BaseModel):
    candidatas: list[Candidata] = Field(default_factory=list)
    por_campo: dict[str, int] = Field(default_factory=lambda: {c: 0 for c in CAMPOS})
    sem_texto: int = 0


def candidatas(
    acoes: Sequence[AcaoVista],
    arquivo: ArquivoCategorias,
    *,
    reinferir: Collection[str] = (),
    campos: Optional[Collection[str]] = None,
    forcar: bool = False,
) -> ResultadoCandidatas:
    """Ações com campo a inferir: SRC vazio, sem registro, processo conferido e com texto (FR-003).

    Com ``reinferir`` (FR-020) só as ações listadas são consideradas e ``campos`` restringe os
    campos pedidos (padrão: ambos). Um campo já registrado só é candidato com ``forcar``:
    sem ele a reinferência apenas preenche o que falta, e nada é substituído.
    """
    registros = {r.acao_id: r for r in arquivo.registros}
    alvo = frozenset(str(i) for i in reinferir)
    permitidos = frozenset(CAMPOS) if not campos else frozenset(campos)
    res = ResultadoCandidatas()
    for acao in sorted(acoes, key=lambda a: chave_natural(a.acao_id)):
        if alvo and acao.acao_id not in alvo:
            continue
        reg = registros.get(acao.acao_id)
        if reg is not None and reg.processo != acao.processo:
            continue
        pendentes = frozenset(
            c for c in CAMPOS
            if (not alvo or c in permitidos)
            and not acao.src(c)
            and (reg is None or getattr(reg, c) is None or (bool(alvo) and forcar))
        )
        if not pendentes:
            continue
        if not (acao.titulo or acao.resumo):
            res.sem_texto += 1
            continue
        res.candidatas.append(Candidata(acao_id=acao.acao_id, campos=pendentes))
        for c in pendentes:
            res.por_campo[c] += 1
    return res


# ------------------------------------------------------------------ relatório


def construir_relatorio(
    acoes: Sequence[AcaoVista],
    reaplicacao: ResultadoReaplicar,
    cands: Optional[ResultadoCandidatas],
    *,
    quando: datetime,
    fonte: str,
) -> RelatorioExecucao:
    """Monta o :class:`RelatorioExecucao` (FR-016) de uma reaplicação/relatório."""
    sem_categoria = {c: 0 for c in CAMPOS}
    for acao in acoes:
        aplicadas = reaplicacao.por_acao.get(acao.acao_id, CamposAcao()).inferidas
        for c in CAMPOS:
            if not acao.src(c) and c not in aplicadas:
                sem_categoria[c] += 1
    return RelatorioExecucao(
        quando=quando,
        fonte=fonte,
        total_acoes=len(acoes),
        reaplicadas=dict(reaplicacao.reaplicadas),
        sem_categoria=sem_categoria,
        candidatas=len(cands.candidatas) if cands else 0,
        sem_texto=cands.sem_texto if cands else 0,
        obsoletos_src=list(reaplicacao.obsoletos_src),
        processo_divergente=list(reaplicacao.processo_divergente),
        hash_divergente=list(reaplicacao.hash_divergente),
        categoria_invalida=[dict(x) for x in reaplicacao.categoria_invalida],
        orfaos=list(reaplicacao.orfaos),
    )


# ------------------------------------------------------------------ seed


class ResultadoSeed(BaseModel):
    """Resultado do :func:`mesclar_seed`: arquivo resultante e contagens."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    arquivo: ArquivoCategorias
    acoes: int = 0                       # ações distintas com ao menos um campo válido no histórico
    campos: dict[str, int] = Field(default_factory=lambda: {c: 0 for c in CAMPOS})
    invalidas: int = 0                   # categoria fora das opções vigentes
    conflitos: int = 0                   # mesmo campo, valores diferentes
    ignoradas_src: int = 0               # campo já preenchido no SRC naquele commit
    registros_novos: int = 0
    campos_novos: int = 0                # campos gravados nesta mesclagem (novos registros incluídos)


def mesclar_seed(
    arquivo: ArquivoCategorias,
    historico: Sequence[CommitHistorico],
    opcoes: Optional[Opcoes] = None,
) -> ResultadoSeed:
    """Mescla inferências históricas: só cria registros/campos ausentes, nunca altera hash (R5).

    A ordem de ``historico`` é a precedência: commits posteriores só acrescentam campos ausentes.
    """
    opcoes = OPCOES if opcoes is None else opcoes
    registros: dict[str, RegistroCategoria] = {r.acao_id: r for r in arquivo.registros}
    res = ResultadoSeed(arquivo=arquivo)
    vistas: set[str] = set()
    vistas_campo: set[tuple[str, str]] = set()
    for commit in historico:
        for acao in commit.acoes:
            validos: dict[str, str] = {}
            for campo in CAMPOS:
                valor = acao.inferida.get(campo, "").strip()
                if not valor:
                    continue
                if acao.src.get(campo, "").strip():
                    res.ignoradas_src += 1
                    continue
                if valor not in opcoes[campo]:
                    res.invalidas += 1
                    continue
                validos[campo] = valor
            if not validos:
                continue
            if acao.acao_id not in vistas:
                vistas.add(acao.acao_id)
                res.acoes += 1
            for campo in validos:
                if (campo, acao.acao_id) not in vistas_campo:
                    vistas_campo.add((campo, acao.acao_id))
                    res.campos[campo] += 1
            existente = registros.get(acao.acao_id)
            if existente is not None and existente.processo != acao.processo:
                res.conflitos += len(validos)
                continue
            novos: dict[str, InferenciaCampo] = {}
            for campo, valor in validos.items():
                atual = getattr(existente, campo) if existente is not None else None
                if atual is not None:
                    if atual.categoria != valor:
                        res.conflitos += 1
                    continue
                novos[campo] = InferenciaCampo(
                    status="positivo", categoria=valor, motivo=None, origem="histórica",
                    modelo=None, data=commit.data, confianca=None, ref_commit=commit.ref,
                )
            if existente is None:
                if not novos:
                    continue
                registros[acao.acao_id] = RegistroCategoria(
                    acao_id=acao.acao_id,
                    processo=acao.processo,
                    hash_conteudo=hash_conteudo(acao.titulo, acao.resumo),
                    grande_area=novos.get("grande_area"),
                    area_tematica=novos.get("area_tematica"),
                )
                res.registros_novos += 1
            elif novos:
                registros[acao.acao_id] = existente.model_copy(update=novos)
            res.campos_novos += len(novos)
    res.arquivo = ArquivoCategorias(versao_schema=1, registros=list(registros.values()))
    return res


# ------------------------------------------------------------------ inferência


def resultado_para_campo(
    resposta: RespostaModelo,
    campo: str,
    min_conf: float,
    origem: Origem,
    modelo: str,
    agora: datetime,
) -> InferenciaCampo:
    """Converte a resposta do modelo no resultado persistido do ``campo`` (FR-013).

    ``INDEFINIDO`` vira ``negativo/indefinido``; confiança abaixo de ``min_conf`` vira
    ``negativo/confianca_baixa``; caso contrário é ``positivo``. O campo precisa estar na
    resposta (``ValueError`` se não estiver).
    """
    categoria = getattr(resposta, campo, None)
    confianca = getattr(resposta, f"confianca_{campo}", None)
    if categoria is None or confianca is None:
        raise ValueError(f"resposta sem o campo {campo!r}")
    comum: dict[str, Any] = dict(
        origem=origem, modelo=modelo, data=agora, confianca=confianca, ref_commit=None
    )
    # "Outros" (grande área) vira indefinido: na avaliação de 2026-12-09 o modelo o usou como
    # "saída de emergência" (5/5 respostas erradas) — melhor deixar o campo sem categoria.
    if categoria == "INDEFINIDO" or (campo == "grande_area" and categoria == "Outros"):
        return InferenciaCampo(status="negativo", categoria=None, motivo="indefinido", **comum)
    if confianca < min_conf:
        return InferenciaCampo(status="negativo", categoria=None, motivo="confianca_baixa", **comum)
    return InferenciaCampo(status="positivo", categoria=categoria, motivo=None, **comum)


class ResultadoUpsert(BaseModel):
    """Saída de :func:`upsert`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    registro: Optional[RegistroCategoria]
    alterado: bool = False
    hash_divergente: bool = False


def upsert(
    registro: Optional[RegistroCategoria],
    campo: str,
    inferencia: Optional[InferenciaCampo],
    hash_atual: str,
    *,
    acao_id: str = "",
    processo: str = "",
) -> ResultadoUpsert:
    """Grava ``inferencia`` em ``campo`` do registro (criando-o se preciso); não muta a entrada.

    O ``hash_conteudo`` do registro passa a ser ``hash_atual`` ao gravar qualquer campo; se o
    hash antigo divergia, a divergência é logada **antes** da substituição e sinalizada.
    ``inferencia=None`` (erro) mantém tudo. Só altera quando algo muda (FR-021, FR-024).
    """
    if inferencia is None:
        return ResultadoUpsert(registro=registro)
    if registro is None:
        novo = RegistroCategoria(
            acao_id=acao_id, processo=processo, hash_conteudo=hash_atual,
            grande_area=inferencia if campo == "grande_area" else None,
            area_tematica=inferencia if campo == "area_tematica" else None,
        )
        return ResultadoUpsert(registro=novo, alterado=True)
    divergente = registro.hash_conteudo != hash_atual
    if not divergente and getattr(registro, campo) == inferencia:
        return ResultadoUpsert(registro=registro)
    if divergente:
        log.warning(
            "ação %s: hash do texto mudou desde a inferência (%s -> %s); registro atualizado",
            registro.acao_id, registro.hash_conteudo, hash_atual,
        )
    novo = registro.model_copy(update={campo: inferencia, "hash_conteudo": hash_atual})
    return ResultadoUpsert(registro=novo, alterado=True, hash_divergente=divergente)
