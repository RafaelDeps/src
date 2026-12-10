# Phase 0 — Research: Categorias inferidas persistentes, CI sem API paga e fallback para modelo local

Decisões técnicas que fundamentam o `plan.md`. Pesquisa feita em 2026-12-09. Todos os itens que o
*Technical Context* marcava como "NEEDS CLARIFICATION" estão fechados aqui. Os hashes, tamanhos e
revisões foram lidos na API pública do Hugging Face (`/api/models/<repo>/revision/main` e
`/api/models/<repo>/tree/main`) e na API de releases do GitHub nessa data. **Nenhum peso foi baixado nesta
etapa.**

Fatos do repositório usados como evidência (todos verificados em 2026-12-09):

- `src/src_etl/etl/enriquecer.py`: `carregar_chave()` levanta `RuntimeError` sem chave; o `.env` é lido
  com `split("#")` ingênuo; `--limite` só conta sucessos (`continue` antes do teste do limite); `_cli`
  sempre devolve 0; o retry de 429 é um laço manual com `time.sleep`.
- `.github/workflows/atualizar.yml` e `scripts/atualizar.sh` executam `src-etl → src-etl-part →
  src-etl-enrich → consolidate → vinculadas → export → commit` e só fazem `git add docs/api docs/llms.txt`.
- `data/` está no `.gitignore`; `docs/` é publicado no GitHub Pages.
- `src/src_etl/credentials.py` já tem `load_env_values`/`parse_env_value` (quote-aware, BOM/CRLF).
- Os outros usos da Mistral (`dashboard/temas.py::descrever_temas(gerar=True)`,
  `dashboard/relatorio_odt.py` com `--sugestoes`, `dashboard/extensionistas.py::gerar_resumos`) importam
  `API_URL`, `MODELO_PADRAO` e `carregar_chave` de `etl/enriquecer.py`. Nenhum deles roda no pipeline
  semanal (são acionados por opção explícita ou leem só o cache).
- Textos que citam a origem: `dashboard/relatorio.py` (linhas ~720–730, "inferidas por IA (Mistral)"),
  `site/src/lib/painelTextos.ts` ("85 categorias inferidas por IA (Mistral)", copiado de
  `docs/painel.html`) e `site/src/pages/painel.astro` ("inferidas por IA", já neutro quanto ao provedor).
- Histórico (script de contagem em `git show`, sem gravar nada): o commit `6240c302` (2026-08-30) tem 202
  ações em `docs/api/acoes/<id>.json` (mais um `index.json` em formato de lista), **169 ações com ao menos
  um campo "(inferida)"** (104 de grande área e 100 de área temática), **0 categorias fora das listas
  fechadas** e 0 casos com campo do SRC e "(inferida)" preenchidos ao mesmo tempo. Comparado a ele,
  `86836da1` acrescentaria 1 campo e diverge em 4; `695a656c` acrescentaria 2 e diverge em 6. Os 202
  `acao_id` de `6240c302` existem no `HEAD` com o mesmo processo (0 divergências, 0 removidas). Hoje o
  `HEAD` publica só 1 grande área inferida.

---

## R1 — Modelo de pesos abertos (FR-009, FR-011, FR-012)

**Decision**: **Qwen3-4B**, arquivo GGUF oficial do publicador, quantização **Q4_K_M**, com revisão e hash
fixados:

| Item | Valor |
|---|---|
| Repositório | `Qwen/Qwen3-4B-GGUF` (publicado pela própria equipe Qwen) |
| Revisão (commit HF) | `bc640142c66e1fdd12af0bd68f40445458f3869b` (lastModified 2025-05-21) |
| Arquivo | `Qwen3-4B-Q4_K_M.gguf` |
| Tamanho | 2 497 280 256 bytes (≈ 2,33 GiB) |
| SHA-256 (LFS oid) | `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5` |
| Licença (cartão do tamanho exato) | `apache-2.0`: metadado do cartão de `Qwen/Qwen3-4B-GGUF` e de `Qwen/Qwen3-4B` |
| Parâmetros | 4,0 B (3,6 B sem embeddings) |
| Português | listado explicitamente entre as 119 línguas do Qwen3 (linha indo-europeia: "English, French, Portuguese, …") |
| Modo de raciocínio | híbrido; desligado por requisição com `chat_template_kwargs: {"enable_thinking": false}` (o template do GGUF injeta `<think>\n\n</think>` vazio quando `enable_thinking` é falso) |

O identificador gravado nos registros (campo `modelo`) é
`Qwen/Qwen3-4B-GGUF@bc640142c66e1fdd12af0bd68f40445458f3869b:Qwen3-4B-Q4_K_M.gguf`.

**Rationale**:
- A licença Apache-2.0 foi conferida **no cartão do tamanho e da variante exatos**, como o FR-011 exige,
  e não na família. A família tem armadilhas: `Qwen/Qwen2.5-3B-Instruct` está sob `qwen-research`, então
  "Qwen" não implica Apache.
- O GGUF vem do **próprio publicador**, com um único arquivo por quantização, e não de um quantizador
  terceiro. A proveniência fica mais simples de auditar.
- O português consta explicitamente na lista de línguas, e o modelo tem boa aderência a instruções e a
  JSON. Como a saída é **restringida por gramática** (R2: JSON Schema com `enum` das listas fechadas), o
  modelo só precisa escolher, e não formatar.
- Com ~2,5 GB, cabe com folga no runner (16 GB RAM, 14 GB SSD) e na máquina do mantenedor (14 GB RAM, sem
  GPU).

**Alternatives considered**:

| Candidato | Licença (cartão exato) | Q4_K_M | Português | Por que não |
|---|---|---|---|---|
| `Qwen/Qwen3-4B-Instruct-2507` | Apache-2.0 | 2 497 281 120 B (só GGUF de terceiros, p.ex. `unsloth/…-GGUF`, rev. `a06e946b…`) | sim (família Qwen3) | Seria o mais natural (só modo não-raciocínio), mas **não há GGUF oficial**: `Qwen/Qwen3-4B-Instruct-2507-GGUF` não existe (HTTP 401 no HF). Fica como troca futura, bastando editar o manifesto (R3). |
| `microsoft/Phi-4-mini-instruct` (3,8 B) | MIT | 2 491 874 272 B (só GGUF de terceiros, `unsloth/Phi-4-mini-instruct-GGUF`) | listado, mas o cartão avisa que "Languages other than English will experience worse performance" (Multilingual MMLU 49,3) | Qualidade em português declaradamente inferior e sem GGUF oficial. |
| `ibm-granite/granite-4.0-micro` (3 B) | Apache-2.0 | 2 099 502 528 B, **GGUF oficial com assinatura `.sig`** (rev. `55cded3d…`, sha256 `97c417dc…`) | listado explicitamente (12 línguas) | É o melhor **reserva**: menor e cabe num asset de release sem dividir (R3). Perde para o Qwen3-4B em amplitude multilíngue e em histórico de uso para classificação em PT. Fica documentado como alternativa pronta no manifesto. |
| Mistral 7B Instruct | Apache-2.0 | ≈ 4,4 GB | bom | Fora do alvo de ~4B; o dobro do tempo de CPU. |
| Ministral 3B/8B | Mistral Research/Commercial (não permissiva) | — | — | **Proibida** pelo FR-011. |
| Llama 3.x / Gemma | Llama Community / Gemma Terms | — | — | **Proibidas** pelo FR-011. |

Fontes: [Qwen/Qwen3-4B-GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF),
[Qwen/Qwen3-4B](https://huggingface.co/Qwen/Qwen3-4B), [blog Qwen3](https://qwenlm.github.io/blog/qwen3/),
[Qwen/Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507),
[Qwen/Qwen2.5-3B-Instruct](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct) (licença `qwen-research`),
[microsoft/Phi-4-mini-instruct](https://huggingface.co/microsoft/Phi-4-mini-instruct),
[ibm-granite/granite-4.0-micro](https://huggingface.co/ibm-granite/granite-4.0-micro),
[ibm-granite/granite-4.0-micro-GGUF](https://huggingface.co/ibm-granite/granite-4.0-micro-GGUF).

**Parâmetros de geração**: `temperature=0`, `seed` fixo e `max_tokens=128`. O resumo vai no prompt
truncado em `max_chars_resumo` (padrão 2000, configurável). O hash (R4) usa o texto **inteiro**. A
recomendação da Qwen de evitar decodificação gulosa vale para o modo de raciocínio. Com gramática
restrita e raciocínio desligado, `temperature=0` dá reprodutibilidade, e a persistência garante o SC-008
de qualquer forma.

**Confiança**: autodeclarada pelo modelo (campo do JSON), como já acontece com a Mistral, com o limiar
`--min-conf` (0,6). Usar logprobs do token da categoria seria mais bem calibrado, mas depende do runtime
e não existe na API da Mistral. Fica como melhoria futura e não muda o formato do arquivo (o campo
continua sendo `confianca: float`).

---

## R2 — Runtime local (FR-009, FR-011, FR-012)

**Decision**: **llama.cpp, binário pré-compilado oficial** `llama-server` (CPU, Linux x86_64), versão
fixada por tag de build e SHA-256. O processo é gerenciado pelo próprio Python (subprocesso
`127.0.0.1:<porta livre>`) e chamado via `httpx`, que já é dependência. **Não há nova dependência Python e
não há `[project.optional-dependencies]`.**

| Item | Valor |
|---|---|
| Release | `ggml-org/llama.cpp`, tag `b13098` (publicada em 2026-12-09) |
| Asset | `llama-b13098-bin-ubuntu-x64.tar.gz` |
| Tamanho | 23 835 603 bytes (≈ 23 MB) |
| SHA-256 (digest do asset) | `6e9891c4d3af850a1f879aae301e2cc0c45f30d5da2efae9551788cfe2e627e8` |
| Licença | MIT (API de licença do GitHub para `ggml-org/llama.cpp`) |

Invocação (ver `contracts/classificador.md`):
`llama-server -m <gguf> --host 127.0.0.1 --port <livre> -c 4096 -t <núcleos> -np 1 --jinja --reasoning-budget 0 --no-webui`.
Prontidão via `GET /health` (503 durante o carregamento, 200 `{"status":"ok"}` quando pronto). Requisição
`POST /v1/chat/completions` com `response_format: {"type": "json_schema", "json_schema": {"schema": …}}` e
`chat_template_kwargs: {"enable_thinking": false}`. O `LD_LIBRARY_PATH` aponta para o diretório do
binário, porque o tarball traz as `.so` do ggml ao lado do executável.

**Como a saída JSON é forçada**: o JSON Schema da resposta (`contracts/classificador.md`) declara
`grande_area`/`area_tematica` como `enum` das listas fechadas mais `"INDEFINIDO"`, e
`confianca_*` como `number` em `[0, 1]`. O llama.cpp converte o schema em gramática GBNF, então o modelo
**não consegue** emitir categoria fora da lista nem JSON inválido. A validação pydantic do lado Python
continua obrigatória (constituição IV). Não se envia `grammar` junto com `json_schema`: há relatos de
`400 Either "json_schema" or "grammar" can be specified, but not both`.

**Timeouts**: `/health` com prazo de 120 s para carregar; 180 s por requisição (`httpx` timeout); orçamento
total da execução em segundos (`--orcamento-segundos`, R6). Ao esgotar o orçamento, nenhuma nova ação é
iniciada, o que já foi feito é salvo e o servidor é encerrado (`terminate` → `kill` após 10 s).

**Instalação reprodutível**: `src-etl-categorias modelo baixar` baixa o tarball e o GGUF, confere o
SHA-256 e extrai em `${XDG_CACHE_HOME:-~/.cache}/src-etl/` (R3). É idêntico no `ubuntu-latest` e na
máquina do mantenedor (Arch, glibc mais nova que a do build). Não usa `sudo`, serviço de sistema nem
instalação global.

**Desempenho esperado** (a medir no Cenário 8 do `quickstart.md`): 4B em Q4_K_M na CPU, com prompt de
~400–700 tokens e saída de ~40 tokens, deve levar ~10–25 s por ação com 4 vCPU e ~5–10 s com 12 núcleos.
Somando o carregamento (~10 s) e o download no CI (~2,5 GB), 5 candidatas ficam bem abaixo dos 15 min do
SC-005, e 20 ações locais abaixo de 15 min.

**Rationale**:
- O binário tem **23 MB**. O tarball Linux do Ollama tem **1,68 GB** (`ollama-linux-amd64.tar.zst`, v0.40.21,
  inclui bibliotecas de GPU), e o instalador oficial (`install.sh`) usa `sudo` e cria serviço systemd.
- llama.cpp aceita **JSON Schema → gramática** diretamente e permite fixar o artefato por digest SHA-256
  publicado na própria release.
- O GGUF é carregado por **caminho de arquivo** verificado por hash. No Ollama, o modelo vem do registro
  por tag (`qwen3:4b`), que é mutável, ou de `hf.co/…`, que exige conversão e armazenamento próprios, o
  que dificulta fixar a revisão.

**Alternatives considered**:
- *Ollama* (MIT; `format` aceita JSON Schema desde dez/2024): rejeitado pelo tamanho, pelo instalador com
  privilégios e pelo modelo identificado por tag mutável.
- *`llama-cpp-python`* (MIT, v0.3.38): seria declarável no `pyproject` como extra, mas o PyPI só publica
  **sdist** e compila C++ com CMake na instalação (minutos no runner, exige toolchain local). Além disso,
  acompanha o llama.cpp com atraso. Rejeitado.
- *Compilar llama.cpp do fonte no CI*: reprodutível, mas lento e sem ganho frente ao binário com digest.

Fontes: [llama.cpp server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md),
[release b13098](https://github.com/ggml-org/llama.cpp/releases/tag/b13098),
[guia json_schema + enable_thinking](https://www.simplified.guide/_export/xhtml/llama-cpp/server-constrain-json-schema),
[issue 11847 (json_schema × grammar)](https://github.com/ggml-org/llama.cpp/issues/11847),
[Ollama structured outputs](https://ollama.com/blog/structured-outputs),
[llama-cpp-python no PyPI](https://pypi.org/project/llama-cpp-python/).

---

## R3 — Origem do download, verificação, espelho e cache (FR-009 a/c)

**Decision**:
1. **Manifesto versionado** `config/modelo-aberto.json` (pydantic `ManifestoModelo`, ver `data-model.md`)
   com URL, revisão, nome, tamanho e SHA-256 do GGUF e do runtime, licenças e parâmetros de geração.
   Trocar de modelo ou runtime significa editar só esse arquivo (configuração fora do código, constituição
   V).
2. **Fonte primária**: `https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/<revisão>/Qwen3-4B-Q4_K_M.gguf`
   (URL com **commit fixo**, não `main`) e o asset da release do llama.cpp.
3. **Verificação**: download em streaming para `<destino>.part`, SHA-256 calculado durante a escrita,
   comparação com o manifesto e `rename` atômico. Hash divergente faz o `.part` ser apagado e a fonte ser
   tratada como falha, passando à próxima. Retry `tenacity` (4 tentativas, backoff exponencial) para
   5xx/timeout/conexão; 4xx não é repetido.
4. **Espelho opcional** em release do próprio repositório (`modelo-aberto-v1`): o limite real é **"Each
   file included in a release must be under 2 GiB"** (2 147 483 648 bytes). O Q4_K_M do Qwen3-4B tem
   2 497 280 256 bytes, **acima do limite**, então o espelho guarda o arquivo em **partes**
   (`split -b 1900M`). O manifesto lista as partes em ordem com seus SHA-256. O baixador concatena e
   confere o **SHA-256 do arquivo inteiro**, que é o mesmo da fonte primária. O espelho carrega também o
   `LICENSE` Apache-2.0 do modelo. Publicar o espelho é **passo manual e opcional do mantenedor**
   (redistribuição de artefato de terceiro no repositório público); o pipeline funciona sem ele
   (`espelhos: []`). Com o Granite-4.0-micro (2 099 502 528 B), o arquivo caberia inteiro.
5. **Cache do Actions**: `actions/cache` no diretório `~/.cache/src-etl/` com chave
   `modelo-aberto-${{ hashFiles('config/modelo-aberto.json') }}`, executado **só quando há candidatas**. O
   limite é 10 GB por repositório, e entradas sem acesso por mais de 7 dias são removidas. Com execução
   semanal, o cache fica no limiar da expiração, então o **download é o caminho normal** e o cache é
   apenas um bônus (premissa do spec).
6. **Local**: o mesmo diretório de cache, com download **preguiçoso** só quando o fallback local for de
   fato necessário (R6). `--sem-baixar-modelo` desativa o download e falha com motivo explícito.

**Rationale**: a revisão fixa e o hash tornam o artefato imutável e auditável. O manifesto concentra a
política de versão. O espelho em partes contorna o limite real do GitHub sem trocar de modelo.

**Alternatives considered**:
- *`huggingface_hub` (biblioteca)*: rejeitado por ser dependência a mais para um GET com verificação que
  o `httpx` já resolve.
- *Git LFS no repositório*: rejeitado pela cota de LFS e porque o peso entraria no histórico do
  repositório público.
- *Trocar para o Granite só para caber no espelho sem partes*: rejeitado como padrão (R1). Fica como
  alternativa documentada.

Fontes: [GitHub — About releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases),
[GitHub — Dependency caching](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching).

---

## R4 — Arquivo de categorias persistidas (FR-001, FR-006, FR-017, FR-021, FR-024)

**Decision**: `estado/categorias_inferidas.json`, versionado. Fica fora de `data/` (ignorado) e fora de
`docs/` (publicado no Pages, o que evita servir o arquivo como página). Formato (detalhes em
`data-model.md` e `contracts/arquivo-categorias.md`):

- Objeto raiz `{"versao_schema": 1, "registros": [...]}`, **sem carimbo global de data**, para que uma
  reexecução sem mudanças produza bytes idênticos (FR-021).
- `registros` ordenados por `acao_id` em **ordem natural** (numérica quando só dígitos, senão lexicográfica),
  sem duplicatas.
- Serialização estável: `json.dumps(..., ensure_ascii=False, indent=2)`, chaves na ordem do modelo
  pydantic, `\n` final, UTF-8. A gravação é **atômica** (arquivo temporário no mesmo diretório +
  `os.replace`).
- Por registro: `acao_id`, `processo`, **um único `hash_conteudo`** (`sha256:<hex>`) e um bloco por campo
  (`grande_area`, `area_tematica`). Cada bloco é `null` ou tem `status ∈ {positivo, negativo}`, `categoria`
  (só se positivo), `motivo` (só se negativo: `indefinido` | `confianca_baixa`), `origem ∈ {histórica,
  provedor-atual, modelo-local, ci-modelo-aberto}`, `modelo` (identificador exato; `null` só na origem
  `histórica`), `data` (ISO 8601 UTC), `confianca` (`null` só na `histórica`) e `ref_commit` (só na
  `histórica`).
- **Hash de título+resumo, um por registro** (FR-024, decisão do mantenedor na revisão do plano):
  `sha256(normaliza(título) + "\n" + normaliza(resumo))`, onde `normaliza` = NFC + `split()`/`" ".join`
  (colapsa espaços) + strip.
  - **Quando é gravado ou atualizado**: (a) na criação do registro, seja pelo seed ou pela primeira
    inferência de qualquer campo; (b) sempre que **qualquer** campo do registro recebe resultado novo
    (positivo ou negativo), por inferência ou por reinferência forçada. Nesses casos passa a valer o hash
    do texto **atual** da ação. Não é alterado por `reaplicar`, `relatorio` ou `validar` (que nunca escrevem
    o arquivo), nem quando uma reinferência dá erro (o registro antigo fica intacto).
  - **Campos inferidos em datas diferentes**: o hash reflete o texto da **última inferência do registro**.
    Consequência aceita: se título ou resumo mudaram entre a inferência do primeiro campo e a do segundo, a
    divergência do primeiro campo **deixa de ser detectável** depois que o segundo é gravado. Mitigação: na
    execução que vai sobrescrever o hash, a divergência ainda é detectada **antes** da gravação. Ela entra
    no relatório (`hash_divergente`) e gera um aviso no log ("hash do registro <id> atualizado; o campo <c>
    foi inferido sobre texto anterior"), então o fato fica registrado no relatório e no log daquela
    execução. A correção é a reinferência forçada (FR-020) do campo antigo.
  - **Regra de sinalização**: em toda execução (`reaplicar`, `inferir`, `relatorio`), se o
    `hash_conteudo` do registro difere do hash do texto atual da ação de mesmo `acao_id` (com processo
    conferido), o `acao_id` entra em `hash_divergente`. A categoria persistida **continua sendo aplicada**,
    sem reinferência automática e sem alterar o arquivo.
- **Conferência de processo** (FR-006): se `registro.processo != ação["Processo nº"]`, nada do registro é
  aplicado, a divergência é relatada e a ação **não** vira candidata (só a reinferência forçada resolve,
  para evitar alternância entre execuções).
- Ausente ou vazio: aviso e segue sem reaplicação. JSON inválido ou falha no schema: exceção explícita
  (código 3), **sem sobrescrever** (FR-017). Categoria fora das listas: não aplicada, relatada, mantida no
  arquivo (a remoção só acontece por `podar --invalidas`, local e explícito).

**Rationale**: o JSON ordenado com um registro por bloco gera diffs pequenos e conflitos raros. O
pydantic valida na borda. Nada pessoal é gravado (título e resumo só como hash; o processo já é público em
`docs/api/acoes/*.json`).

**Alternatives considered**:
- *Objeto indexado por `acao_id` com `sort_keys`*: rejeitado porque a ordem lexicográfica põe "99" depois
  de "5677"; a lista com ordem natural lê melhor.
- *CSV/JSONL*: rejeitado; os metadados por campo ficam aninhados de modo natural em JSON, e o JSONL perde
  o `versao_schema`.
- *SQLite versionado*: rejeitado por ser binário e ter diff ilegível.
- *Dentro de `docs/api/`*: rejeitado porque o arquivo seria publicado e misturaria estado interno com a API.

---

## R5 — Carga inicial a partir do histórico git (FR-005)

**Decision**: subcomando `src-etl-categorias seed-historico`, que faz **dry-run por padrão** e só grava com
`--escrever`.

- **Extração**: `git ls-tree -r --name-only <commit> -- docs/api/acoes/` seguido de **um único**
  `git cat-file --batch` com `<commit>:<caminho>` para ler os ~200 blobs sem 200 processos. O commit é
  validado antes com `git rev-parse --verify <commit>^{commit}`. A data vem de
  `git show -s --format=%aI <commit>`.
- **Filtro**: blobs que não sejam objeto JSON são ignorados (p.ex. `docs/api/acoes/index.json`, que é
  lista). Exige `acao_id` e `Processo nº`.
- **Validação**: cada `<campo> (inferida)` não vazio tem de pertencer à lista fechada atual (casamento
  exato após `strip`). Fora da lista, é descartado e relatado. Se o campo original do SRC estava preenchido
  naquele commit, o registro não é criado (em `6240c302` não há nenhum caso).
- **Registro**: `origem="histórica"`, `modelo=null`, `confianca=null`, `data` = data do commit,
  `ref_commit` = hash curto. O `hash_conteudo` **do registro** é calculado no seed com o título e o resumo
  **do commit de maior precedência que cria o registro**. O resumo completo está em
  `docs/api/acoes/<id>.json`; `busca.json` é que trunca. Campos acrescentados de commits de menor
  precedência não alteram esse hash.
  - *Por que calcular no seed, e não deixar nulo*: o texto daquele commit é exatamente o que a inferência
    histórica leu. Com o hash calculado, já na primeira execução aparece qualquer mudança feita no SRC
    desde agosto, e o campo continua obrigatório no schema (sem caso especial de `null`).
  - *Alternativa rejeitada*: hash nulo até a primeira comparação. Ele seria preenchido com o texto
    **atual**, o que apagaria em silêncio as mudanças ocorridas desde a inferência e enfraqueceria o
    FR-024.
- **Commits e conflitos**: padrão **só `6240c302`**, que basta para o SC-001 (169 ações). `--commit` é
  repetível e define **precedência na ordem dada**. Um commit posterior na lista só **acrescenta campos
  ausentes** e nunca substitui. Conflitos (mesmo campo, valores diferentes) são relatados. Medido: unir
  `86836da1` acrescentaria 1 campo (4 conflitos), e `695a656c` acrescentaria 2 (6 conflitos). A
  instabilidade entre execuções da Mistral aconselha não unir por padrão.
- **Idempotência**: o seed nunca substitui um registro já existente que não seja histórico (`provedor-atual`,
  `modelo-local`, `ci-modelo-aberto`). Executado de novo, produz bytes idênticos.

**Rationale**: `git cat-file --batch` é rápido e roda sem rede. A precedência explícita torna os conflitos
determinísticos.

**Alternatives considered**:
- *`git show` por arquivo*: correto, mas lança ~200 processos. Fica como fallback.
- *Ler os `data/serra` antigos*: não existem, porque `data/` nunca foi versionado.
- *União de todos os commits por padrão*: rejeitada pelos conflitos medidos.

Testes: repositório git **temporário** criado no teste com commits sintéticos (sem PII), cobrindo lista
`index.json`, categoria inválida, campo do SRC preenchido, precedência e conflitos (constituição: parsers
contra fixtures).

---

## R6 — Fluxo no CI e no `atualizar.sh` (FR-002, FR-007, FR-009, FR-015, FR-022)

**Decision**: ordem única nos dois fluxos (detalhe em `contracts/fluxo-pipeline.md`):

```text
src-etl → src-etl-categorias reaplicar → src-etl-part → src-etl-categorias candidatas
       → src-etl-enrich (inferir) → src-etl-consolidate → src-etl-vinculadas → src-etl-export
       → src-etl-categorias validar → commit (docs/api, docs/llms.txt, estado/categorias_inferidas.json)
```

- `reaplicar` vem **depois** da coleta, que reescreve `data/serra`, e **antes** da consolidação (FR-002).
  Arquivo corrompido gera código 3: o **CI falha** sem publicar e o `atualizar.sh` aborta (`falha`),
  conforme a constituição III e o FR-017.
- `candidatas --github-output` grava `candidatas=<N>` em `$GITHUB_OUTPUT`. Os passos de cache e de
  inferência têm `if: steps.candidatas.outputs.candidatas != '0'` (FR-009c, SC-009). A inferência também
  é um no-op quando há 0 candidatas.
- **Passo de inferência no CI**: `src-etl-enrich --modo ci --limite 25 --orcamento-segundos 1200`, com
  `timeout-minutes: 25` e `continue-on-error: true` como **rede de segurança**. O próprio passo captura o
  código (`rc=0; … || rc=$?`), emite `::warning::` com a contagem quando `rc != 0`, escreve o relatório em
  `$GITHUB_STEP_SUMMARY` e sai com 0. A falha fica **sinalizada** (anotação, resumo e código registrado),
  não silenciada (FR-009b).
- **`--modo ci`** (ou `auto` com `GITHUB_ACTIONS=true`): a cadeia de classificadores **contém apenas** o
  modelo aberto, mesmo que exista `MISTRAL_KEY` no ambiente (FR-007). A origem registrada é
  `ci-modelo-aberto`.
- **`MISTRAL_KEY` removida** do `env:` do job e do comentário de secrets do `atualizar.yml`. O secret no
  GitHub pode ser apagado pelo mantenedor (ação manual, fora do código).
- **Commit do CI**: `git add docs/api docs/llms.txt estado/categorias_inferidas.json`, precedido de
  `src-etl-categorias validar`, que impede commitar arquivo inválido. Mantêm-se o `concurrency` e o
  `[skip ci]`.
- **`atualizar.sh`**: os mesmos passos (renumerados 1/8…8/8). `src-etl-enrich --modo local` com tratamento
  `rc=0; "$VENV/src-etl-enrich" … || rc=$?`: com `rc=4` (falha total), `log "AVISO ALTO: …"` e segue; com
  `rc=3`, `falha`; com outro `rc≠0`, `falha`. Publicação: `git add` passa a incluir
  `estado/categorias_inferidas.json`. **Antes do commit**, `git fetch origin main` e
  `git merge-base --is-ancestor origin/main HEAD`; se divergente, `falha "repositório local divergente de
  origin/main"` **sem tocar** o arquivo local (FR-022). `SRC_SKIP_SCRAPE=1` pula também reaplicar e
  inferir.
- **Códigos de saída** do `src-etl-enrich` / `src-etl-categorias inferir`: `0` sucesso (inclui 0
  candidatas, sucesso parcial e orçamento esgotado com ≥1 resposta válida), `2` uso inválido (argparse),
  `3` erro de arquivo (categorias corrompidas/ilegíveis, ações ilegíveis, falha de gravação), `4` falha
  total de inferência (≥1 candidata tentada e 0 respostas válidas; o motivo vai no log e no relatório). Os
  demais subcomandos seguem a mesma tabela (`contracts/cli-categorias.md`); `seed-historico` usa ainda `5`
  (commit inexistente ou erro do git).

**Rationale**: cumpre a ordem das clarificações. O gate de candidatas evita baixar 2,5 GB à toa. O passo
não bloqueante tem duas camadas: orçamento interno, que termina de forma limpa e salva, e
`timeout-minutes`, que é a garantia dura.

**Alternatives considered**:
- *Inferência num job separado com upload de artefato*: rejeitado; mais complexo e sem ganho (o modelo
  cabe no mesmo runner).
- *Só `continue-on-error`*: rejeitado como mecanismo principal porque esconde o código; mantido apenas
  como rede de segurança.
- *Falhar o CI quando a inferência falha*: rejeitado pelo FR-009b.

---

## R7 — Erros do provedor, disjuntor, `--limite` e leitor `.env` (FR-008, FR-010, FR-014, FR-018, FR-019)

**Decision**:
- **Cliente Mistral** (`categorias/inferencia/mistral.py`, `httpx` + `tenacity`):
  - sem chave → `ErroAcesso("sem chave")`, **sem nenhuma requisição**;
  - **401/402/403** → `ErroAcesso`, imediato e sem retry. O 402 com código `2314` /
    `billing_no_api_budget_configured` é o caso real observado;
  - **429, 5xx, `httpx.TimeoutException`, `httpx.TransportError`** → `ErroTransitorio`, repetido com
    `tenacity` (`stop_after_attempt(4)`, `wait_exponential(multiplier=1, max=30)`, respeitando
    `Retry-After` quando presente). Esgotadas as tentativas, o disjuntor abre;
  - outros 4xx (400/404/422) e resposta não-JSON ou fora do schema → `ErroResposta`: erro **daquela ação**,
    sem fallback e sem abrir o disjuntor.
- **Cadeia/disjuntor** (`categorias/inferencia/cadeia.py`): no modo local, a ordem é `[mistral, modelo-local]`;
  no modo ci, `[modelo-aberto]`. `ErroAcesso` ou tentativas transitórias esgotadas **abrem o disjuntor**:
  o provedor é descartado pelo resto da execução e **a mesma ação** é tentada no próximo da cadeia, sem
  voltar ao provedor (FR-010). Modelo local indisponível (download recusado ou falho, binário que não
  sobe, `/health` sem resposta) faz a cadeia esvaziar. As candidatas restantes são contadas como
  "não tentadas por indisponibilidade" e o resultado é código 4 se nenhuma resposta válida tiver sido
  obtida.
- **`--limite N`** conta **ações tentadas**: positivas, negativas e com erro (FR-014). O fallback da mesma
  ação não conta duas vezes. O teste do limite fica **antes** de iniciar cada ação, e não depois de um
  `continue`.
- **Leitor `.env`**: `etl/enriquecer.py::carregar_chave()` passa a usar
  `credentials.load_env_values` (quote-aware, BOM/CRLF), mantendo a precedência atual (`.env` autoritativo
  > ambiente; `MISTRAL_KEY` > `MISTRAL_API_KEY`) **e o mesmo contrato de erro** (`RuntimeError` sem chave).
  Assim `temas`, `relatorio_odt` e `extensionistas` continuam idênticos: funcionam com chave e falham só
  quando acionados explicitamente sem chave, sem afetar o pipeline semanal (FR-019). Nova função
  `obter_chave_mistral(env_path) -> str | None` para a cadeia, que não levanta exceção (FR-008).
  `CredentialsError` de leitura do `.env` vira "sem chave" com aviso no log.

**Rationale**: separa erros permanentes (falta de acesso) de transitórios e de erros por ação. Reusa o
padrão de `credentials.py` (R5 da feature 001: `tenacity`, só transitórios).

**Alternatives considered**:
- *Contar requisições no limite*: rejeitado pelo FR-014.
- *Disjuntor por N falhas consecutivas*: dispensável, porque a exaustão do retry `tenacity` já é o sinal
  de "falha persistente".
- *Mudar `carregar_chave` para devolver `None`*: rejeitado; quebraria o contrato dos três outros usos.

---

## R8 — Interface de CLI e textos do painel (FR-016, FR-020, FR-023)

**Decision**: novo console script **`src-etl-categorias`** com subcomandos. O `src-etl-enrich` fica como
**alias compatível** de `src-etl-categorias inferir`, com as mesmas opções antigas (`--acoes`, `--model`,
`--min-conf`, `--limite`) mais as novas:

| Subcomando | Função |
|---|---|
| `reaplicar` | aplica o arquivo aos `data/serra/acao_*.json`, sem modelo (FR-002) |
| `candidatas` | conta/lista candidatas por campo; `--github-output` |
| `inferir` (= `src-etl-enrich`) | infere candidatas com a cadeia; `--modo {auto,local,ci}`, `--limite`, `--min-conf`, `--orcamento-segundos`, `--reinferir ACAO_ID…`, `--campo {grande_area,area_tematica,ambos}`, `--sem-baixar-modelo` |
| `reinferir` | atalho para `inferir --reinferir … --forcar`, que substitui o positivo ou negativo existente (FR-020) |
| `seed-historico` | carga inicial a partir do git (R5) |
| `relatorio` | contagens do FR-016 (texto, `--json`, `--github-summary`) |
| `validar` | valida schema e privacidade do arquivo (código 3 se inválido) |
| `podar` | remoção **local e explícita** de registros inválidos ou órfãos (`--invalidas`, `--orfaos`, dry-run por padrão) |
| `modelo baixar\|verificar\|caminho` | gerencia runtime e pesos (R3) |

Relatório FR-016 em cada `reaplicar`/`inferir`: log estruturado, `data/categorias_relatorio.json` (não
versionado) e `$GITHUB_STEP_SUMMARY` quando definido.

**Textos (FR-023)**: neutros quanto à origem.
- `dashboard/relatorio.py`: "`{n}` categorias inferidas automaticamente a partir de título e resumo
  (marcadas como inferidas)". A explicação passa a dizer "deduzidas por modelos de linguagem (inferências
  anteriores reaplicadas, modelo aberto executado no próprio CI ou, localmente, o provedor atual ou um
  modelo local), sempre dentro da tabela oficial e só quando a confiança atinge o mínimo configurado
  (padrão 60%)".
- `site/src/lib/painelTextos.ts`: o mesmo texto, sem o número fixo "85" (o número vem do `painel.json`).
- `site/src/pages/painel.astro`: já neutro ("inferida por IA"), mantido.
- O texto "Resumo gerado por IA (Mistral)" de `dashboard/site.py` (extensionistas) **não muda**, porque
  esses resumos continuam vindo da Mistral (fora do escopo).

**Rationale**: um único ponto de entrada para o domínio "categorias". Preserva o nome do comando usado
pelo CI, pelo script, pelo README e pela API pública (`enriquecer_acoes` continua exportado e delega ao
novo pipeline).

**Alternatives considered**:
- *Vários console scripts (`src-etl-reapply`, `src-etl-seed`…)*: rejeitado por poluir o `pyproject`.
- *Flags no próprio `src-etl-enrich`*: rejeitado; misturaria operações sem modelo (reaplicar, validar)
  com inferência.

---

## Nota de processo

O comando `.opencode/commands/speckit.plan.md` desta versão **não menciona** script de atualização do
contexto do agente, e `.specify/scripts/bash/` não tem `update-agent-context.sh`, só
`check-prerequisites.sh`, `common.sh`, `create-new-feature.sh`, `resolve-template.sh`, `setup-plan.sh` e
`setup-tasks.sh`. Não há `.specify/extensions.yml`, então os hooks antes e depois foram pulados.
