# Contract: CLI `src-etl-categorias` (e alias `src-etl-enrich`)

Interface de linha de comando da feature. Deriva de FR-002, FR-003, FR-005, FR-013–FR-017, FR-020 e FR-021 e de
`research.md` R6–R8. O log vai para stderr (`logging`, prefixo `[src_etl.categorias]`); o resumo de uma linha vai
para stdout.

## Console scripts (`pyproject.toml`)

```toml
src-etl-categorias = "src_etl.categorias.cli:main"
src-etl-enrich     = "src_etl.categorias.cli:main_enrich"   # alias de `src-etl-categorias inferir`
```

## Opções comuns

| Opção | Padrão | Descrição |
|---|---|---|
| `--acoes DIR` | `data/serra` | diretório com `acao_*.json` |
| `--arquivo PATH` | `estado/categorias_inferidas.json` | arquivo de categorias persistidas |
| `--relatorio PATH` | `data/categorias_relatorio.json` | onde gravar o `RelatorioExecucao` (FR-016) |
| `--github-summary` | auto (`$GITHUB_STEP_SUMMARY` definido) | acrescenta o relatório em Markdown ao resumo do job |
| `-v/--verbose` | — | log em nível DEBUG |

## Códigos de saída (todos os subcomandos)

| Código | Significado |
|---|---|
| `0` | sucesso, incluindo 0 candidatas, sucesso parcial com avisos e orçamento esgotado com ≥1 resposta válida |
| `1` | erro inesperado (exceção não tratada) |
| `2` | uso inválido (argparse) |
| `3` | erro de arquivo: categorias inexistentes onde obrigatórias, corrompidas ou com schema inválido, ações ilegíveis ou falha de gravação. **O arquivo nunca é sobrescrito nesses casos** |
| `4` | **falha total de inferência**: ≥1 candidata tentada e 0 respostas válidas de qualquer modelo (FR-015) |
| `5` | `seed-historico`: commit inexistente ou erro do `git` |

## Subcomandos

### `reaplicar`
```bash
src-etl-categorias reaplicar [--acoes data/serra] [--arquivo estado/categorias_inferidas.json]
```
- Aplica os positivos válidos aos campos `(inferida)` e `_inferencia` das ações. **Não** chama modelo e **não**
  altera o arquivo de categorias (FR-002).
- Ignora o campo cujo SRC está preenchido e o registro com processo divergente, com categoria inválida ou
  negativa, relatando cada caso.
- Registro cujo `hash_conteudo` difere do hash do texto atual da ação: a categoria **é aplicada** e o `acao_id`
  entra em `hash_divergente` (FR-024). O hash não é alterado.
- stdout: `reaplicadas: grande_área=<n> área_temática=<n> | divergências=<n> | inválidas=<n>`.
- Saída: `0`, ou `3` se o arquivo estiver corrompido. Arquivo ausente ou vazio: aviso e `0`.

### `candidatas`
```bash
src-etl-categorias candidatas [--listar] [--github-output]
```
- stdout: `candidatas=<N> (grande_área=<a>, área_temática=<b>, sem_texto=<s>)`.
- `--github-output` acrescenta `candidatas=<N>` a `$GITHUB_OUTPUT`.
- `--listar` imprime `acao_id campos` (sem título ou resumo).

### `inferir` (≡ `src-etl-enrich`)
```bash
src-etl-enrich [--acoes data/serra] [--arquivo …] [--modo auto|local|ci] [--min-conf 0.6]
               [--limite N] [--orcamento-segundos S] [--model mistral-small-latest]
               [--reinferir ACAO_ID ...] [--campo grande_area|area_tematica|ambos] [--forcar]
               [--sem-baixar-modelo] [--manifesto config/modelo-aberto.json]
```
| Opção | Padrão | Regra |
|---|---|---|
| `--modo` | `auto` | `auto` = `ci` se `GITHUB_ACTIONS=true`, senão `local`. `ci` usa só o modelo aberto, mesmo com `MISTRAL_KEY` (FR-007) |
| `--min-conf` | `0.6` | limiar para positivo (FR-013) |
| `--limite` | sem limite | máximo de **ações tentadas**, contando positivas, negativas e erros (FR-014) |
| `--orcamento-segundos` | sem limite | ao esgotar, não inicia novas ações, salva e encerra |
| `--model` | `mistral-small-latest` | modelo do provedor atual (compatibilidade) |
| `--reinferir` | — | acao_ids a reinferir (FR-020). Exige `--forcar` para substituir campo já registrado |
| `--campo` | `ambos` | restringe os campos da reinferência |
| `--sem-baixar-modelo` | baixa se preciso | não baixa runtime nem pesos; se ausentes, o modelo local fica indisponível |

- Sem candidatas: não baixa nem inicia o modelo e devolve `0` (FR-009c, SC-009).
- Cada ação concluída é **gravada de forma atômica** no arquivo e aplicada à ação em `data/serra`.
- Ao gravar resultado (positivo ou negativo) de qualquer campo, o `hash_conteudo` **do registro** passa a ser o
  hash do texto atual da ação. Se o hash antigo divergia, o `acao_id` é relatado em `hash_divergente` e um aviso
  vai ao log **antes** da substituição (`contracts/arquivo-categorias.md`).
- stdout: `inferidas: grande_área=<n> área_temática=<n> | negativas=<n> | erros=<n> | tentadas=<t>/<candidatas> | origem=<…>`.
- Saída: `0`, `3` ou `4`.
- Compatibilidade: as opções antigas `--acoes`, `--model`, `--min-conf` e `--limite` mantêm o nome e o significado.
  O `--limite` passa a contar tentativas, o que corrige o bug atual.

### `reinferir`
```bash
src-etl-categorias reinferir --acao 108 [--acao 5677] [--campo grande_area] [demais opções de inferir]
```
Atalho para `inferir --reinferir … --forcar`. O campo antigo, positivo ou negativo, é substituído pelo novo
resultado, e o `hash_conteudo` do registro é atualizado para o texto atual. Se a nova tentativa der erro, o
registro antigo é **mantido** por inteiro, inclusive o hash.

### `seed-historico`
```bash
src-etl-categorias seed-historico [--commit 6240c302 [--commit 86836da1 ...]] [--escrever]
```
- Sem `--escrever`: dry-run que imprime contagens (ações, campos, inválidas, conflitos) e não grava nada.
- `--commit` repetível; a ordem é a precedência (R5). Padrão: `6240c302`.
- O `hash_conteudo` de cada registro novo é calculado com título+resumo do commit de maior precedência que o cria.
  O seed não altera o hash de registro já existente.
- Saída: `0`, `3` (arquivo atual corrompido) ou `5` (git).

### `relatorio`
```bash
src-etl-categorias relatorio [--json]
```
Recalcula o `RelatorioExecucao` sobre o estado atual (ações + arquivo), sem modelo e sem escrita nas ações.

### `validar`
```bash
src-etl-categorias validar [--arquivo …]
```
Valida schema, ordenação, unicidade e privacidade (campos só os do schema + `auditar_pii` de
`export_json`). Saída `0` ou `3`. É chamado antes do commit no CI e no `atualizar.sh`.

### `podar`
```bash
src-etl-categorias podar [--invalidas] [--orfaos] [--escrever]
```
Única operação que remove registros, e só localmente por pedido explícito. Dry-run por padrão.

### `modelo`
```bash
src-etl-categorias modelo baixar   [--manifesto config/modelo-aberto.json]
src-etl-categorias modelo verificar
src-etl-categorias modelo caminho
```
- `baixar`: baixa runtime e GGUF (fonte primária, depois espelhos), confere SHA-256 e extrai para
  `${XDG_CACHE_HOME:-~/.cache}/src-etl/`. Se já estão presentes com hash correto, não faz nada.
- `verificar`: recalcula os SHA-256 do cache. `0` ok, `3` ausente ou divergente.
- `caminho`: imprime o diretório de cache (usado pelo `actions/cache`).

## API Python preservada

`src_etl.etl.enriquecer.enriquecer_acoes(acoes_dir, *, modelo, min_conf, limite, on_progress) -> dict` continua
exportada (`src_etl.__init__`). Ela delega a `categorias.pipeline.inferir(...)` com `modo="auto"` e devolve as
chaves antigas (`total`, `inferidos_ga`, `inferidos_at`, `pulados`, `erros`) mais as novas do relatório.
`carregar_chave()`, `API_URL` e `MODELO_PADRAO` continuam em `etl/enriquecer.py` com o mesmo comportamento
(R7).
