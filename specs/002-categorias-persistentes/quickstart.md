# Quickstart & Validation: Categorias inferidas persistentes

Guia executável para provar que a feature atende ao spec. Campos e formatos estão em
[`data-model.md`](./data-model.md); comandos e códigos de saída em
[`contracts/cli-categorias.md`](./contracts/cli-categorias.md); o fluxo em
[`contracts/fluxo-pipeline.md`](./contracts/fluxo-pipeline.md); os provedores em
[`contracts/classificador.md`](./contracts/classificador.md). Este arquivo não duplica esses detalhes.

## Pré-requisitos

- Python 3.10+ e o projeto instalado (`uv sync` ou `pip install -e '.[dev]'`). **Nenhuma** dependência Python nova.
- Checkout com histórico completo, para o seed (`git fetch --unshallow` se necessário).
- Os cenários 1–7 e 9–11 rodam **offline e sem modelo**. O cenário 8 baixa ~2,5 GB (uma vez) para
  `~/.cache/src-etl/`.
- Para cenários com dados reais: `data/serra/acao_*.json` gerados por `src-etl --campus Serra --out data`.
  Sem eles, use o diretório de fixtures sintéticas dos testes (`tests/fixtures/categorias/acoes/`).

## Cenário 0 — suíte de testes (todas as US, sem rede)

```bash
pytest -q
```
**Esperado**: tudo verde. O marcador `modelo_real` é pulado por padrão.

## Cenário 1 — carga inicial do histórico (US1-4, FR-005, SC-001)

```bash
src-etl-categorias seed-historico                 # dry-run
src-etl-categorias seed-historico --escrever
src-etl-categorias validar && git diff --stat estado/
src-etl-categorias seed-historico --escrever && git diff --quiet estado/ && echo "idempotente"
```
**Esperado**: o dry-run informa **169 ações** (104 de grande área, 100 de área temática), 0 inválidas e 0
conflitos (commit único). O arquivo é criado com `origem: "histórica"`, `ref_commit: "6240c302"`, confiança
e modelo nulos, e `hash_conteudo` **do registro** calculado com título+resumo do próprio `6240c302`. A segunda
execução não altera nenhum byte. Logo em seguida, `src-etl-categorias relatorio` lista em `hash_divergente` as
ações cujo texto mudou no SRC desde 2026-08-30.

## Cenário 2 — reaplicação sem modelo (US1, FR-002, SC-001, SC-008)

```bash
src-etl-categorias reaplicar --acoes data/serra
src-etl-categorias candidatas --acoes data/serra --listar
src-etl-consolidate --out data/serra_consolidado.json
python -c "import json;d=json.load(open('data/serra_consolidado.json'));print(sum(1 for a in d['acoes'] if a.get('Grande área conhecimento (inferida)') or a.get('Área temática principal (inferida)')))"
```
**Esperado**: ≥169 ações com categoria inferida. Nenhuma conexão de rede (rode com a rede desligada ou
com `HTTPS_PROXY=http://127.0.0.1:9` para provar). O arquivo de categorias não muda (`git diff --quiet estado/`).
Só ações novas aparecem em `candidatas`.

## Cenário 3 — SRC prevalece, processo divergente, hash divergente (US1-3/5, FR-004, FR-006, FR-024)

Com fixtures sintéticas: (a) ação com `Grande área conhecimento` preenchida e registro persistido; (b) registro
com `processo` diferente; (c) ação com resumo alterado; (d) registro histórico só com grande área, cujo resumo
mudou, e que recebe área temática por inferência (classificador falso, em teste).
```bash
src-etl-categorias reaplicar --acoes tests/fixtures/categorias/acoes --arquivo tests/fixtures/categorias/estado.json
src-etl-categorias relatorio --acoes tests/fixtures/categorias/acoes --arquivo tests/fixtures/categorias/estado.json --json
```
**Esperado**: (a) sem `(inferida)` e listada em `obsoletos_src`; (b) nada aplicado, em `processo_divergente` e
fora de `candidatas`; (c) categoria aplicada, listada em `hash_divergente`, e o hash no arquivo inalterado;
(d) na execução da inferência, o `acao_id` aparece em `hash_divergente` com aviso no log. Depois dela, o
`hash_conteudo` do registro passa a ser o do texto atual, e a execução seguinte não sinaliza mais. Essa é a
consequência documentada do hash único por registro (`data-model.md`).

## Cenário 4 — arquivo ausente, vazio, corrompido e categoria inválida (FR-017)

```bash
src-etl-categorias reaplicar --arquivo /tmp/nao-existe.json; echo "rc=$?"    # aviso, rc=0
printf '{"versao_schema": 1, "registros": [' > /tmp/quebrado.json
cp /tmp/quebrado.json /tmp/quebrado.antes
src-etl-categorias reaplicar --arquivo /tmp/quebrado.json; echo "rc=$?"       # rc=3
cmp /tmp/quebrado.antes /tmp/quebrado.json && echo "não sobrescrito"
```
**Esperado**: rc 0 com aviso; rc 3 com mensagem explícita e o arquivo intacto. Um registro com categoria fora
das listas (fixture) não é aplicado, aparece em `categoria_invalida` e continua no arquivo, até
`podar --invalidas --escrever`.

## Cenário 5 — CI sem chave, 0 candidatas (US2-1/3, FR-007, SC-002, SC-009)

```bash
env -u MISTRAL_KEY -u MISTRAL_API_KEY GITHUB_ACTIONS=true \
  src-etl-enrich --acoes tests/fixtures/categorias/acoes_sem_candidatas; echo "rc=$?"
ls ~/.cache/src-etl 2>/dev/null || echo "nada baixado"
```
**Esperado**: `candidatas=0`, rc 0, nenhum download e nenhum processo `llama-server`. No GitHub, rode o
workflow por `workflow_dispatch` e confira que os passos "Cache do modelo aberto" e "Inferir candidatas" aparecem
como *skipped* e que a publicação acontece.

## Cenário 6 — fallback local por erro de acesso (US3, FR-010, SC-004)

Via testes de contrato (`tests/categorias/test_cadeia.py`, `test_mistral.py`) com `httpx.MockTransport`:
```bash
pytest -q tests/categorias -k "fallback or disjuntor or mistral"
```
**Esperado**: 401/402/403 e chave ausente levam à mesma ação no modelo local, **sem** nova requisição à
Mistral pelo resto da execução. 429/5xx são repetidos 4× e depois vão ao fallback. Mistral saudável não
inicia o modelo local. As origens gravadas são `provedor-atual` e `modelo-local`.

## Cenário 7 — limite, negativas e falha total (US4, FR-013–FR-015, SC-003, SC-006)

```bash
pytest -q tests/categorias -k "limite or negativa or falha_total or exit_code"
```
**Esperado**: com `--limite 3` e todos os provedores falhando, exatamente 3 ações são tentadas. Uma resposta
`INDEFINIDO` é persistida como `negativo/indefinido` e não é reenviada na segunda execução (0 chamadas). Uma
resposta com confiança 0,4 fica `negativo/confianca_baixa`. Com ≥1 candidata e cadeia indisponível, rc = 4;
com 0 candidatas, rc = 0.

## Cenário 8 — modelo aberto real na máquina de referência e no runner (FR-009, FR-012, SC-005)

```bash
src-etl-categorias modelo baixar && src-etl-categorias modelo verificar
time env -u MISTRAL_KEY src-etl-enrich --acoes data/serra --modo local --limite 20
pytest -q -m modelo_real
```
**Esperado**: hashes conferidos (`7485fe6f…` para o GGUF, `6e9891c4…` para o runtime). 20 ações em **< 15 min**
na máquina de referência (12 núcleos, 14 GB). Registros com `origem: "modelo-local"` e
`modelo: "Qwen/Qwen3-4B-GGUF@bc640142…:Qwen3-4B-Q4_K_M.gguf"`. No CI (`workflow_dispatch` com ≤5 candidatas),
o passo de inferência inclui o download e termina em < 15 min, e o commit do bot inclui
`estado/categorias_inferidas.json` com `origem: "ci-modelo-aberto"`.

## Cenário 9 — falha do modelo no CI não bloqueia (US2-4, FR-009b)

Rode o workflow com o manifesto apontando para um SHA-256 errado (branch de teste) ou com
`--orcamento-segundos 1`.
**Esperado**: anotação `::warning::` "Inferência de categorias … falhou (código 4)", passo marcado como
sucesso, consolidação, export e publicação concluídos, e candidatas sem categoria.

## Cenário 10 — publicação local e divergência (US3-5, FR-022)

```bash
SRC_NO_PUSH=1 bash scripts/atualizar.sh && git diff --cached --name-only | grep estado/categorias_inferidas.json
```
Para a divergência: crie um commit em `origin/main` por outro clone, rode `bash scripts/atualizar.sh`.
**Esperado**: no primeiro caso, o arquivo de categorias aparece no stage junto com `docs/api`. No segundo,
"repositório local divergente de origin/main", nenhum commit criado e o arquivo local intacto.

## Cenário 11 — privacidade, textos e outros usos (US5, FR-006, FR-018, FR-019, FR-023, SC-007)

```bash
src-etl-categorias validar
python -c "import json;d=json.load(open('estado/categorias_inferidas.json'));print({k for r in d['registros'] for k in r})"
grep -n "Mistral" src/src_etl/dashboard/relatorio.py site/src/lib/painelTextos.ts || echo "textos neutros"
pytest -q tests/test_env_reader.py tests/categorias/test_chave_env.py
```
**Esperado**: as chaves são só `{acao_id, processo, grande_area, area_tematica}`; `auditar_pii` passa. Não há
"Mistral" nos textos de categorias (o resumo de extensionistas em `site.py` continua citando, o que é
correto). Chave com `#` entre aspas é lida inteira. `src-etl-temas --descrever`, sem chave, continua
falhando com a mensagem de sempre, sem afetar o pipeline.
