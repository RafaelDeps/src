"""Orquestração ``extract`` -> ``transform`` -> ``load`` das categorias persistentes.

Operações sem modelo e sem rede (reaplicar, candidatas, relatório, seed) e a
inferência (``inferir``, US2), que grava o arquivo de categorias de forma atômica a
cada ação concluída. O seed só grava com ``escrever=True``.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Collection, Optional, Sequence

from . import config, extract, load, transform
from .config import MANIFESTO_PADRAO, resolver_modo
from .inferencia.base import ErroResposta
from .inferencia.cadeia import Cadeia, CadeiaEsgotada, LimiteAtingido, montar_cadeia
from .inferencia.mistral import MODELO_PADRAO as MODELO_MISTRAL_PADRAO
from .models import (
    CAMPOS,
    OPCOES,
    ArquivoCategorias,
    ArquivoCategoriasInvalido,
    RegistroCategoria,
    RelatorioExecucao,
    chave_natural,
)

log = logging.getLogger("src_etl.categorias")


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _emitir(
    rel: RelatorioExecucao, relatorio_path: Optional[Path | str], github_summary: bool
) -> None:
    if relatorio_path is not None:
        load.gravar_relatorio(relatorio_path, rel)
    if github_summary or os.environ.get("GITHUB_STEP_SUMMARY"):
        if not load.escrever_resumo_github(rel) and github_summary:
            log.warning("--github-summary pedido, mas $GITHUB_STEP_SUMMARY não está definido")


def _calcular(
    acoes_dir: Path | str, arquivo: Path | str, agora: Optional[datetime]
) -> tuple[list, transform.ResultadoReaplicar, RelatorioExecucao]:  # type: ignore[type-arg]
    acoes = extract.ler_acoes(acoes_dir)
    estado = extract.ler_arquivo(arquivo)  # levanta ArquivoCategoriasInvalido antes de qualquer escrita
    res = transform.reaplicar(acoes, estado, OPCOES)
    cands = transform.candidatas(acoes, estado)
    rel = transform.construir_relatorio(
        acoes, res, cands, quando=agora or _agora(), fonte=str(arquivo)
    )
    return acoes, res, rel


def reaplicar(
    acoes_dir: Path | str,
    arquivo: Path | str,
    *,
    relatorio_path: Optional[Path | str] = None,
    github_summary: bool = False,
    agora: Optional[datetime] = None,
) -> RelatorioExecucao:
    """Aplica as categorias persistidas às ações (sem modelo; não escreve o arquivo)."""
    acoes, res, rel = _calcular(acoes_dir, arquivo, agora)
    vazio = transform.CamposAcao()
    alteradas = 0
    for acao in acoes:
        if acao.caminho is not None and load.aplicar_acao(acao.caminho, res.por_acao.get(acao.acao_id, vazio)):
            alteradas += 1
    log.info("reaplicação: %d ação(ões) atualizada(s) de %d", alteradas, len(acoes))
    for acao_id in rel.hash_divergente:
        log.info("texto da ação %s mudou desde a inferência (hash divergente)", acao_id)
    _emitir(rel, relatorio_path, github_summary)
    return rel


def relatorio(
    acoes_dir: Path | str,
    arquivo: Path | str,
    *,
    relatorio_path: Optional[Path | str] = None,
    github_summary: bool = False,
    agora: Optional[datetime] = None,
) -> RelatorioExecucao:
    """Recalcula o relatório sobre o estado atual, sem escrever nas ações."""
    _, _, rel = _calcular(acoes_dir, arquivo, agora)
    _emitir(rel, relatorio_path, github_summary)
    return rel


def candidatas(
    acoes_dir: Path | str, arquivo: Path | str, *, github_output: bool = False
) -> transform.ResultadoCandidatas:
    """Conta as candidatas a inferência; com ``github_output`` acrescenta ``candidatas=<N>``."""
    acoes = extract.ler_acoes(acoes_dir)
    res = transform.candidatas(acoes, extract.ler_arquivo(arquivo))
    if github_output:
        destino = os.environ.get("GITHUB_OUTPUT")
        if destino:
            with open(destino, "a", encoding="utf-8") as f:
                f.write(f"candidatas={len(res.candidatas)}\n")
        else:
            log.warning("--github-output pedido, mas $GITHUB_OUTPUT não está definido")
    return res


def seed_historico(
    commits: Sequence[str],
    escrever: bool,
    *,
    arquivo: Path | str,
    repo: Optional[Path | str] = None,
) -> transform.ResultadoSeed:
    """Carga inicial a partir do git local (dry-run por padrão; grava só com ``escrever``)."""
    estado = extract.ler_arquivo(arquivo)
    historico = extract.ler_historico_git(list(commits), repo=repo)
    res = transform.mesclar_seed(estado, historico, OPCOES)
    if escrever:
        if res.campos_novos or not Path(arquivo).exists():
            load.gravar_arquivo(arquivo, res.arquivo)
        else:
            log.info("seed: nada novo a gravar em %s", arquivo)
    return res


# O hash (``sha256:`` + 64 hex, formato já exigido pelo schema) pode conter 11 dígitos seguidos
# e dispararia o falso positivo de CPF: só ele fica fora da varredura de PII. ``ref_commit`` e
# qualquer outro campo continuam auditados (um CPF casaria com o formato de ``ref_commit``).
_RE_HASH_ESTRITO = re.compile(r'("hash_conteudo":\s*)"sha256:[0-9a-f]{64}"')


def validar(arquivo: Path | str) -> ArquivoCategorias:
    """Valida schema, ordenação, unicidade, chaves permitidas e privacidade (FR-006, SC-007).

    Arquivo ausente ou vazio: aviso e conjunto vazio. Levanta ``ArquivoCategoriasInvalido``
    em qualquer violação e nunca escreve. O ``hash_conteudo`` (``^sha256:[0-9a-f]{64}$``, já
    exigido pelo schema) é excluído da varredura de PII; o restante do texto passa por ``export_json.auditar_pii``.
    """
    from ..dashboard.export_json import auditar_pii

    p = Path(arquivo)
    estado = extract.ler_arquivo(p)  # schema, versão, extra="forbid", duplicados, hash estrito
    if not p.exists() or not p.read_text(encoding="utf-8").strip():
        return estado
    texto = p.read_text(encoding="utf-8")
    ids = [r["acao_id"] for r in json.loads(texto)["registros"]]
    if ids != sorted(ids, key=chave_natural):
        raise ArquivoCategoriasInvalido(f"registros fora de ordenação em {p}")
    try:
        auditar_pii(_RE_HASH_ESTRITO.sub(r'\1"<hash>"', texto), str(p))
    except RuntimeError as exc:
        raise ArquivoCategoriasInvalido(str(exc)) from exc
    return estado


def _cadeia_padrao(modo: str, manifesto: Path | str, baixar_modelo: bool, modelo_mistral: str) -> Cadeia:
    """``ci`` = ``[llamacpp]``; ``local`` = ``[mistral, llamacpp]`` (chave via ``obter_chave_mistral``).

    Nada é iniciado nem baixado aqui: os provedores são preguiçosos e a cadeia só os inicia ao usá-los.
    """
    from .inferencia import llamacpp, mistral

    llama = llamacpp.ClassificadorLlamaCpp(
        extract.ler_manifesto(manifesto),
        origem="ci-modelo-aberto" if modo == "ci" else "modelo-local",
        baixar=baixar_modelo,
    )
    if modo == "ci":
        return montar_cadeia(modo, llamacpp=llama)  # FR-007: nunca lê a chave da Mistral
    atual = mistral.ClassificadorMistral(config.obter_chave_mistral(), modelo=modelo_mistral)
    return montar_cadeia(modo, llamacpp=llama, mistral=atual)


def _contar(destino: dict[str, dict[str, int]], origem: str, campo: str) -> None:
    por_campo = destino.setdefault(origem, {})
    por_campo[campo] = por_campo.get(campo, 0) + 1


def inferir(
    acoes_dir: Path | str,
    arquivo: Path | str,
    *,
    modo: str = "auto",
    min_conf: float = 0.6,
    manifesto: Path | str = MANIFESTO_PADRAO,
    baixar_modelo: bool = True,
    modelo_mistral: str = MODELO_MISTRAL_PADRAO,
    relatorio_path: Optional[Path | str] = None,
    github_summary: bool = False,
    agora: Optional[datetime] = None,
    cadeia: Optional[Cadeia] = None,
    limite: Optional[int] = None,
    orcamento_segundos: Optional[float] = None,
    reinferir: Collection[str] = (),
    campos: Optional[Collection[str]] = None,
    forcar: bool = False,
) -> RelatorioExecucao:
    """Infere as categorias das candidatas e as persiste (modo ``ci``/``local``/``auto``).

    ``local`` usa a cadeia ``[mistral, llamacpp]`` (``modelo_mistral`` é o modelo da Mistral); ``ci``, só o llamacpp.

    Sem candidatas nada é carregado, baixado nem iniciado. Cada ação concluída é gravada de
    forma atômica no arquivo e aplicada à ação em ``acoes_dir``; o provedor é encerrado no
    ``finally``. Falha do modelo deixa as candidatas sem categoria e não levanta exceção.

    ``limite`` conta ações tentadas (positivas, negativas e erros) e ``orcamento_segundos`` impede novas
    ações ao esgotar (FR-014). ``reinferir``/``campos``/``forcar`` (FR-020) restringem a ação e os campos;
    só ``forcar`` substitui um campo já registrado, e erro mantém o registro antigo inteiro.
    ``codigo_saida`` é 4 na falha total: ≥1 candidata e 0 respostas válidas (FR-015); resposta
    válida abaixo do limiar conta como concluída.
    """
    modo_resolvido = resolver_modo(modo)
    acoes = extract.ler_acoes(acoes_dir)
    estado = extract.ler_arquivo(arquivo)  # corrompido levanta antes de qualquer escrita
    por_id = {a.acao_id: a for a in acoes}
    for ausente in sorted(set(reinferir) - set(por_id)):
        log.warning("reinferir: ação %s não encontrada em %s", ausente, acoes_dir)
    cands = transform.candidatas(acoes, estado, reinferir=reinferir, campos=campos, forcar=forcar)
    registros: dict[str, RegistroCategoria] = {r.acao_id: r for r in estado.registros}
    inferidas: dict[str, dict[str, int]] = {}
    negativas: dict[str, dict[str, int]] = {}
    divergentes: list[str] = []
    provedores: list[dict] = []  # type: ignore[type-arg]
    tentadas = erros = validas = 0

    if cands.candidatas:
        if cadeia is None:
            cadeia = _cadeia_padrao(modo_resolvido, manifesto, baixar_modelo, modelo_mistral)
        if limite is not None:
            cadeia.limite = limite
        if orcamento_segundos is not None:
            cadeia.orcamento_segundos = orcamento_segundos
        try:
            for cand in cands.candidatas:
                acao = por_id[cand.acao_id]
                if not acao.processo:
                    log.warning("ação %s sem processo: não inferida", acao.acao_id)
                    erros += 1
                    continue
                try:
                    res = cadeia.classificar(acao.titulo, acao.resumo, cand.campos)  # type: ignore[arg-type]
                except ErroResposta as exc:
                    log.warning("ação %s: resposta inválida do modelo (%s)", acao.acao_id, exc)
                    continue
                except CadeiaEsgotada:
                    log.warning("nenhum provedor disponível; candidatas restantes não tentadas")
                    break
                except LimiteAtingido as exc:
                    log.warning("%s; candidatas restantes não tentadas", exc)
                    break
                quando = agora or _agora()
                hash_atual = transform.hash_conteudo(acao.titulo, acao.resumo)
                reg = registros.get(acao.acao_id)
                alterado = False
                limpar: list[str] = []
                for campo in (c for c in CAMPOS if c in cand.campos):
                    inf = transform.resultado_para_campo(
                        res.resposta, campo, min_conf, res.origem, res.modelo, quando
                    )
                    up = transform.upsert(
                        reg, campo, inf, hash_atual, acao_id=acao.acao_id, processo=acao.processo
                    )
                    reg, alterado = up.registro, alterado or up.alterado
                    if inf.status != "positivo":
                        limpar.append(campo)  # substituição forçada de positivo por negativo
                    if up.hash_divergente and acao.acao_id not in divergentes:
                        divergentes.append(acao.acao_id)
                    _contar(inferidas if inf.status == "positivo" else negativas, res.origem, campo)
                if reg is not None and alterado:
                    registros[acao.acao_id] = reg
                    load.gravar_arquivo(
                        arquivo, ArquivoCategorias(versao_schema=1, registros=list(registros.values()))
                    )
                    aplicar = transform.reaplicar(
                        [acao], ArquivoCategorias(versao_schema=1, registros=[reg]), OPCOES
                    ).por_acao.get(acao.acao_id, transform.CamposAcao())
                    if acao.caminho is not None:
                        load.aplicar_acao(acao.caminho, aplicar, limpar=limpar)
        finally:
            tentadas, erros = tentadas + cadeia.tentadas, erros + cadeia.erros
            validas = cadeia.validas
            provedores = cadeia.estados()
            cadeia.encerrar()

    final = ArquivoCategorias(versao_schema=1, registros=list(registros.values()))
    reaplicacao = transform.reaplicar(acoes, final, OPCOES)
    rel = transform.construir_relatorio(
        acoes, reaplicacao, cands, quando=agora or _agora(), fonte=str(arquivo)
    )
    rel.inferidas_agora, rel.negativas_agora = inferidas, negativas
    rel.tentadas, rel.erros, rel.provedores = tentadas, erros, provedores
    if cands.candidatas and validas == 0 and limite != 0:
        rel.codigo_saida = 4
        log.error("falha total de inferência: %d candidata(s), nenhuma resposta válida", len(cands.candidatas))
    rel.hash_divergente = sorted({*rel.hash_divergente, *divergentes}, key=transform.chave_natural)
    log.info("inferência: %d candidata(s), %d tentada(s), %d erro(s)", len(cands.candidatas), tentadas, erros)
    _emitir(rel, relatorio_path, github_summary)
    return rel


@dataclass
class ResultadoPoda:
    """O que ``podar`` removeu (ou removeria, em dry-run)."""

    invalidas: list[tuple[str, str]] = field(default_factory=list)  # (acao_id, campo)
    orfaos: list[str] = field(default_factory=list)                 # acao_id
    registros_removidos: list[str] = field(default_factory=list)    # registros que ficaram sem campos
    escrito: bool = False


def podar(
    arquivo: Path | str,
    *,
    acoes_dir: Path | str,
    invalidas: bool = False,
    orfaos: bool = False,
    escrever: bool = False,
) -> ResultadoPoda:
    """Remove do arquivo categorias inválidas e/ou registros órfãos (FR-017, FR-021).

    ``invalidas``: campos **positivos** cuja categoria saiu das opções vigentes (o registro some se
    ficar sem campos); ``orfaos``: registros cuja ação não existe mais em ``acoes_dir``. Única operação
    que remove algo; dry-run por padrão (só grava com ``escrever`` e só se algo mudar).
    """
    estado = extract.ler_arquivo(arquivo)  # corrompido levanta antes de qualquer escrita
    res = ResultadoPoda()
    ausentes = (
        {r.acao_id for r in estado.registros} - {a.acao_id for a in extract.ler_acoes(acoes_dir)}
        if orfaos else set()
    )
    restantes: list[RegistroCategoria] = []
    for reg in estado.registros:
        if reg.acao_id in ausentes:
            res.orfaos.append(reg.acao_id)
            continue
        if invalidas:
            retirar = {
                c: None for c in CAMPOS
                if (inf := getattr(reg, c)) is not None
                and inf.status == "positivo"
                and inf.categoria not in OPCOES[c]
            }
            if retirar:
                res.invalidas.extend((reg.acao_id, c) for c in retirar)
                if all(getattr(reg, c) is None or c in retirar for c in CAMPOS):
                    res.registros_removidos.append(reg.acao_id)
                    continue
                reg = reg.model_copy(update=retirar)
        restantes.append(reg)
    res.orfaos.sort(key=chave_natural)
    if escrever and (res.invalidas or res.orfaos):
        load.gravar_arquivo(arquivo, ArquivoCategorias(versao_schema=1, registros=restantes))
        res.escrito = True
    log.info(
        "poda%s: %d campo(s) inválido(s), %d órfão(s), %d registro(s) sem campos",
        "" if escrever else " (dry-run)", len(res.invalidas), len(res.orfaos), len(res.registros_removidos),
    )
    return res
