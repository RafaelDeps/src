"""Schemas pydantic e constantes das categorias persistentes (data-model.md).

Nenhum schema persistido tem lugar para título, resumo ou participantes
(``extra="forbid"``): o texto da ação só entra no arquivo como ``hash_conteudo``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, get_args
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

# Área temática principal: conjunto fechado do dropdown do SRC (extensão).
AREAS_TEMATICAS: list[str] = [
    "Comunicação", "Cultura", "Direitos Humanos e Justiça", "Educação",
    "Meio Ambiente", "Saúde", "Tecnologia e Produção", "Trabalho",
]

# Grande área do conhecimento: tabela CNPq.
GRANDES_AREAS: list[str] = [
    "Ciências Exatas e da Terra", "Ciências Biológicas", "Engenharias",
    "Ciências da Saúde", "Ciências Agrárias", "Ciências Sociais Aplicadas",
    "Ciências Humanas", "Linguística, Letras e Artes", "Outros",
]

Origem = Literal["histórica", "provedor-atual", "modelo-local", "ci-modelo-aberto"]
Campo = Literal["grande_area", "area_tematica"]
CAMPOS: tuple[Campo, ...] = get_args(Campo)

# campo lógico -> chave no JSON da ação (SRC)
CHAVE_SRC: dict[str, str] = {
    "grande_area": "Grande área conhecimento",
    "area_tematica": "Área temática principal",
}
# campo lógico -> chave inferida no JSON da ação
CHAVE_INFERIDA: dict[str, str] = {c: f"{k} (inferida)" for c, k in CHAVE_SRC.items()}
# campo lógico -> opções válidas
OPCOES: dict[str, list[str]] = {
    "grande_area": GRANDES_AREAS,
    "area_tematica": AREAS_TEMATICAS,
}

_RE_HASH = r"^sha256:[0-9a-f]{64}$"
_RE_COMMIT = r"^[0-9a-f]{7,40}$"


class ArquivoCategoriasInvalido(Exception):
    """Arquivo de categorias corrompido, com schema inválido ou versão desconhecida."""


class ErroGit(Exception):
    """Falha ao ler o histórico git (commit inexistente ou erro do ``git``)."""


class AcoesIlegiveis(Exception):
    """Alguma ação em ``data/serra`` não pôde ser lida."""


def chave_natural(acao_id: str) -> tuple[int, int, str]:
    """Ordenação estável: ids numéricos (por valor) antes dos não numéricos."""
    return (0, int(acao_id), "") if acao_id.isdigit() else (1, 0, acao_id)


def _utc(valor: datetime) -> datetime:
    if valor.tzinfo is None:
        return valor.replace(tzinfo=timezone.utc)
    return valor.astimezone(timezone.utc)


class InferenciaCampo(BaseModel):
    """Resultado persistido para um campo de uma ação."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["positivo", "negativo"]
    categoria: Optional[str]
    motivo: Optional[Literal["indefinido", "confianca_baixa"]]
    origem: Origem
    modelo: Optional[str]
    data: datetime
    confianca: Optional[float] = Field(ge=0, le=1)
    ref_commit: Optional[str] = Field(pattern=_RE_COMMIT)

    @field_validator("data")
    @classmethod
    def _data_utc(cls, v: datetime) -> datetime:
        return _utc(v).replace(microsecond=0)

    @field_serializer("data")
    def _serializa_data(self, v: datetime) -> str:
        return _utc(v).strftime("%Y-%m-%dT%H:%M:%SZ")

    @model_validator(mode="after")
    def _invariantes(self) -> "InferenciaCampo":
        if self.status == "positivo":
            if not self.categoria or self.motivo is not None:
                raise ValueError("positivo exige categoria e motivo nulo")
        else:
            if self.categoria is not None or self.motivo is None:
                raise ValueError("negativo exige motivo e categoria nula")
        if self.origem == "histórica":
            if self.status != "positivo":
                raise ValueError("histórica só pode ser positiva")
            if self.confianca is not None or self.modelo is not None:
                raise ValueError("histórica não tem confianca nem modelo")
            if not self.ref_commit:
                raise ValueError("histórica exige ref_commit")
        else:
            if self.confianca is None or not self.modelo:
                raise ValueError("origem não histórica exige confianca e modelo")
        return self


class RegistroCategoria(BaseModel):
    """Um registro por ação (chave ``acao_id``)."""

    model_config = ConfigDict(extra="forbid")

    acao_id: str
    processo: str
    hash_conteudo: str = Field(pattern=_RE_HASH)
    grande_area: Optional[InferenciaCampo]
    area_tematica: Optional[InferenciaCampo]

    @field_validator("acao_id", "processo")
    @classmethod
    def _nao_vazio(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("não pode ser vazio")
        return v

    @model_validator(mode="after")
    def _algum_campo(self) -> "RegistroCategoria":
        if self.grande_area is None and self.area_tematica is None:
            raise ValueError("ao menos um campo deve estar preenchido")
        return self


class ArquivoCategorias(BaseModel):
    """Conteúdo de ``estado/categorias_inferidas.json``."""

    model_config = ConfigDict(extra="forbid")

    versao_schema: Literal[1]
    registros: list[RegistroCategoria]

    @model_validator(mode="after")
    def _unicos_e_ordenados(self) -> "ArquivoCategorias":
        ids = [r.acao_id for r in self.registros]
        if len(set(ids)) != len(ids):
            raise ValueError("acao_id duplicado")
        self.registros = sorted(self.registros, key=lambda r: chave_natural(r.acao_id))
        return self


GrandeAreaResposta = Literal[  # type: ignore[valid-type]
    "Ciências Exatas e da Terra", "Ciências Biológicas", "Engenharias",
    "Ciências da Saúde", "Ciências Agrárias", "Ciências Sociais Aplicadas",
    "Ciências Humanas", "Linguística, Letras e Artes", "Outros", "INDEFINIDO",
]
AreaTematicaResposta = Literal[
    "Comunicação", "Cultura", "Direitos Humanos e Justiça", "Educação",
    "Meio Ambiente", "Saúde", "Tecnologia e Produção", "Trabalho", "INDEFINIDO",
]


class RespostaModelo(BaseModel):
    """Resposta de um classificador (campos presentes só se foram pedidos)."""

    model_config = ConfigDict(extra="ignore")

    grande_area: Optional[GrandeAreaResposta] = None
    confianca_grande_area: Optional[float] = Field(default=None, ge=0, le=1)
    area_tematica: Optional[AreaTematicaResposta] = None
    confianca_area_tematica: Optional[float] = Field(default=None, ge=0, le=1)


class AcaoVista(BaseModel):
    """Projeção somente leitura de ``acao_*.json`` (não persistida)."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    acao_id: str
    processo: str
    titulo: str
    resumo: str
    ga_src: str
    at_src: str
    caminho: Optional[Path] = None

    def src(self, campo: str) -> str:
        return self.ga_src if campo == "grande_area" else self.at_src


class RelatorioExecucao(BaseModel):
    """Relatório de uma execução (FR-016)."""

    quando: datetime
    fonte: str
    total_acoes: int = 0
    reaplicadas: dict[str, int] = Field(
        default_factory=lambda: {"grande_area": 0, "area_tematica": 0}
    )
    inferidas_agora: dict[str, dict[str, int]] = Field(default_factory=dict)
    negativas_agora: dict[str, dict[str, int]] = Field(default_factory=dict)
    sem_categoria: dict[str, int] = Field(
        default_factory=lambda: {"grande_area": 0, "area_tematica": 0}
    )
    candidatas: int = 0
    tentadas: int = 0
    erros: int = 0
    sem_texto: int = 0
    obsoletos_src: list[str] = Field(default_factory=list)
    processo_divergente: list[str] = Field(default_factory=list)
    hash_divergente: list[str] = Field(default_factory=list)
    categoria_invalida: list[dict[str, str]] = Field(default_factory=list)
    orfaos: list[str] = Field(default_factory=list)
    provedores: list[dict[str, Any]] = Field(default_factory=list)
    codigo_saida: int = 0

    @field_serializer("quando")
    def _serializa_quando(self, v: datetime) -> str:
        return _utc(v).strftime("%Y-%m-%dT%H:%M:%SZ")


class AcaoHistorica(BaseModel):
    """Ação lida de um commit antigo (``docs/api/acoes/<id>.json``), só para o seed."""

    model_config = ConfigDict(frozen=True)

    acao_id: str
    processo: str
    titulo: str
    resumo: str
    src: dict[str, str] = Field(default_factory=dict)       # campo -> valor do SRC no commit
    inferida: dict[str, str] = Field(default_factory=dict)  # campo -> categoria inferida no commit


class CommitHistorico(BaseModel):
    """Um commit lido pelo seed: referência curta, data (UTC) e ações."""

    model_config = ConfigDict(frozen=True)

    ref: str
    data: datetime
    acoes: list[AcaoHistorica]


# ------------------------------------------------------------------ manifesto do modelo aberto

_RE_SHA256 = r"^[0-9a-f]{64}$"
_LICENCAS_PERMISSIVAS = ("Apache-2.0", "MIT")
_SEGMENTOS_MOVEIS = frozenset({"main", "master", "latest", "head"})


class ManifestoInvalido(Exception):
    """``config/modelo-aberto.json`` ausente, ilegível ou inválido."""


def url_fixada(url: str) -> bool:
    """``True`` se a URL usa revisão/tag fixa (nenhum segmento ``main``/``latest``/...)."""
    segmentos = {s.lower() for s in urlsplit(str(url)).path.split("/") if s}
    return not (segmentos & _SEGMENTOS_MOVEIS)


def _url_validada(valor: str) -> str:
    partes = urlsplit(valor)
    if partes.scheme != "https" or not partes.netloc:
        raise ValueError("a URL deve ser https")
    if not url_fixada(valor):
        raise ValueError("URL não fixada: use revisão/tag imutável (nada de main/latest)")
    return valor


class ParteEspelho(BaseModel):
    """Uma parte de um espelho (a ordem da lista é a ordem de concatenação)."""

    model_config = ConfigDict(extra="forbid")

    url: str
    sha256: str = Field(pattern=_RE_SHA256)

    _url = field_validator("url")(lambda cls, v: _url_validada(v))  # noqa: E731


class Espelho(BaseModel):
    """Fonte alternativa do artefato, em partes cuja concatenação é o arquivo inteiro."""

    model_config = ConfigDict(extra="forbid")

    partes: list[ParteEspelho] = Field(min_length=1)


class ArtefatoManifesto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arquivo: str
    tamanho: int = Field(gt=0)
    sha256: str = Field(pattern=_RE_SHA256)
    licenca: str
    url: str
    espelhos: list[Espelho] = Field(default_factory=list)

    _url = field_validator("url")(lambda cls, v: _url_validada(v))  # noqa: E731

    @field_validator("licenca")
    @classmethod
    def _licenca_permissiva(cls, v: str) -> str:
        if v not in _LICENCAS_PERMISSIVAS:
            raise ValueError(f"licença não permitida: {v!r} (aceitas: {', '.join(_LICENCAS_PERMISSIVAS)})")
        return v


class ModeloAbertoManifesto(ArtefatoManifesto):
    """Pesos GGUF (``modelo`` do manifesto)."""

    id_registro: str
    repo: str
    revisao: str


class RuntimeManifesto(ArtefatoManifesto):
    """Binário do ``llama-server`` (``runtime`` do manifesto)."""

    nome: str
    build: str


class ParametrosModelo(BaseModel):
    """Parâmetros de geração e timeouts."""

    model_config = ConfigDict(extra="forbid")

    ctx: int = Field(default=4096, gt=0)
    temperatura: float = Field(default=0, ge=0)
    seed: int = 42
    max_tokens: int = Field(default=128, gt=0)
    threads: Optional[int] = Field(default=None, gt=0)
    timeout_requisicao_s: float = Field(default=180, gt=0)
    timeout_carga_s: float = Field(default=120, gt=0)
    max_chars_resumo: int = Field(default=2000, gt=0)


class ManifestoModelo(BaseModel):
    """Conteúdo de ``config/modelo-aberto.json`` (data-model.md §ManifestoModelo)."""

    model_config = ConfigDict(extra="forbid")

    versao_manifesto: Literal[1]
    modelo: ModeloAbertoManifesto
    runtime: RuntimeManifesto
    parametros: ParametrosModelo = Field(default_factory=ParametrosModelo)
