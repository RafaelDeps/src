# Tasks: Categorias inferidas persistentes, CI sem API paga e fallback para modelo local

**Feature**: `002-categorias-persistentes` | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)
**Artefatos de apoio**: [research.md](./research.md), [data-model.md](./data-model.md), [quickstart.md](./quickstart.md), [contracts/arquivo-categorias.md](./contracts/arquivo-categorias.md), [contracts/classificador.md](./contracts/classificador.md), [contracts/cli-categorias.md](./contracts/cli-categorias.md), [contracts/fluxo-pipeline.md](./contracts/fluxo-pipeline.md)

## Format: `[ID] [P?] [Story] Description`

- **[P]**: pode rodar em paralelo (arquivos diferentes e sem dependência de tarefa incompleta).
- **[Story]**: `US1`..`US5` (histórias do `spec.md`). Setup, Fundacional e Polimento não levam rótulo.
- Cada tarefa toca **um arquivo** (ou um conjunto de fixtures de um mesmo diretório) e tem uma responsabilidade.
  Tarefas na mesma fase que editam o mesmo arquivo são sequenciais (sem `[P]`).
- **TDD (constituição, Fluxo e Portões de Qualidade)**: toda tarefa de implementação é precedida pela tarefa de
  teste correspondente, que deve **falhar antes** e passar depois. **Nenhum teste usa rede, Mistral ou download
  do modelo**: HTTP via `httpx.MockTransport`, classificadores falsos, repositório git temporário e fixtures
  sintéticas sem PII. O teste real do modelo é só o marcador opcional `modelo_real`, pulado por padrão.
- Caminhos relativos à raiz do repositório (`/home/henriq/Projects/gith/forks/others/src`). Código novo em
  `src/src_etl/categorias/`; testes em `tests/categorias/`; fixtures em `tests/fixtures/categorias/`.
- Esta etapa **não** implementa código, não faz commit nem push.

---

## Phase 1: Setup (infraestrutura compartilhada)

- [X] T001 [P] Criar o pacote `src/src_etl/categorias/__init__.py` (apenas docstring do pacote, sem importar submódulos), conforme plan.md §Project Structure
- [X] T002 [P] Criar o subpacote `src/src_etl/categorias/inferencia/__init__.py` (apenas docstring), conforme plan.md §Project Structure
- [X] T003 [P] Em `pyproject.toml` adicionar `[tool.pytest.ini_options]` com o marcador `modelo_real` e `addopts = "-m 'not modelo_real'"` para que o teste real do modelo seja pulado por padrão (plan.md §Testing; contracts/classificador.md §Testes de contrato). Não alterar versão nem scripts nesta tarefa
- [X] T004 [P] Criar `tests/categorias/conftest.py` com: (a) fixture `autouse` que bloqueia rede (monkeypatch de `socket.socket.connect` e `socket.create_connection` levantando `AssertionError("rede proibida nos testes")`), garantindo testes offline; (b) fixture `acoes_dir(tmp_path)` que copia `tests/fixtures/categorias/acoes/` para um diretório temporário; (c) fixture `agora` com datetime UTC fixo `2026-12-13T06:20:11Z`
- [X] T005 [P] Criar fixtures sintéticas sem PII em `tests/fixtures/categorias/acoes/acao_*.json` (formato de data-model.md §AcaoVista: chaves `acao_id`, `Processo nº`, `Título ação`, `Resumo`, `Grande área conhecimento`, `Área temática principal`), uma por cenário de quickstart.md Cenário 3: (a) SRC preenchido com registro persistido, (b) processo divergente do registro, (c) resumo alterado após a inferência, (d) ação nova sem registro, (e) sem título e sem resumo, (f) ação já coberta pelo registro e sem divergência, (g) ação com `(inferida)` residual e SRC preenchido
- [X] T006 [P] Criar fixtures `tests/fixtures/categorias/acoes_sem_candidatas/acao_*.json` (ações todas preenchidas no SRC ou todas cobertas por registro), usadas por quickstart.md Cenário 5 e SC-009
- [X] T007 [P] Criar `tests/fixtures/categorias/estado.json` conforme contracts/arquivo-categorias.md §Exemplo, com registros para as ações (a)-(c) e (f) de T005, mais: um registro órfão (acao_id inexistente em `acoes/`), um positivo com categoria fora das opções vigentes, um negativo `indefinido` e um histórico (`origem: "histórica"`, `ref_commit`, `modelo: null`, `confianca: null`). Calcular cada `hash_conteudo` com a fórmula de data-model.md §AcaoVista (o registro (c) deve ter o hash do resumo **antigo**)

---

## Phase 2: Fundacional (bloqueante para todas as histórias)

**Objetivo**: schemas pydantic, hash de conteúdo, configuração, leitura e gravação estável do arquivo e o esqueleto da CLI.

- [X] T008 Escrever `tests/categorias/test_models.py` (falhando) conforme data-model.md §InferenciaCampo, §RegistroCategoria, §ArquivoCategorias e §RespostaModelo: invariantes positivo/negativo, histórica (`confianca`/`modelo` nulos, `ref_commit` obrigatório), não histórica (`confianca` e `modelo` obrigatórios), `extra="forbid"` (campos `titulo`/`resumo`/`participantes` rejeitados), ao menos um campo não nulo, `acao_id` duplicado e `versao_schema != 1` rejeitados, `chave_natural` (numéricos antes de não numéricos), `RespostaModelo` rejeitando categoria fora das listas e confiança fora de `[0,1]`
- [X] T009 Em `src/src_etl/categorias/models.py` implementar `GRANDES_AREAS`, `AREAS_TEMATICAS` (listas de data-model.md §OpcoesValidas), o mapeamento campo lógico para chaves SRC/inferida, `Origem`, `Campo` e `chave_natural(acao_id)`, mais as exceções `ArquivoCategoriasInvalido` e `AcoesIlegiveis`
- [X] T010 Em `src/src_etl/categorias/models.py` implementar `InferenciaCampo` com os `model_validator(mode="after")` de data-model.md §InferenciaCampo (campos `status`, `categoria`, `motivo`, `origem`, `modelo`, `data` em UTC `YYYY-MM-DDTHH:MM:SSZ`, `confianca`, `ref_commit`)
- [X] T011 Em `src/src_etl/categorias/models.py` implementar `RegistroCategoria` e `ArquivoCategorias` (`extra="forbid"`, `versao_schema: Literal[1]`, unicidade e ordenação por `chave_natural`, ordem fixa das chaves) conforme data-model.md §RegistroCategoria e §ArquivoCategorias
- [X] T012 Em `src/src_etl/categorias/models.py` implementar `RespostaModelo` (`Literal` das listas mais `"INDEFINIDO"`, confianças em `[0,1]`, campos opcionais conforme os pedidos) e `AcaoVista` conforme data-model.md §RespostaModelo e §AcaoVista
- [X] T013 Em `src/src_etl/categorias/models.py` implementar `RelatorioExecucao` com todos os campos de data-model.md §RelatorioExecucao (FR-016): `reaplicadas`, `inferidas_agora`, `negativas_agora`, `sem_categoria`, `candidatas`/`tentadas`/`erros`/`sem_texto`, `obsoletos_src`, `processo_divergente`, `hash_divergente`, `categoria_invalida`, `orfaos`, `provedores`, `codigo_saida`
- [X] T014 Escrever em `tests/categorias/test_transform.py` os testes (falhando) de `normaliza` e `hash_conteudo` conforme data-model.md §AcaoVista (NFC, colapso de espaços, `None` tratado como vazio, prefixo `sha256:`, determinismo, hash distinto se resumo muda)
- [X] T015 Em `src/src_etl/categorias/transform.py` implementar as funções puras `normaliza` e `hash_conteudo(titulo, resumo)` conforme data-model.md §AcaoVista
- [X] T016 Escrever `tests/categorias/test_config.py` (falhando): caminhos padrão (`data/serra`, `estado/categorias_inferidas.json`, `data/categorias_relatorio.json`, `config/modelo-aberto.json`), cache `${XDG_CACHE_HOME:-~/.cache}/src-etl`, e `resolver_modo("auto")` = `ci` se `GITHUB_ACTIONS=true`, senão `local`; `ci`/`local` explícitos prevalecem (contracts/cli-categorias.md §Opções comuns e §inferir `--modo`)
- [X] T017 Em `src/src_etl/categorias/config.py` implementar os caminhos padrão, `dir_cache()` e `resolver_modo(modo)` (sem leitura de chave Mistral ainda), conforme T016
- [X] T018 Escrever `tests/categorias/test_extract.py` (falhando) para `ler_acoes` (projeção `AcaoVista`, strip de campos SRC, ação ilegível leva a `AcoesIlegiveis`) e `ler_arquivo` conforme data-model.md §Estados do arquivo na leitura e contracts/arquivo-categorias.md §Leitura: ausente/0 bytes/só espaços dá aviso e conjunto vazio; JSON inválido, schema inválido, `versao_schema` desconhecida e `acao_id` duplicado levantam `ArquivoCategoriasInvalido`; categoria positiva fora das opções carrega (sem levantar)
- [X] T019 Em `src/src_etl/categorias/extract.py` implementar `ler_acoes(dir) -> list[AcaoVista]` lendo `acao_*.json` (ignorando `_index.json`), conforme data-model.md §AcaoVista
- [X] T020 Em `src/src_etl/categorias/extract.py` implementar `ler_arquivo(path) -> ArquivoCategorias` com os estados de leitura de T018 (FR-017), emitindo `logging.warning` quando ausente ou vazio
- [X] T021 Escrever `tests/categorias/test_load.py` (falhando) para `gravar_arquivo` conforme contracts/arquivo-categorias.md §Garantias de serialização: ordenação por `chave_natural`, indentação de 2, `ensure_ascii=False`, `\n` final, UTF-8 sem BOM, **bytes idênticos** em regravação sem mudança (FR-021), gravação atômica (falha simulada em `os.replace` deixa o arquivo original intacto e sem temporário órfão)
- [X] T022 Em `src/src_etl/categorias/load.py` implementar `gravar_arquivo(path, arquivo)` (serialização estável, `tempfile` no mesmo diretório + `os.replace`) conforme contracts/arquivo-categorias.md §Garantias de serialização
- [X] T023 Escrever `tests/categorias/test_cli.py` (falhando) para o esqueleto da CLI conforme contracts/cli-categorias.md §Opções comuns e §Códigos de saída: `-v`, opções comuns aceitas, subcomando inexistente retorna 2, exceção `ArquivoCategoriasInvalido` vira código 3 (mensagem clara em stderr, arquivo não tocado), exceção inesperada vira 1
- [X] T024 Em `src/src_etl/categorias/cli.py` implementar o esqueleto: `main(argv)` com `argparse` e subparsers vazios registráveis, opções comuns (`--acoes`, `--arquivo`, `--relatorio`, `--github-summary`, `-v`), configuração de `logging` (prefixo `[src_etl.categorias]`, stderr) e mapeamento de exceções para códigos de saída 1/2/3, conforme contracts/cli-categorias.md

**Checkpoint**: modelos, hash, leitura/gravação estável e esqueleto de CLI prontos. `pytest -q tests/categorias` verde.

---

## Phase 3: User Story 1 - Categorias inferidas sobrevivem entre as execuções semanais (P1) 🎯 MVP

**Goal**: reaplicar as categorias persistidas a cada execução, sem modelo, e carregar o histórico (169 ações) no arquivo.

**Independent Test**: quickstart.md Cenários 1, 2, 3 e 4: com `estado/categorias_inferidas.json` e sem nenhum modelo nem rede, `reaplicar` faz o painel/API exibirem as categorias, ações não cobertas ficam sem categoria e só elas aparecem em `candidatas`.

### Testes (TDD) e implementação

- [X] T025 [US1] Escrever em `tests/categorias/test_transform.py` os testes (falhando) de `reaplicar(acoes, arquivo, opcoes)` conforme data-model.md §Saída na ação e §Regra de sinalização e contracts/cli-categorias.md §reaplicar: positivo válido é aplicado idêntico ao persistido (FR-002, SC-008); SRC preenchido prevalece e vai a `obsoletos_src` (FR-004); processo divergente não aplica e vai a `processo_divergente` (FR-006); hash divergente **aplica** e vai a `hash_divergente` sem alterar o registro (FR-024); categoria fora das opções não aplica e vai a `categoria_invalida` (FR-017); negativo não aplica; registro sem ação vai a `orfaos` e é mantido
- [X] T026 [US1] Em `src/src_etl/categorias/transform.py` implementar `reaplicar` pura (retorna, por ação, os campos `(inferida)`/`_inferencia` a gravar e as listas de divergências) conforme T025. Não escreve em disco
- [X] T027 [US1] Escrever em `tests/categorias/test_transform.py` os testes (falhando) de `candidatas(acoes, arquivo)` conforme data-model.md §Candidata (FR-003, SC-003): por campo, SRC vazio **e** sem registro (nem positivo nem negativo) **e** processo não divergente **e** com título ou resumo; ações sem texto contam em `sem_texto` e não são candidatas; negativo registrado não é candidato
- [X] T028 [US1] Em `src/src_etl/categorias/transform.py` implementar `candidatas` pura conforme T027 (sem o parâmetro `reinferir`, que entra na US4)
- [X] T029 [US1] Escrever em `tests/categorias/test_transform.py` os testes (falhando) de `construir_relatorio(...)` conforme data-model.md §RelatorioExecucao e FR-016: contagens `reaplicadas`, `sem_categoria`, `obsoletos_src`, `processo_divergente`, `hash_divergente`, `categoria_invalida`, `orfaos`
- [X] T030 [US1] Em `src/src_etl/categorias/transform.py` implementar `construir_relatorio` pura conforme T029
- [X] T031 [US1] Escrever em `tests/categorias/test_load.py` os testes (falhando) de `aplicar_acao` e `gravar_relatorio` conforme data-model.md §Saída na ação: grava `(inferida)` e `_inferencia` sem tocar nos campos do SRC (FR-004); remove `(inferida)` residual quando o SRC está preenchido; negativo/inválido/divergente não escrevem nada; idempotente (reexecução não altera o arquivo da ação); `gravar_relatorio` escreve `data/categorias_relatorio.json` e, com `--github-summary`/`$GITHUB_STEP_SUMMARY`, acrescenta resumo Markdown
- [X] T032 [US1] Em `src/src_etl/categorias/load.py` implementar `aplicar_acao(caminho, campos)` (escrita atômica do JSON da ação) conforme T031
- [X] T033 [US1] Em `src/src_etl/categorias/load.py` implementar `gravar_relatorio(path, relatorio)` e `escrever_resumo_github(relatorio)` conforme T031
- [X] T034 [US1] Escrever `tests/categorias/test_seed.py` (falhando) com repositório git temporário e commits sintéticos conforme research.md R5 e contracts/cli-categorias.md §seed-historico: carrega só categorias válidas, `origem: "histórica"`, `ref_commit`, `confianca`/`modelo` nulos (FR-005), `hash_conteudo` do registro = título+resumo do commit de maior precedência que o cria, `--commit` repetível com precedência, conflitos e inválidas contadas, dry-run não grava, segunda execução não altera nenhum byte (FR-021), commit inexistente leva a erro de git (código 5)
- [X] T035 [US1] Em `src/src_etl/categorias/extract.py` implementar `ler_historico_git(commits)` usando `git cat-file --batch` (sem checkout, sem rede) para ler as ações do commit e devolver as inferências antigas, conforme research.md R5 e T034; erro do `git` levanta exceção mapeável para código 5
- [X] T036 [US1] Em `src/src_etl/categorias/transform.py` implementar `mesclar_seed(arquivo, historico, ...)` puro (cria registros ou campos ausentes; nunca altera hash nem campo de registro existente; valida contra `OpcoesValidas`) conforme data-model.md §Ciclo de vida do `hash_conteudo` e T034
- [X] T037 [US1] Escrever `tests/categorias/test_pipeline.py` (falhando) para a orquestração do US1, offline (conftest bloqueia rede): `pipeline.reaplicar` grava `(inferida)` nas ações de fixture, não altera `estado.json` (comparação byte a byte) e relata contagens; arquivo ausente dá aviso e segue; corrompido levanta `ArquivoCategoriasInvalido` sem sobrescrever; `pipeline.candidatas` lista só ações novas; end-to-end: após `reaplicar`, a consolidação de `src/src_etl/etl/consolidar.py` sobre as fixtures contém os campos `(inferida)` (FR-002, SC-001)
- [X] T038 [US1] Em `src/src_etl/categorias/pipeline.py` implementar `reaplicar(...)` e `relatorio(...)` (orquestram `extract` → `transform` → `load`, sem modelo, sem escrever o arquivo de categorias) conforme contracts/cli-categorias.md §reaplicar e §relatorio
- [X] T039 [US1] Em `src/src_etl/categorias/pipeline.py` implementar `candidatas(...)` (contagem por campo e `sem_texto`; saída para `$GITHUB_OUTPUT`) conforme contracts/cli-categorias.md §candidatas
- [X] T040 [US1] Em `src/src_etl/categorias/pipeline.py` implementar `seed_historico(commits, escrever)` (dry-run por padrão; grava via `load.gravar_arquivo`) conforme contracts/cli-categorias.md §seed-historico
- [X] T041 [US1] Escrever em `tests/categorias/test_cli.py` os testes (falhando) dos subcomandos `reaplicar`, `candidatas` (`--listar` sem título/resumo, `--github-output` acrescenta `candidatas=<N>`), `relatorio` (`--json`) e `seed-historico` (`--commit`, `--escrever`, código 5), com a linha de stdout e os códigos de saída de contracts/cli-categorias.md
- [X] T042 [US1] Em `src/src_etl/categorias/cli.py` registrar os subcomandos `reaplicar`, `candidatas` e `relatorio` conforme T041 e contracts/cli-categorias.md
- [X] T043 [US1] Em `src/src_etl/categorias/cli.py` registrar o subcomando `seed-historico` (`--commit` repetível, padrão `6240c302`, `--escrever`) conforme T041 e contracts/cli-categorias.md §seed-historico
- [X] T044 [US1] Em `pyproject.toml` adicionar o console script `src-etl-categorias = "src_etl.categorias.cli:main"` em `[project.scripts]` (contracts/cli-categorias.md §Console scripts). Não alterar `src-etl-enrich` ainda (T073)
- [X] T045 [US1] Gerar o arquivo real: rodar `src-etl-categorias seed-historico` (dry-run) e depois `--escrever` para criar `estado/categorias_inferidas.json`; conferir 169 ações (104 grande área e 100 área temática, quickstart.md Cenário 1), 0 inválidas, 0 conflitos, segunda execução sem diff, e que `git check-ignore estado/categorias_inferidas.json config/modelo-aberto.json` não ignora nenhum (o `.gitignore` só exclui `data/`). Não commitar
- [X] T046 [P] [US1] Em `.github/workflows/atualizar.yml` adicionar, logo após o passo de raspagem das ações, o passo "Reaplicar categorias persistidas" com `src-etl-categorias reaplicar --acoes data/serra` conforme contracts/fluxo-pipeline.md §Ordem (passo 2) e §CI
- [X] T047 [P] [US1] Em `scripts/atualizar.sh` adicionar, logo após a raspagem das ações, a etapa `reaplicar` (`"$VENV/src-etl-categorias" reaplicar --acoes data/serra >>"$LOG" 2>&1 || falha "src-etl-categorias reaplicar"`) e ajustar a numeração dos `log` "x/N", conforme contracts/fluxo-pipeline.md §Local; `SRC_SKIP_SCRAPE=1` pula a etapa como as demais

**Checkpoint (MVP)**: `reaplicar` funcional e o arquivo `estado/categorias_inferidas.json` com 169 ações. A história é testável sozinha, sem modelo.

---

## Phase 4: User Story 2 - CI semanal estável, sem depender de API paga (P1)

**Goal**: o CI conclui sem chave nem API externa de inferência; ações novas são inferidas dentro do runner pelo Qwen3-4B Q4_K_M via `llama-server`, em passo não bloqueante, só quando há candidatas; o arquivo de categorias é commitado.

**Independent Test**: quickstart.md Cenários 5 e 9: sem `MISTRAL_KEY`, com 0 candidatas nada é baixado nem executado; com falha do modelo o passo avisa e a publicação ocorre.

- [X] T048 [US2] Escrever `tests/categorias/test_workflow.py` (falhando) com asserções de texto (sem dependência de YAML) sobre `.github/workflows/atualizar.yml` conforme contracts/fluxo-pipeline.md §CI: não contém `MISTRAL_KEY`; contém passos `reaplicar`, `candidatas` (com `id: candidatas`), cache do modelo e inferência, ambos com `if: steps.candidatas.outputs.candidatas != '0'`; o passo de inferência tem `timeout-minutes`, `continue-on-error: true`, `--modo ci`, `::warning` e `exit 0`; `git add` inclui `estado/categorias_inferidas.json`; `concurrency: atualizar-dados` mantido (FR-007, FR-009b, SC-002, SC-009)
- [X] T049 [US2] Escrever `tests/categorias/test_manifesto.py` (falhando) conforme data-model.md §ManifestoModelo: URLs com `main`/`latest` rejeitadas, SHA-256 com 64 hex, licença do modelo e do runtime restrita a `Apache-2.0`/`MIT` (FR-011), `espelhos` com partes e hash, e o arquivo real `config/modelo-aberto.json` valida
- [X] T050 [US2] Em `src/src_etl/categorias/models.py` implementar `ManifestoModelo` (e `Espelho`, `ParametrosModelo`) conforme data-model.md §ManifestoModelo e T049
- [X] T051 [US2] Criar `config/modelo-aberto.json` conforme data-model.md §ManifestoModelo, preenchendo modelo (`Qwen/Qwen3-4B-GGUF`, revisão `bc640142…`, `Qwen3-4B-Q4_K_M.gguf`, tamanho, SHA-256 `7485fe6f…`, `Apache-2.0`), runtime (`llama.cpp` build `b13098`, `llama-b13098-bin-ubuntu-x64.tar.gz`, SHA-256 `6e9891c4…`, `MIT`) e parâmetros (`ctx=4096`, `temperatura=0`, `seed=42`, `max_tokens=128`, `timeout_requisicao_s=180`, `timeout_carga_s=120`, `max_chars_resumo=2000`). Copiar os valores completos de research.md R1, R2 e R3 (hashes completos, URLs com revisão/tag fixa); `espelhos: []`
- [X] T052 [US2] Escrever `tests/categorias/test_prompt.py` (falhando) conforme contracts/classificador.md §Prompt e §JSON Schema da resposta: o schema é montado só com os campos pedidos, contém os `enum` das listas fechadas mais `INDEFINIDO`, o resumo é truncado em `max_chars_resumo` e o prompt de sistema preserva o texto atual de `enriquecer._classificar`
- [X] T053 [US2] Em `src/src_etl/categorias/inferencia/base.py` implementar o `Protocol Classificador` e as exceções `ErroAcesso`, `ErroTransitorio`, `ErroResposta`, `ErroIndisponivel` conforme contracts/classificador.md §Interface Python e §Erros
- [X] T054 [US2] Em `src/src_etl/categorias/inferencia/prompt.py` implementar `montar_prompt(titulo, resumo, campos, max_chars)` e `schema_resposta(campos)` conforme T052 e contracts/classificador.md §Prompt
- [X] T055 [US2] Escrever `tests/categorias/test_modelo.py` (falhando), usando `httpx.MockTransport` e arquivos pequenos sintéticos (nunca os 2,5 GB), conforme research.md R3 e contracts/classificador.md §Modelo local: download com SHA-256 conferido, hash divergente remove o parcial e levanta `ErroIndisponivel`, espelho em partes é concatenado e verificado, URL não fixada rejeitada, cache já válido não faz requisição, extração do `tar.gz` do runtime, `--sem-baixar-modelo` com cache ausente leva a `ErroIndisponivel`
- [X] T056 [US2] Em `src/src_etl/categorias/inferencia/modelo.py` implementar `caminhos(manifesto)` e `verificar(manifesto)` (cache XDG, recálculo de SHA-256) conforme T055 e contracts/cli-categorias.md §modelo
- [X] T057 [US2] Em `src/src_etl/categorias/inferencia/modelo.py` implementar `garantir(manifesto, baixar=...)` e o download verificado com `tenacity`, fonte primária e depois espelhos, gravação em arquivo temporário e `os.replace`, sem privilégios, conforme T055 e research.md R3
- [X] T058 [US2] Escrever `tests/categorias/test_llamacpp.py` (falhando) com `httpx.MockTransport` e subprocesso falso injetável, conforme contracts/classificador.md §Modelo local / CI: `/health` 503 depois 200, `/health` que nunca chega a 200 em `timeout_carga_s` leva a `ErroIndisponivel`, requisição com `response_format` json_schema e `chat_template_kwargs.enable_thinking=false`, resposta válida vira `RespostaModelo` com identificador `id_registro`, JSON fora do schema leva a `ErroResposta`, timeout após servidor pronto leva a `ErroTransitorio`, `encerrar()` faz `terminate` e depois `kill`, e roda no `finally`
- [X] T059 [US2] Em `src/src_etl/categorias/inferencia/llamacpp.py` implementar o ciclo de vida do `llama-server` (`iniciar` preguiçoso: `modelo.garantir`, subprocesso com os argumentos de contracts/classificador.md §Modelo local, porta livre, `LD_LIBRARY_PATH`, espera de `/health`; `encerrar`) conforme T058
- [X] T060 [US2] Em `src/src_etl/categorias/inferencia/llamacpp.py` implementar `classificar(titulo, resumo, campos)` (`POST /v1/chat/completions`, validação por `RespostaModelo`, 2 tentativas em timeout/conexão, `origem` configurável `modelo-local`/`ci-modelo-aberto`) conforme T058
- [X] T061 [US2] Escrever em `tests/categorias/test_transform.py` os testes (falhando) de `resultado_para_campo(resposta, campo, min_conf, origem, modelo, agora)` e `upsert(registro, campo, inferencia, hash_atual)` conforme data-model.md §RespostaModelo e §Ciclo de vida do `hash_conteudo`: categoria válida com `conf >= min_conf` vira positivo; `INDEFINIDO` vira `negativo/indefinido`; `conf < min_conf` vira `negativo/confianca_baixa` (FR-013); `upsert` cria o registro, substitui o hash do registro ao gravar qualquer campo, registra em `hash_divergente` e em log a divergência **antes** de substituir, mantém tudo se o resultado for erro, e só escreve quando muda (FR-021, FR-024)
- [X] T062 [US2] Em `src/src_etl/categorias/transform.py` implementar `resultado_para_campo` pura conforme T061
- [X] T063 [US2] Em `src/src_etl/categorias/transform.py` implementar `upsert` pura conforme T061
- [X] T064 [US2] Escrever `tests/categorias/test_cadeia.py` (falhando) com classificadores falsos para o modo `ci` conforme contracts/classificador.md §Cadeias por modo e §Erros: cadeia `[llamacpp]`, sem Mistral mesmo com chave no ambiente (FR-007), `iniciar()` só é chamado quando há candidata (FR-009c, SC-009), `ErroResposta` conta como erro da ação sem encerrar a execução, `ErroIndisponivel` esvazia a cadeia e deixa as candidatas "não tentadas"
- [X] T065 [US2] Em `src/src_etl/categorias/inferencia/cadeia.py` implementar a cadeia básica (`montar_cadeia(modo, ...)` com o modo `ci`, iteração por candidata, inicialização preguiçosa do provedor, contagens de tentadas/erros) conforme T064
- [X] T066 [US2] Escrever em `tests/categorias/test_pipeline.py` os testes (falhando) de `pipeline.inferir` no modo `ci` com classificador falso, conforme contracts/fluxo-pipeline.md §Garantias (FR-009, SC-002, SC-009): infere só as candidatas, grava `origem: "ci-modelo-aberto"` e o `modelo` do manifesto, grava o arquivo de forma atômica **a cada ação concluída** (timeout no meio não perde o já inferido) e aplica à ação em `data/serra`; 0 candidatas não chama nenhum provedor; falha do modelo deixa as candidatas sem categoria e a execução termina sem exceção
- [X] T067 [US2] Em `src/src_etl/categorias/pipeline.py` implementar `inferir(...)` (modo `ci`: candidatas, cadeia, `resultado_para_campo`, `upsert`, `load.gravar_arquivo` + `load.aplicar_acao` por ação, relatório) conforme T066 e contracts/cli-categorias.md §inferir; sem `--limite`/exit 4 (US4) e sem Mistral (US3)
- [X] T068 [US2] Escrever em `tests/categorias/test_cli.py` os testes (falhando) de `inferir`, `src-etl-enrich` (alias `main_enrich`) e `modelo baixar|verificar|caminho` conforme contracts/cli-categorias.md §inferir e §modelo: `--modo auto` resolve por `GITHUB_ACTIONS`, `--manifesto`, `--sem-baixar-modelo`, `--min-conf`, sem candidatas retorna 0 sem baixar (quickstart.md Cenário 5), `modelo caminho` imprime o diretório de cache, `modelo verificar` retorna 3 se ausente ou divergente
- [X] T069 [US2] Em `src/src_etl/categorias/cli.py` registrar o subcomando `inferir` (`--modo`, `--min-conf`, `--manifesto`, `--sem-baixar-modelo`) e a função `main_enrich(argv)` (alias de `inferir`) conforme T068
- [X] T070 [US2] Em `src/src_etl/categorias/cli.py` registrar o subcomando `modelo` (`baixar`, `verificar`, `caminho`) conforme contracts/cli-categorias.md §modelo
- [X] T071 [US2] Escrever `tests/categorias/test_enriquecer_compat.py` (falhando) conforme plan.md §Structure Decision e contracts/cli-categorias.md §API Python preservada: `API_URL`, `MODELO_PADRAO`, `carregar_chave`, `GRANDES_AREAS`/`AREAS_TEMATICAS` continuam importáveis de `src_etl.etl.enriquecer`; `enriquecer_acoes` delega a `categorias.pipeline.inferir` e devolve as chaves antigas (`total`, `inferidos_ga`, `inferidos_at`, `pulados`, `erros`) mais as do relatório; `_cli` aponta para `categorias.cli.main_enrich`; `src_etl.enriquecer_acoes` segue exportada
- [X] T072 [US2] Em `src/src_etl/etl/enriquecer.py` converter o módulo em fachada compatível conforme T071 (listas reexportadas de `categorias.models`, `enriquecer_acoes` delegando, `_cli` reencaminhando); manter `carregar_chave` com o comportamento atual (a leitura quote-aware é a T094)
- [X] T073 [US2] Em `pyproject.toml` apontar `src-etl-enrich = "src_etl.categorias.cli:main_enrich"` em `[project.scripts]` (contracts/cli-categorias.md §Console scripts)
- [X] T074 [US2] Em `.github/workflows/atualizar.yml` remover `MISTRAL_KEY` do `env` do job e da lista de secrets no cabeçalho do arquivo, registrando no comentário que o CI não usa API externa de inferência (FR-007, contracts/fluxo-pipeline.md §CI)
- [X] T075 [US2] Em `.github/workflows/atualizar.yml` adicionar os passos "Contar candidatas a inferência" (`id: candidatas`, `src-etl-categorias candidatas --acoes data/serra --github-output`), "Cache do modelo aberto" (`actions/cache` fixado no major corrente, `path: ~/.cache/src-etl`, `key: modelo-aberto-${{ hashFiles('config/modelo-aberto.json') }}`) e "Inferir candidatas" (`timeout-minutes: 25`, `continue-on-error: true`, `src-etl-enrich --acoes data/serra --modo ci --min-conf 0.6 --limite 25 --orcamento-segundos 1200`, `::warning` e `exit 0` em falha), todos com `if: steps.candidatas.outputs.candidatas != '0'` exceto o primeiro, antes da consolidação, conforme contracts/fluxo-pipeline.md §CI (FR-009 a-d, FR-015, SC-009)
- [X] T076 [US2] Em `.github/workflows/atualizar.yml` incluir `estado/categorias_inferidas.json` no `git add docs/api docs/llms.txt …` do passo de commit+push, mantendo `[skip ci]` e a concorrência, conforme contracts/fluxo-pipeline.md §CI (FR-009e)

**Checkpoint**: `pytest -q tests/categorias/test_workflow.py` verde; CI sem `MISTRAL_KEY`, inferência só no runner e só com candidatas.

---

## Phase 5: User Story 5 - Privacidade do arquivo de categorias versionado (P1)

**Goal**: garantir que o arquivo versionado só contém identificadores, hash, categorias e metadados, e que arquivo inválido nunca é commitado.

**Independent Test**: quickstart.md Cenário 11: `validar` passa, as chaves do arquivo são só `{acao_id, processo, grande_area, area_tematica}`, `auditar_pii` não acusa nada.

- [X] T077 [US5] Escrever `tests/categorias/test_privacidade.py` (falhando) conforme contracts/arquivo-categorias.md §Garantias de privacidade e FR-006/SC-007: `validar` aprova o `estado.json` de fixture; rejeita registro com chave extra (`titulo`, `resumo`, `participantes`, `cpf`, `email`); rejeita `acao_id` duplicado e ordenação quebrada; aciona `export_json.auditar_pii` sobre o texto do arquivo (injetar CPF/e-mail sintético em um campo permitido, por exemplo `modelo`, deve falhar); conjunto de chaves de registro é exatamente `{acao_id, processo, hash_conteudo, grande_area, area_tematica}`
- [X] T078 [US5] Em `src/src_etl/categorias/pipeline.py` implementar `validar(arquivo)` (schema, ordenação, unicidade, chaves permitidas, `auditar_pii` de `src/src_etl/dashboard/export_json.py`) conforme T077
- [X] T079 [US5] Escrever em `tests/categorias/test_cli.py` os testes (falhando) do subcomando `validar`: saída 0 para arquivo válido e 3 para inválido ou com PII, conforme contracts/cli-categorias.md §validar
- [X] T080 [US5] Em `src/src_etl/categorias/cli.py` registrar o subcomando `validar` conforme T079
- [X] T081 [P] [US5] Em `.github/workflows/atualizar.yml` adicionar o passo "Validar arquivo de categorias" (`src-etl-categorias validar`) depois da exportação e antes do commit, bloqueante, conforme contracts/fluxo-pipeline.md §Ordem (passo 9); acrescentar a asserção correspondente em `tests/categorias/test_workflow.py` na mesma tarefa
- [X] T082 [P] [US5] Em `scripts/atualizar.sh` adicionar, depois do export, `"$VENV/src-etl-categorias" validar >>"$LOG" 2>&1 || falha "categorias inválidas"` e ajustar a numeração dos `log`, conforme contracts/fluxo-pipeline.md §Local
- [X] T083 [US5] Auditar o arquivo real: rodar `src-etl-categorias validar` sobre `estado/categorias_inferidas.json` (T045) e imprimir o conjunto de chaves dos registros e dos campos; confirmar 0 dados pessoais, 0 título/resumo em texto, 0 credenciais (SC-007; quickstart.md Cenário 11)

**Checkpoint**: arquivo versionado auditado; `validar` bloqueia commit de arquivo inválido. (US5 não depende da US2 e pode ser feita logo após a US1.)

---

## Phase 6: User Story 3 - Fallback para modelo local fora do CI (P2)

**Goal**: localmente, tentar o provedor atual (Mistral) e, em erro de acesso/pagamento/cota/rede persistente ou ausência de chave, usar o modelo local; publicar categorias novas no mesmo commit.

**Independent Test**: quickstart.md Cenários 6 e 10: `pytest -k "fallback or disjuntor or mistral"` e `atualizar.sh` com `SRC_NO_PUSH=1`.

- [X] T084 [US3] Escrever `tests/categorias/test_chave_env.py` (falhando) conforme research.md R7, FR-018 e FR-019: `obter_chave_mistral` nunca levanta exceção e devolve `None` sem chave; valor entre aspas com `#` é lido inteiro (reusando `credentials.load_env_values`); precedência `.env` > ambiente como hoje; `carregar_chave` mantém o contrato (`RuntimeError("Defina MISTRAL_KEY (ou MISTRAL_API_KEY) no .env")` sem chave) usado por `temas.py`, `relatorio_odt.py` e `extensionistas.py`
- [X] T085 [US3] Em `src/src_etl/categorias/config.py` implementar `obter_chave_mistral(env_path)` usando `src/src_etl/credentials.py::load_env_values` conforme T084
- [X] T086 [US3] Escrever `tests/categorias/test_mistral.py` (falhando) com `httpx.MockTransport` conforme contracts/classificador.md §Provedor atual e §Testes de contrato: 200 válido (identificador gravado = `model` da resposta), 401/402 (corpo `billing_no_api_budget_configured`)/403 levam a `ErroAcesso`, 429 seguido de 200 é repetido, 5xx persistente e timeout esgotam `tenacity` (4 tentativas) e levam a `ErroTransitorio`, `Retry-After` respeitado, 400 e JSON fora do schema levam a `ErroResposta`, sem chave levanta `ErroAcesso("sem chave")` sem requisição
- [X] T087 [US3] Em `src/src_etl/categorias/inferencia/mistral.py` implementar o `Classificador` da Mistral (`POST https://api.mistral.ai/v1/chat/completions`, `temperature: 0`, `response_format: json_object`, timeout 60 s, classificação de erros e `tenacity` conforme contracts/classificador.md §Erros e FR-010)
- [X] T088 [US3] Escrever em `tests/categorias/test_cadeia.py` os testes (falhando) do modo `local` conforme contracts/classificador.md §Erros, §Cadeias por modo e FR-010/SC-004: `ErroAcesso` abre o disjuntor e a **mesma** ação vai ao modelo local sem nova requisição à Mistral pelo resto da execução; `ErroTransitorio` esgotado também; Mistral saudável não inicia o modelo local; sem chave segue direto ao local; modelo local indisponível com Mistral falhando esvazia a cadeia; origens gravadas `provedor-atual` e `modelo-local`
- [X] T089 [US3] Em `src/src_etl/categorias/inferencia/cadeia.py` implementar o modo `local` (`[mistral, llamacpp]`), o disjuntor por provedor e o fallback imediato conforme T088
- [X] T090 [US3] Escrever em `tests/categorias/test_pipeline.py` os testes (falhando) de `pipeline.inferir` no modo `local` com classificadores falsos: fallback grava `origem: "modelo-local"`; todos indisponíveis termina sem exceção, sem corromper o arquivo e deixando as candidatas sem categoria (US3 cenário 4); sem chave não aborta (FR-008)
- [X] T091 [US3] Em `src/src_etl/categorias/pipeline.py` ligar `inferir` à cadeia por modo (`local`: Mistral via `config.obter_chave_mistral`, depois llamacpp) conforme T090
- [X] T092 [US3] Escrever em `tests/categorias/test_cli.py` os testes (falhando) de `--model` (padrão `mistral-small-latest`) e `--modo local` conforme contracts/cli-categorias.md §inferir
- [X] T093 [US3] Em `src/src_etl/categorias/cli.py` acrescentar `--model` ao subcomando `inferir` e repassar à cadeia conforme T092
- [X] T094 [US3] Em `src/src_etl/etl/enriquecer.py` reimplementar `carregar_chave` sobre `config.obter_chave_mistral` (quote-aware, aceita `#` entre aspas), mantendo a mensagem e o tipo de erro atuais, conforme T084 e research.md R7 (FR-018, FR-019)
- [X] T095 [US3] Escrever `tests/categorias/test_atualizar_sh.py` (falhando) com asserções de texto e `bash -n` sobre `scripts/atualizar.sh` conforme contracts/fluxo-pipeline.md §Local: etapa de inferência com `--modo local`, tratamento `case "$rc"` (0 segue; 4 vira "AVISO ALTO" e segue; outro aborta), `git fetch -q origin main` + `git merge-base --is-ancestor origin/main HEAD` antes do commit com mensagem de divergência, `git add` incluindo `estado/categorias_inferidas.json`, `SRC_NO_PUSH` e `SRC_SKIP_SCRAPE` preservados
- [X] T096 [US3] Em `scripts/atualizar.sh` substituir a etapa de enriquecimento antiga pelo bloco de inferência da contracts/fluxo-pipeline.md §Local (passo 4 após a coleta de participações; `rc` capturado; código 4 como aviso alto), incluir `estado/categorias_inferidas.json` no `git add` e a checagem de divergência com `origin/main` antes do commit, conforme T095 (FR-015, FR-022). Atualizar a numeração dos `log`

**Checkpoint**: `pytest -q tests/categorias -k "fallback or disjuntor or mistral or atualizar_sh or chave_env"` verde.

---

## Phase 7: User Story 4 - Inferência confiável, sem reprocessar e com falhas visíveis (P2)

**Goal**: `--limite` conta ações tentadas, tentativas negativas não são reenviadas, falha total sai com código 4, reinferência forçada e poda explícita.

**Independent Test**: quickstart.md Cenário 7: `pytest -q tests/categorias -k "limite or negativa or falha_total or exit_code"`.

- [X] T097 [US4] Escrever em `tests/categorias/test_cadeia.py` os testes (falhando) de `--limite` e `--orcamento-segundos` conforme FR-014, SC-006 e contracts/cli-categorias.md §inferir: com limite N e todos os provedores falhando, exatamente N ações são tentadas (sucessos, negativas e erros contam; requisições não); ao esgotar o orçamento não inicia novas ações e encerra o provedor
- [X] T098 [US4] Em `src/src_etl/categorias/inferencia/cadeia.py` implementar o limite por ações tentadas e o orçamento de segundos, com `encerrar()` no `finally`, conforme T097
- [X] T099 [US4] Escrever em `tests/categorias/test_pipeline.py` os testes (falhando) conforme US4 cenários 2-5, FR-013, FR-015, SC-003: resposta `INDEFINIDO` e confiança 0,4 persistem como `negativo`, não são publicadas e **não são reenviadas** na segunda execução (0 chamadas ao classificador falso); confiança mínima configurável aplicada a qualquer modelo (histórico dispensado); ≥1 candidata e nenhuma resposta válida resulta em `codigo_saida == 4`; resposta válida abaixo do limiar conta como resposta válida (não é 4); 0 candidatas resulta em 0; relatório traz `inferidas_agora`, `negativas_agora`, `tentadas`, `erros`
- [X] T100 [US4] Em `src/src_etl/categorias/pipeline.py` completar `inferir` com contagens `inferidas_agora`/`negativas_agora`/`tentadas`/`erros`, `--limite`, orçamento e o cálculo de `codigo_saida` 0/4 conforme T099 e contracts/cli-categorias.md §Códigos de saída
- [X] T101 [US4] Escrever em `tests/categorias/test_transform.py` os testes (falhando) de `candidatas(..., reinferir=..., campos=..., forcar=...)` conforme FR-020 e data-model.md §Candidata: com `--reinferir` os campos pedidos das ações listadas são candidatos mesmo havendo registro, mas só substituem com `forcar`; `--campo` restringe; erro na reinferência mantém o registro antigo inteiro, inclusive o hash
- [X] T102 [US4] Em `src/src_etl/categorias/transform.py` estender `candidatas` com `reinferir`/`campos`/`forcar` conforme T101
- [X] T103 [US4] Escrever em `tests/categorias/test_cli.py` os testes (falhando) de `inferir --limite --orcamento-segundos --reinferir --campo --forcar`, do atalho `reinferir --acao`, do código de saída 4 (nunca 0 em falha total, quickstart.md Cenário 7) e do subcomando `podar` (dry-run por padrão; `--invalidas`, `--orfaos`, `--escrever`), conforme contracts/cli-categorias.md
- [X] T104 [US4] Em `src/src_etl/categorias/cli.py` acrescentar ao `inferir` as opções `--limite`, `--orcamento-segundos`, `--reinferir`, `--campo`, `--forcar` e propagar o código de saída 4, conforme T103
- [X] T105 [US4] Em `src/src_etl/categorias/cli.py` registrar o subcomando `reinferir` (`--acao` repetível, `--campo`; equivale a `inferir --reinferir … --forcar`) conforme contracts/cli-categorias.md §reinferir
- [X] T106 [US4] Escrever `tests/categorias/test_podar.py` (falhando) conforme contracts/cli-categorias.md §podar, FR-017 e FR-021: dry-run não escreve; `--invalidas` remove só registros positivos fora das opções vigentes; `--orfaos` remove só ações ausentes; nada é removido em silêncio por `reaplicar`/`inferir`; reexecução idempotente (sem duplicar ou alterar registros inalterados, bytes idênticos)
- [X] T107 [US4] Em `src/src_etl/categorias/pipeline.py` implementar `podar(invalidas, orfaos, escrever)` conforme T106
- [X] T108 [US4] Em `src/src_etl/categorias/cli.py` registrar o subcomando `podar` conforme T103/T106

**Checkpoint**: `pytest -q tests/categorias -k "limite or negativa or falha_total or exit_code or podar"` verde.

---

## Phase 8: Polimento e transversal

- [X] T109 Escrever `tests/categorias/test_textos.py` (falhando) conforme FR-023 e quickstart.md Cenário 11: o texto das categorias inferidas gerado por `src/src_etl/dashboard/relatorio.py` não contém "Mistral" nem o número fixo "85" e cita as origens reais ou é neutro; `site/src/lib/painelTextos.ts` não contém "Mistral" nem "85 categorias" nas entradas de grande área/área temática (leitura do arquivo como texto)
- [X] T110 [P] Em `src/src_etl/dashboard/relatorio.py` (linhas ~720-727) tornar neutros os 3 textos de categorias inferidas (descrição de "Grande área" e "Área temática"), usando o número calculado e citando as origens reais ou apenas "modelo de IA", sem atribuir ao Mistral, conforme T109 e FR-023. Não alterar os outros usos de "Mistral" (temas, relatório ODT, extensionistas)
- [X] T111 [P] Em `site/src/lib/painelTextos.ts` (entradas "sd" e "ex" de grande área e as equivalentes de área temática) remover "85" e "Mistral" fixos, com texto neutro quanto à origem, conforme T109 e FR-023
- [X] T112 [P] Em `README.md` documentar a seção de enriquecimento: modelo `Qwen3-4B Q4_K_M` (Apache-2.0) com revisão `bc640142…` e SHA-256 fixados, runtime `llama.cpp` `b13098` (MIT), fluxo do CI (reaplicar, candidatas, inferir no runner, não bloqueante, arquivo commitado), uso local (`src-etl-categorias modelo baixar`, `src-etl-enrich --modo local`, fallback da Mistral, código de saída 4, `seed-historico`, `reinferir`, `podar`) e a garantia de que o CI não usa API externa de inferência (US2 cenário 5, FR-011). Atualizar o diagrama (linha ~19), a variável `MISTRAL_KEY` (linha ~98, "opcional, só uso local") e as linhas de comando (~146 e ~169)
- [X] T113 [P] Em `AGENTS.md` acrescentar uma seção curta (em português) sobre as categorias inferidas persistentes: arquivo `estado/categorias_inferidas.json` (sem PII, serialização estável, nunca editar à mão), modelo e licenças, versão fixada em `config/modelo-aberto.json`, comandos de `src-etl-categorias` e regra de que o CI não chama API externa de inferência
- [X] T114 [P] Em `pyproject.toml` incrementar `version` de `0.33.0` para `0.34.0` (nova funcionalidade retrocompatível). Não mexer em outras seções
- [X] T115 [P] Em `uv.lock` atualizar a entrada `name = "src-etl"` de `version = "0.33.0"` para `"0.34.0"`, em sincronia com T114
- [X] T116 [P] Em `src/src_etl/__init__.py` alinhar `__version__` (hoje `"0.30.0"`, defasado) para `"0.34.0"`, em sincronia com T114
- [X] T117 Rodar `pytest -q` (suíte completa, offline) e corrigir regressões; confirmar que o teste `modelo_real` aparece como deselected e que `tests/test_env_reader.py`, `tests/test_credentials.py` e `tests/test_export_pii.py` seguem verdes (constituição, Portões de Qualidade)
- [ ] T118 Validar o quickstart: executar os Cenários 0-11 de `specs/002-categorias-persistentes/quickstart.md` e registrar o resultado de cada um no próprio relatório da tarefa. O Cenário 8 (download de ~2,5 GB, 20 ações em < 15 min na máquina de referência, SC-005/FR-012) e os Cenários 5, 9 e 10 no GitHub (`workflow_dispatch`) exigem ambiente real e são marcados como manuais se não executáveis

---

## Dependências e ordem de execução

### Entre fases

- **Setup (1)**: sem dependências; T001-T007 todas `[P]`.
- **Fundacional (2)**: depende do Setup; **bloqueia todas as histórias**. Ordem interna: T008 → T009-T013 (mesmo arquivo, sequenciais) → T014/T015; T016/T017, T018-T020, T021/T022 e T023/T024 são cadeias independentes entre si, mas T020 exige T011, T022 exige T011, T024 exige T013.
- **US1 (3)**: depende da Fundacional. **US5 (5)**: depende da US1 (T045 gera o arquivo real) e **não** da US2.
- **US2 (4)**: depende da Fundacional e de T038-T043 (CLI/pipeline do US1); T048 e T074-T076 editam o mesmo workflow que T046.
- **US3 (6)**: depende da US2 (cadeia, `llamacpp`, `pipeline.inferir`). **US4 (7)**: depende da US2; as tarefas T097-T100 editam arquivos tocados pela US3, então rodam depois dela.
- **Polimento (8)**: depende das histórias desejadas; T118 é a última.

### Ordem das histórias

US1 (P1) → US2 (P1) → US5 (P1) → US3 (P2) → US4 (P2). Por serem independentes, a US5 pode vir logo após a US1, antes da US2.

### Dentro de cada história

Teste (falhando) → modelos/transform → load/extract → pipeline → CLI → arquivos de orquestração (workflow, script). O arquivo `.github/workflows/atualizar.yml` é editado em T046 → T074 → T075 → T076 → T081 (nesta ordem) e `scripts/atualizar.sh` em T047 → T082 → T096. `pipeline.py`, `cli.py`, `cadeia.py`, `transform.py` e `test_*.py` compartilhados são sempre sequenciais.

### Oportunidades de paralelismo

- **Setup**: T001-T007 juntos.
- **Fundacional**: após T008-T013, rodar em paralelo as cadeias (T014→T015), (T016→T017), (T018→T019→T020) e (T021→T022), pois tocam arquivos distintos.
- **US1**: T046 e T047 (arquivos distintos) após T043/T044.
- **US2**: as cadeias de arquivos distintos podem andar juntas: (T049→T050→T051), (T052→T053→T054), (T055→T056→T057), (T058→T059→T060); depois T061-T063 (transform) e T064-T065 (cadeia) aguardam T053/T060.
- **US5**: T081 e T082 em paralelo.
- **Polimento**: T110-T116 em paralelo (arquivos distintos), depois T117 e T118.

### Exemplo de execução paralela (Setup)

```text
T001 src/src_etl/categorias/__init__.py
T002 src/src_etl/categorias/inferencia/__init__.py
T003 pyproject.toml (pytest marker)
T004 tests/categorias/conftest.py
T005-T007 tests/fixtures/categorias/…
```

---

## Estratégia de implementação

### MVP primeiro (US1, com US5)

1. Concluir Setup e Fundacional.
2. Concluir a **US1** (T025-T047): `reaplicar`, `candidatas`, `relatorio`, `seed-historico` e o arquivo real com 169 ações. Isso, sozinho, devolve as categorias ao painel (SC-001) sem nenhum modelo.
3. Concluir a **US5** (T077-T083): `validar` e auditoria de privacidade, necessários antes de publicar o arquivo no repositório público.
4. **Parar e validar**: quickstart.md Cenários 1-4 e 11; só então publicar.

> Observação: até a US2 o workflow ainda tem `MISTRAL_KEY` e a etapa antiga de enriquecimento. O MVP é seguro porque a reaplicação roda após a coleta, mas a remoção do segredo (FR-007) só ocorre na US2. Recomenda-se entregar US2 logo em seguida.

### Entrega incremental

1. MVP (US1 + US5) → painel volta a exibir ≥169 categorias.
2. + US2 → CI sem chave, inferência no runner, só ações novas.
3. + US3 → fallback local e publicação local com o arquivo de categorias.
4. + US4 → limites, negativas, código 4, reinferência e poda.
5. Polimento (textos neutros, documentação, versão) e validação do quickstart.

---

## Rastreabilidade: requisitos e critérios para tarefas

| Requisito | Tarefas |
|---|---|
| FR-001 | T007, T009-T011, T020, T022, T045 |
| FR-002 | T025, T026, T037, T038, T046, T047 |
| FR-003 | T027, T028, T039, T099 |
| FR-004 | T025, T026, T031, T032 |
| FR-005 | T034-T036, T040, T043, T045 |
| FR-006 | T011, T025, T026, T077, T078 |
| FR-007 | T048, T064, T065, T074, T075 |
| FR-008 | T084, T085, T090, T091 |
| FR-009 (a-e) | a: T049-T051; b: T048, T058-T060, T066, T075; c: T064, T065, T066, T075; d: T061, T062, T067; e: T048, T076 |
| FR-010 | T086-T089, T091 |
| FR-011 | T049-T051, T112 |
| FR-012 | T059 (threads automáticos), T118 (Cenário 8, manual) |
| FR-013 | T061-T063, T099, T100 |
| FR-014 | T097, T098, T100 |
| FR-015 | T075, T095, T096, T099, T100, T103, T104 |
| FR-016 | T013, T029, T030, T031, T033, T038, T100 |
| FR-017 | T018, T020, T025, T026, T106-T108 |
| FR-018 | T084, T085, T094 |
| FR-019 | T084, T094 |
| FR-020 | T101-T105 |
| FR-021 | T021, T022, T034, T061, T063, T106, T107 |
| FR-022 | T095, T096, T076 |
| FR-023 | T109-T111 |
| FR-024 | T007, T014, T015, T025, T026, T061, T063 |
| SC-001 | T037, T045, T118 |
| SC-002 | T048, T066, T074, T118 (Cenário 9, manual) |
| SC-003 | T027, T028, T099 |
| SC-004 | T088, T089 |
| SC-005 | T118 (Cenário 8, manual; sem teste automatizado possível offline) |
| SC-006 | T097, T098 |
| SC-007 | T077, T078, T083 |
| SC-008 | T025, T026, T037 |
| SC-009 | T006, T048, T064, T066, T075 |

### Lacunas e ressalvas de rastreabilidade

- **Sem lacuna de cobertura**: todo FR-001..FR-024 e SC-001..SC-009 tem ao menos uma tarefa.
- **SC-005 e FR-012** só podem ser comprovados em ambiente real (download de ~2,5 GB, 12 núcleos e `workflow_dispatch` com ≤5 candidatas): ficam a cargo do T118 (manual). Offline, só se testa que o ciclo de vida e os timeouts funcionam (T058-T060).
- **SC-002 e SC-009 no GitHub** (publicação verde sem chave, passos *skipped* com 0 candidatas) são provados offline por asserções de texto no workflow (T048) e confirmados de fato no T118.
- **SC-001 ("não decresce entre execuções")** é garantido por reaplicação idempotente e por `upsert` que só acrescenta ou substitui sob `--forcar` (T037, T063, T106); a verificação ao longo de semanas é observacional.
- **Espelho opcional do modelo em release do repositório** (spec FR-009, Assumptions) é suportado pelo manifesto (`espelhos`, T050/T055/T057), mas **nenhuma tarefa cria a release**: é decisão operacional opcional (research.md R3) fora do escopo desta lista.
- **FR-012** não tem teste automático de recursos (RAM/CPU); depende do T118.
