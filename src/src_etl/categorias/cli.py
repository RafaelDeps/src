"""CLI ``src-etl-categorias``: esqueleto com subcomandos registráveis.

Códigos de saída: 0 sucesso, 1 erro inesperado, 2 uso inválido, 3 erro de
arquivo (corrompido, schema inválido, ações ilegíveis, manifesto inválido, falha de
gravação ou de download do modelo), 4 falha total de inferência, 5 erro do git no ``seed-historico``. Os subcomandos são registrados com :func:`registrar`.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import extract, pipeline
from .config import (
    ACOES_PADRAO,
    ARQUIVO_PADRAO,
    MANIFESTO_PADRAO,
    RELATORIO_PADRAO,
    dir_cache,
    resolver_modo,
)
from .inferencia import modelo as modelo_mod
from .inferencia.base import ErroIndisponivel
from .inferencia.mistral import MODELO_PADRAO as MODELO_MISTRAL_PADRAO
from .models import (
    CAMPOS,
    AcoesIlegiveis,
    ArquivoCategoriasInvalido,
    ErroGit,
    ManifestoInvalido,
    RelatorioExecucao,
)

COMMITS_SEED_PADRAO: list[str] = ["6240c302"]

log = logging.getLogger("src_etl.categorias")

Executar = Callable[[argparse.Namespace], int]
Configurar = Optional[Callable[[argparse.ArgumentParser], None]]


@dataclass(frozen=True)
class _Subcomando:
    ajuda: str
    configurar: Configurar
    executar: Executar


_SUBCOMANDOS: dict[str, _Subcomando] = {}


def registrar(nome: str, ajuda: str, configurar: Configurar, executar: Executar) -> None:
    """Registra um subcomando (``configurar`` adiciona suas opções ao parser)."""
    _SUBCOMANDOS[nome] = _Subcomando(ajuda, configurar, executar)


def _opcoes_comuns(p: argparse.ArgumentParser, *, subparser: bool) -> None:
    # Nos subparsers o padrão é SUPPRESS para não sobrescrever valores do parser principal.
    def d(valor: object) -> object:
        return argparse.SUPPRESS if subparser else valor

    p.add_argument("--acoes", type=Path, default=d(ACOES_PADRAO),
                   help="diretório com acao_*.json (padrão: data/serra)")
    p.add_argument("--arquivo", type=Path, default=d(ARQUIVO_PADRAO),
                   help="arquivo de categorias persistidas")
    p.add_argument("--relatorio", type=Path, default=d(RELATORIO_PADRAO),
                   help="onde gravar o relatório da execução")
    p.add_argument("--github-summary", action="store_true", default=d(False),
                   help="acrescenta o relatório em Markdown ao $GITHUB_STEP_SUMMARY")
    p.add_argument("-v", "--verbose", action="store_true", default=d(False),
                   help="log em nível DEBUG")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="src-etl-categorias", description=__doc__.splitlines()[0])
    _opcoes_comuns(p, subparser=False)
    subs = p.add_subparsers(dest="subcomando", required=True, metavar="SUBCOMANDO")
    for nome, sc in _SUBCOMANDOS.items():
        sp = subs.add_parser(nome, help=sc.ajuda)
        _opcoes_comuns(sp, subparser=True)
        if sc.configurar:
            sc.configurar(sp)
        sp.set_defaults(_executar=sc.executar)
    return p


def _configurar_log(verbose: bool) -> None:
    for h in list(log.handlers):
        log.removeHandler(h)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("[src_etl.categorias] %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.DEBUG if verbose else logging.INFO)


# ------------------------------------------------------------------ subcomandos (US1)
# Saída de CLI (stdout) usa print; logs vão para stderr via logging.


def _linha_reaplicadas(r: RelatorioExecucao) -> str:
    return (
        f"reaplicadas: grande_área={r.reaplicadas['grande_area']} "
        f"área_temática={r.reaplicadas['area_tematica']} | "
        f"divergências={len(r.processo_divergente) + len(r.hash_divergente)} | "
        f"inválidas={len(r.categoria_invalida)}"
    )


def _cmd_reaplicar(args: argparse.Namespace) -> int:
    rel = pipeline.reaplicar(
        args.acoes, args.arquivo, relatorio_path=args.relatorio, github_summary=args.github_summary
    )
    print(_linha_reaplicadas(rel))
    return 0


def _cmd_candidatas(args: argparse.Namespace) -> int:
    res = pipeline.candidatas(args.acoes, args.arquivo, github_output=args.github_output)
    print(
        f"candidatas={len(res.candidatas)} (grande_área={res.por_campo['grande_area']}, "
        f"área_temática={res.por_campo['area_tematica']}, sem_texto={res.sem_texto})"
    )
    if args.listar:
        for c in res.candidatas:
            print(f"{c.acao_id} {','.join(k for k in CAMPOS if k in c.campos)}")
    return 0


def _cmd_relatorio(args: argparse.Namespace) -> int:
    rel = pipeline.relatorio(
        args.acoes, args.arquivo, relatorio_path=args.relatorio, github_summary=args.github_summary
    )
    if args.json:
        print(rel.model_dump_json(indent=2))
        return 0
    print(_linha_reaplicadas(rel))
    print(f"total_acoes={rel.total_acoes} candidatas={rel.candidatas} sem_texto={rel.sem_texto}")
    print(f"sem_categoria: grande_área={rel.sem_categoria['grande_area']} "
          f"área_temática={rel.sem_categoria['area_tematica']}")
    for nome in ("obsoletos_src", "processo_divergente", "hash_divergente", "orfaos"):
        print(f"{nome}={len(getattr(rel, nome))}")
    print(f"categoria_invalida={len(rel.categoria_invalida)}")
    return 0


def _cmd_seed(args: argparse.Namespace) -> int:
    commits = args.commit or COMMITS_SEED_PADRAO
    try:
        res = pipeline.seed_historico(commits, args.escrever, arquivo=args.arquivo)
    except ErroGit as exc:
        log.error("%s", exc)
        return 5
    print(
        f"seed-historico ({'gravado' if args.escrever else 'dry-run'}): ações={res.acoes} "
        f"grande_área={res.campos['grande_area']} área_temática={res.campos['area_tematica']} | "
        f"inválidas={res.invalidas} | conflitos={res.conflitos} | "
        f"novos: registros={res.registros_novos} campos={res.campos_novos}"
    )
    return 0


def _linha_inferidas(r: RelatorioExecucao) -> str:
    def total(d: dict[str, dict[str, int]], campo: str) -> int:
        return sum(por_campo.get(campo, 0) for por_campo in d.values())

    origens = sorted({*r.inferidas_agora, *r.negativas_agora}) or ["-"]
    negativas = sum(total(r.negativas_agora, c) for c in CAMPOS)
    return (
        f"inferidas: grande_área={total(r.inferidas_agora, 'grande_area')} "
        f"área_temática={total(r.inferidas_agora, 'area_tematica')} | negativas={negativas} | "
        f"erros={r.erros} | tentadas={r.tentadas}/{r.candidatas} | origem={','.join(origens)}"
    )


def _cmd_inferir(args: argparse.Namespace) -> int:
    rel = pipeline.inferir(
        args.acoes,
        args.arquivo,
        modo=resolver_modo(args.modo),
        min_conf=args.min_conf,
        manifesto=args.manifesto,
        baixar_modelo=not args.sem_baixar_modelo,
        modelo_mistral=args.model,
        relatorio_path=args.relatorio,
        github_summary=args.github_summary,
        limite=args.limite,
        orcamento_segundos=args.orcamento_segundos,
        reinferir=args.reinferir,
        campos=None if args.campo in (None, "ambos") else [args.campo],
        forcar=args.forcar,
    )
    print(_linha_inferidas(rel))
    return rel.codigo_saida


def _inteiro_positivo(valor: str) -> int:
    n = int(valor)
    if n < 0:
        raise argparse.ArgumentTypeError("deve ser >= 0")
    return n


def _segundos_positivos(valor: str) -> float:
    n = float(valor)
    if n < 0:
        raise argparse.ArgumentTypeError("deve ser >= 0")
    return n


def _cfg_inferir_base(p: argparse.ArgumentParser) -> None:
    p.add_argument("--modo", choices=["auto", "local", "ci"], default="auto",
                   help="auto = ci se GITHUB_ACTIONS=true, senão local (padrão: auto)")
    p.add_argument("--min-conf", type=float, default=0.6, help="confiança mínima para positivo (0.6)")
    p.add_argument("--model", default=MODELO_MISTRAL_PADRAO,
                   help="modelo do provedor atual (Mistral), no modo local (padrão: mistral-small-latest)")
    p.add_argument("--manifesto", type=Path, default=MANIFESTO_PADRAO,
                   help="manifesto do modelo aberto (config/modelo-aberto.json)")
    p.add_argument("--sem-baixar-modelo", action="store_true",
                   help="não baixa runtime nem pesos; ausentes, o modelo local fica indisponível")
    p.add_argument("--limite", type=_inteiro_positivo, default=None, metavar="N",
                   help="máximo de ações tentadas (positivas, negativas e erros contam; padrão: sem limite)")
    p.add_argument("--orcamento-segundos", type=_segundos_positivos, default=None, metavar="S",
                   help="ao esgotar, não inicia novas ações, salva e encerra (padrão: sem limite)")
    p.add_argument("--campo", choices=["grande_area", "area_tematica", "ambos"], default="ambos",
                   help="restringe os campos da reinferência (padrão: ambos)")


def _cfg_inferir(p: argparse.ArgumentParser) -> None:
    _cfg_inferir_base(p)
    p.add_argument("--reinferir", nargs="+", action="extend", default=[], metavar="ACAO_ID",
                   help="acao_ids a reinferir; só são substituídos campos já registrados com --forcar")
    p.add_argument("--forcar", action="store_true",
                   help="permite substituir campos já registrados (com --reinferir)")


def _cmd_reinferir(args: argparse.Namespace) -> int:
    args.reinferir, args.forcar = list(args.acao), True
    return _cmd_inferir(args)


def _cfg_reinferir(p: argparse.ArgumentParser) -> None:
    _cfg_inferir_base(p)
    p.add_argument("--acao", action="append", required=True, metavar="ACAO_ID",
                   help="ação a reinferir (repetível)")


def _cmd_podar(args: argparse.Namespace) -> int:
    res = pipeline.podar(
        args.arquivo, acoes_dir=args.acoes, invalidas=args.invalidas, orfaos=args.orfaos,
        escrever=args.escrever,
    )
    print(
        f"podar ({'gravado' if args.escrever else 'dry-run'}): inválidas={len(res.invalidas)} "
        f"órfãos={len(res.orfaos)} registros_removidos={len(res.registros_removidos)}"
    )
    return 0


def _cfg_podar(p: argparse.ArgumentParser) -> None:
    p.add_argument("--invalidas", action="store_true",
                   help="remove campos positivos com categoria fora das opções vigentes")
    p.add_argument("--orfaos", action="store_true", help="remove registros de ações ausentes")
    p.add_argument("--escrever", action="store_true", help="grava o arquivo (padrão: dry-run)")


def _cmd_modelo(args: argparse.Namespace) -> int:
    if args.acao_modelo == "caminho":
        print(dir_cache())
        return 0
    manifesto = extract.ler_manifesto(args.manifesto)
    if args.acao_modelo == "verificar":
        problemas = modelo_mod.verificar(manifesto)
        for p in problemas:
            log.error("%s", p)
        if problemas:
            return 3
        print("modelo e runtime verificados (SHA-256 conferido)")
        return 0
    try:
        c = modelo_mod.garantir(manifesto, baixar=True)
    except ErroIndisponivel as exc:
        log.error("%s", exc)
        return 3
    print(f"modelo={c.gguf} runtime={c.servidor}")
    return 0


def _cfg_modelo(p: argparse.ArgumentParser) -> None:
    acoes = p.add_subparsers(dest="acao_modelo", required=True, metavar="AÇÃO")
    for nome, ajuda in (
        ("baixar", "baixa runtime e pesos para o cache, com SHA-256 conferido"),
        ("verificar", "recalcula os SHA-256 do cache (3 se ausente ou divergente)"),
        ("caminho", "imprime o diretório de cache"),
    ):
        sp = acoes.add_parser(nome, help=ajuda)
        if nome != "caminho":
            sp.add_argument("--manifesto", type=Path, default=MANIFESTO_PADRAO,
                            help="manifesto do modelo aberto (config/modelo-aberto.json)")


registrar("reaplicar", "aplica as categorias persistidas às ações (sem modelo)", None, _cmd_reaplicar)


def _cmd_validar(args: argparse.Namespace) -> int:
    estado = pipeline.validar(args.arquivo)  # ArquivoCategoriasInvalido vira 3 em main()
    print(f"categorias válidas: registros={len(estado.registros)}")
    return 0


def _cfg_candidatas(p: argparse.ArgumentParser) -> None:
    p.add_argument("--listar", action="store_true", help="imprime 'acao_id campos' por candidata")
    p.add_argument("--github-output", action="store_true",
                   help="acrescenta candidatas=<N> ao $GITHUB_OUTPUT")


def _cfg_relatorio(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="imprime o relatório em JSON")


def _cfg_seed(p: argparse.ArgumentParser) -> None:
    p.add_argument("--commit", action="append", default=None, metavar="COMMIT",
                   help="commit de origem (repetível; a ordem é a precedência; padrão 6240c302)")
    p.add_argument("--escrever", action="store_true", help="grava o arquivo (padrão: dry-run)")


registrar("candidatas", "conta/lista as ações candidatas a inferência", _cfg_candidatas, _cmd_candidatas)
registrar("relatorio", "recalcula o relatório sobre o estado atual", _cfg_relatorio, _cmd_relatorio)
registrar("seed-historico", "carga inicial a partir do histórico git local", _cfg_seed, _cmd_seed)
registrar("inferir", "infere categorias das candidatas com o modelo aberto", _cfg_inferir, _cmd_inferir)
registrar("reinferir", "reinfere ações (atalho de inferir --reinferir … --forcar)", _cfg_reinferir, _cmd_reinferir)
registrar("podar", "remove categorias inválidas e/ou registros órfãos (dry-run por padrão)", _cfg_podar, _cmd_podar)
registrar("validar", "valida schema, ordenação, unicidade e privacidade do arquivo", None, _cmd_validar)
registrar("modelo", "gerencia o cache do modelo aberto e do runtime", _cfg_modelo, _cmd_modelo)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Ponto de entrada; devolve o código de saída."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse: 2 em uso inválido, 0 em --help
        return exc.code if isinstance(exc.code, int) else 2
    _configurar_log(args.verbose)
    try:
        return int(args._executar(args))
    except (ArquivoCategoriasInvalido, AcoesIlegiveis, ManifestoInvalido, OSError) as exc:
        log.error("%s", exc)
        return 3
    except Exception as exc:  # noqa: BLE001 - fronteira da CLI
        log.error("erro inesperado: %s", exc)
        log.debug("detalhes do erro", exc_info=True)
        return 1


def main_enrich(argv: Optional[Sequence[str]] = None) -> int:
    """``src-etl-enrich``: alias de ``src-etl-categorias inferir``."""
    return main(["inferir", *(sys.argv[1:] if argv is None else argv)])


if __name__ == "__main__":
    sys.exit(main())
