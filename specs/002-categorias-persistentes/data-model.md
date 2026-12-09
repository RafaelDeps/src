# Phase 1 — Data Model: Categorias inferidas persistentes

Entidades derivadas dos FR-001…FR-024 e das clarificações de 2026-12-09. Todas as entidades persistidas ou
trocadas com modelos são **schemas pydantic v2** em `src/src_etl/categorias/models.py` (constituição IV). As
decisões de formato estão justificadas em [`research.md`](./research.md) (R1–R8).

---

## Constantes: `OpcoesValidas`

Conjuntos fechados (movidos de `etl/enriquecer.py` para `categorias/models.py`; `enriquecer.py` os
reexporta por compatibilidade).

| Campo lógico | Chave na ação (SRC) | Chave inferida na ação | Opções |
|---|---|---|---|
| `grande_area` | `Grande área conhecimento` | `Grande área conhecimento (inferida)` | 9 da tabela CNPq: Ciências Exatas e da Terra, Ciências Biológicas, Engenharias, Ciências da Saúde, Ciências Agrárias, Ciências Sociais Aplicadas, Ciências Humanas, Linguística, Letras e Artes, Outros |
| `area_tematica` | `Área temática principal` | `Área temática principal (inferida)` | 8 de extensão: Comunicação, Cultura, Direitos Humanos e Justiça, Educação, Meio Ambiente, Saúde, Tecnologia e Produção, Trabalho |

`INDEFINIDO` é um valor de resposta do modelo, **nunca** de categoria persistida positiva.

---

## Entidade: `Origem` (enum)

`"histórica" | "provedor-atual" | "modelo-local" | "ci-modelo-aberto"`. O valor é serializado
literalmente (UTF-8; `ensure_ascii=False`).

| Valor | Quando |
|---|---|
| `histórica` | carga inicial do git (R5) |
| `provedor-atual` | resposta da API da Mistral (só fora do CI) |
| `modelo-local` | modelo aberto executado fora do CI (fallback) |
| `ci-modelo-aberto` | modelo aberto executado no runner do CI |

---

## Entidade: `InferenciaCampo`

Resultado persistido para **um** campo de **uma** ação.

| Campo | Tipo | Regras |
|---|---|---|
| `status` | `"positivo" \| "negativo"` | obrigatório |
| `categoria` | `str \| None` | **obrigatório e ∈ opções vigentes** se `positivo` (validado na escrita; na leitura, categoria fora das opções é aceita pelo schema mas marcada como **inválida** e não aplicada, FR-017); **deve ser `None`** se `negativo` |
| `motivo` | `"indefinido" \| "confianca_baixa" \| None` | obrigatório se `negativo`; `None` se `positivo` |
| `origem` | `Origem` | obrigatório |
| `modelo` | `str \| None` | identificador exato (p.ex. `Qwen/Qwen3-4B-GGUF@bc640142…:Qwen3-4B-Q4_K_M.gguf`, ou o `model` devolvido pela Mistral, como `mistral-small-2506`); `None` **só** se `origem == histórica` |
| `data` | `datetime` (UTC, serializado ISO 8601 `YYYY-MM-DDTHH:MM:SSZ`) | obrigatório; na `histórica`, é a data do commit |
| `confianca` | `float \| None` em `[0, 1]` | `None` **só** se `origem == histórica`; nos demais, obrigatório |
| `ref_commit` | `str \| None` | hash curto (7–40 hex) obrigatório se `histórica`; `None` nos demais |

**Invariantes** (validadores pydantic `model_validator(mode="after")`):
- `positivo` ⇒ `categoria` ≠ `None` e `motivo` = `None`; `negativo` ⇒ `categoria` = `None` e `motivo` ≠ `None`.
- `histórica` ⇒ `status == positivo`, `confianca is None`, `modelo is None`, `ref_commit` presente.
- não-`histórica` ⇒ `confianca` presente e `modelo` presente. Um `positivo` não histórico tem
  `confianca ≥ min_conf vigente na escrita`; isso é regra do transform, não do schema, porque o limiar é
  configurável.

---

## Entidade: `RegistroCategoria`

Um registro por ação; chave primária `acao_id`.

| Campo | Tipo | Regras |
|---|---|---|
| `acao_id` | `str` | não vazio, `strip()`; único no arquivo |
| `processo` | `str` | não vazio; usado só para conferência (FR-006) |
| `hash_conteudo` | `str` | obrigatório, `^sha256:[0-9a-f]{64}$`; **um único hash por registro**: o hash de título+resumo do texto da **última inferência do registro** (FR-024). Regras abaixo |
| `grande_area` | `InferenciaCampo \| None` | `None` = nunca tentado para este campo |
| `area_tematica` | `InferenciaCampo \| None` | idem |

**Invariantes**: ao menos um dos dois campos ≠ `None`. `model_config = {"extra": "forbid"}`, então
**nenhum** campo extra é aceito. É a trava de privacidade do FR-006/SC-007: título, resumo e participantes
não têm onde entrar.

**Ciclo de vida do `hash_conteudo`** (FR-024):

| Evento | Efeito no hash do registro |
|---|---|
| seed histórico cria o registro | calculado com título+resumo **do commit de maior precedência** que cria o registro; campos acrescentados de commits de menor precedência não o alteram |
| primeira inferência de qualquer campo cria o registro | hash do texto atual da ação |
| inferência de outro campo, ou reinferência forçada, grava resultado (positivo **ou** negativo) | **substituído** pelo hash do texto atual da ação |
| reinferência que termina em erro | inalterado (registro antigo intacto) |
| `reaplicar`, `relatorio`, `validar`, `candidatas` | inalterado (essas operações nunca escrevem o arquivo) |

**Consequência dos campos inferidos em datas diferentes**: o hash reflete o texto da última inferência do
registro. Se título ou resumo mudaram entre a inferência do primeiro campo e a do segundo, a divergência do
primeiro campo deixa de ser detectável depois que o segundo é gravado. Na execução que substitui o hash, o
transform detecta a divergência **antes** de gravar, coloca o `acao_id` em `hash_divergente` e registra um
aviso no log citando o campo inferido sobre texto anterior. Assim o fato fica no relatório e no log daquela
execução. A correção é a reinferência forçada (FR-020).

**Regra de sinalização**: em toda execução (`reaplicar`, `inferir`, `relatorio`), para cada registro com
processo conferido, se `registro.hash_conteudo != hash_conteudo(ação atual)`, o `acao_id` entra em
`hash_divergente`. A categoria persistida continua aplicada, sem reinferência automática e sem escrita no
arquivo.

---

## Entidade: `ArquivoCategorias`

Conteúdo de `estado/categorias_inferidas.json`.

| Campo | Tipo | Regras |
|---|---|---|
| `versao_schema` | `Literal[1]` | versão do formato; outra versão gera erro explícito |
| `registros` | `list[RegistroCategoria]` | ordenados por `chave_natural(acao_id)`; sem `acao_id` duplicado |

`extra="forbid"`. **Não** há carimbo de data global (idempotência byte a byte, FR-021).

`chave_natural(acao_id) = (0, int(acao_id), "") se acao_id.isdigit() else (1, 0, acao_id)`.

**Serialização estável**: `json.dumps(modelo.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"`,
na ordem de declaração dos campos e com gravação atômica (temporário + `os.replace`).

**Estados do arquivo na leitura**:

| Situação | Comportamento |
|---|---|
| inexistente ou 0 bytes ou só espaços | aviso; `ArquivoCategorias(versao_schema=1, registros=[])`; reaplicação vazia (FR-017) |
| JSON inválido / schema inválido / `acao_id` duplicado / versão desconhecida | `ArquivoCategoriasInvalido` → código 3; **nunca** sobrescreve |
| válido | segue |

---

## Entidade: `AcaoVista` (somente leitura, em memória)

Projeção de `data/serra/acao_*.json` usada pelos transforms. Não é persistida.

| Campo | Origem na ação |
|---|---|
| `acao_id` | `acao_id` |
| `processo` | `Processo nº` |
| `titulo` | `Título ação` |
| `resumo` | `Resumo` |
| `ga_src` / `at_src` | `Grande área conhecimento` / `Área temática principal` (strip) |
| `caminho` | arquivo de origem (para a borda de escrita) |

`hash_conteudo = "sha256:" + sha256(normaliza(titulo) + "\n" + normaliza(resumo))`, com
`normaliza(s) = " ".join(unicodedata.normalize("NFC", s or "").split())`.

---

## Saída na ação: campos `(inferida)` e `_inferencia`

A reaplicação (e a inferência, para resultados novos) escreve na ação, **sem tocar** os campos do SRC (FR-004):

```json
{
  "Grande área conhecimento": "",
  "Grande área conhecimento (inferida)": "Ciências Sociais Aplicadas",
  "_inferencia": {
    "grande_area": {"origem": "histórica", "modelo": null, "data": "2026-08-30T00:00:00Z", "confianca": null},
    "area_tematica": {"origem": "ci-modelo-aberto", "modelo": "Qwen/Qwen3-4B-GGUF@bc640142…:Qwen3-4B-Q4_K_M.gguf", "data": "2026-12-13T06:20:11Z", "confianca": 0.82}
  }
}
```

- O `_inferencia` substitui o formato antigo (`modelo`/`quando`/`confianca_*`), que nenhum consumidor lê
  (`grep` em `dashboard/` e `site/`). Ele chega ao consolidado (`consolidar` copia a ação) e **não** é
  exportado (`export_json._CAMPOS_ACAO` não o inclui).
- Campo com SRC preenchido: não recebe `(inferida)`, e qualquer `(inferida)` residual é removido (o SRC
  prevalece).
- Negativo, inválido ou processo divergente: nada é escrito para o campo.

---

## Entidade: `Candidata` (transform puro)

`(acao_id, campos: frozenset[{"grande_area","area_tematica"}])`, para cada ação em que, por campo:
`campo_src` vazio **e** registro ausente para o campo (nem positivo nem negativo) **e** registro do
`acao_id` não está em divergência de processo **e** `titulo or resumo` não vazio. Ações sem texto entram na
contagem `sem_texto` e não são enviadas (FR-003). Com `--reinferir`, os campos pedidos das ações listadas
são candidatos mesmo havendo registro (FR-020).

---

## Entidade: `RespostaModelo` (troca com classificadores)

JSON restringido por schema (ver `contracts/classificador.md`), validado por pydantic:

| Campo | Tipo |
|---|---|
| `grande_area` | `Literal[*GRANDES_AREAS, "INDEFINIDO"]` (presente só se pedido) |
| `confianca_grande_area` | `float` em `[0, 1]` |
| `area_tematica` | `Literal[*AREAS_TEMATICAS, "INDEFINIDO"]` (presente só se pedido) |
| `confianca_area_tematica` | `float` em `[0, 1]` |

O transform `resultado_para_campo(resposta, campo, min_conf, origem, modelo, agora)` gera o `InferenciaCampo`, e `upsert(registro, campo, inferencia, hash_atual)` grava o campo e substitui o `hash_conteudo` do registro. O resultado de `resultado_para_campo` é:
- categoria válida e `conf ≥ min_conf` ⇒ `positivo`;
- `INDEFINIDO` ⇒ `negativo/indefinido`;
- categoria válida e `conf < min_conf` ⇒ `negativo/confianca_baixa`.

Resposta que não valida não gera registro: conta como erro da ação. Para o FR-015, uma resposta válida
abaixo do limiar **é** "resposta válida".

---

## Entidade: `ManifestoModelo` (`config/modelo-aberto.json`)

| Campo | Tipo | Exemplo |
|---|---|---|
| `versao_manifesto` | `Literal[1]` | `1` |
| `modelo.id_registro` | `str` | `Qwen/Qwen3-4B-GGUF@bc640142c66e1fdd12af0bd68f40445458f3869b:Qwen3-4B-Q4_K_M.gguf` |
| `modelo.repo` / `revisao` / `arquivo` | `str` | `Qwen/Qwen3-4B-GGUF` / `bc640142…` / `Qwen3-4B-Q4_K_M.gguf` |
| `modelo.tamanho` | `int` | `2497280256` |
| `modelo.sha256` | `str` (64 hex) | `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5` |
| `modelo.licenca` | `str` | `Apache-2.0` |
| `modelo.url` | `HttpUrl` | `https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142…/Qwen3-4B-Q4_K_M.gguf` |
| `modelo.espelhos` | `list[Espelho]` | `[]` ou `[{"partes": [{"url":…, "sha256":…}, …]}]` |
| `runtime.nome` / `build` / `arquivo` | `str` | `llama.cpp` / `b13098` / `llama-b13098-bin-ubuntu-x64.tar.gz` |
| `runtime.tamanho` / `sha256` / `licenca` / `url` | — | `23835603` / `6e9891c4d3af850a1f879aae301e2cc0c45f30d5da2efae9551788cfe2e627e8` / `MIT` / URL da release |
| `parametros` | objeto | `ctx=4096`, `temperatura=0`, `seed=42`, `max_tokens=128`, `threads=null` (auto), `timeout_requisicao_s=180`, `timeout_carga_s=120`, `max_chars_resumo=2000` |

URLs usam **revisão/tag fixa**. `main` e `latest` são rejeitados pelo validador.

---

## Entidade: `RelatorioExecucao` (FR-016)

Emitido por `reaplicar`, `inferir` e `relatorio`; gravado em `data/categorias_relatorio.json` (não versionado)
e resumido no log e no `$GITHUB_STEP_SUMMARY`.

| Campo | Tipo | Significado |
|---|---|---|
| `quando` | `datetime` | execução |
| `fonte` | `str` | caminho do arquivo de categorias |
| `total_acoes` | `int` | ações lidas em `data/serra` |
| `reaplicadas` | `{grande_area: int, area_tematica: int}` | vindas da persistência |
| `inferidas_agora` | `{origem: {campo: int}}` | positivos novos desta execução |
| `negativas_agora` | `{origem: {campo: int}}` | tentativas negativas novas |
| `sem_categoria` | `{campo: int}` | ações com SRC vazio e sem categoria aplicada |
| `candidatas` / `tentadas` / `erros` / `sem_texto` | `int` | inferência |
| `obsoletos_src` | `list[str]` | acao_id com SRC preenchido e registro persistido |
| `processo_divergente` | `list[str]` | acao_id |
| `hash_divergente` | `list[str]` | acao_id cujo hash do registro difere do texto atual (FR-024) |
| `categoria_invalida` | `list[{acao_id, campo, categoria}]` | FR-017 |
| `orfaos` | `list[str]` | registros cujo acao_id não está em `data/serra` (mantidos) |
| `provedores` | `list[{nome, estado: "ok"\|"disjuntor_aberto"\|"indisponivel", motivo}]` | cadeia |
| `codigo_saida` | `int` | 0/3/4 |

---

## Transições de estado por campo (de uma ação)

```text
             (SRC preenchido) ─────────────────────────────► SRC prevalece (registro, se houver: "obsoleto")
                    │
 sem registro ──► candidata ──inferir──► positivo ──(reaplicado em toda execução)──► publicado
                    │                 └─► negativo ──(nunca reenviado)──┐
                    │                                                   │
                    └──── erro / indisponível ──► continua candidata    │
 positivo|negativo ──reinferir (FR-020)──► candidata ◄──────────────────┘
 histórica ──(seed)──► positivo
```

Regras de upsert (idempotência, FR-021): o registro é escrito só quando muda. Reaplicar nunca altera o
arquivo. Inferir só **acrescenta** campos ausentes ou, com `--forcar`/`reinferir`, substitui o campo pedido;
em ambos os casos atualiza o `hash_conteudo` do registro. O seed só cria registros ou campos ausentes e não
altera o hash de registro já existente. `podar` é a única operação que remove.
