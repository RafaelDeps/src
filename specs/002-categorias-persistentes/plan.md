# Implementation Plan: Categorias inferidas persistentes, CI sem API paga e fallback para modelo local

**Branch**: `002-categorias-persistentes` | **Date**: 2026-12-09 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/002-categorias-persistentes/spec.md`

**Note**: This template is filled in by the `/speckit.plan` command; its definition describes the execution workflow.

## Summary

As categorias inferidas (grande área CNPq e área temática de extensão) passam a ser **guardadas** em
`estado/categorias_inferidas.json`, versionado e sem PII, e **reaplicadas** a cada execução, logo depois da
coleta e antes da consolidação. Assim o painel deixa de depender de nova inferência. Só ações sem campo no SRC
e sem registro (positivo ou tentativa negativa) são enviadas a modelos.

Abordagem técnica:

1. **Persistência + reaplicação** (US1/US5): schema pydantic `ArquivoCategorias`, serialização estável ordenada
   por `acao_id`, gravação atômica, um hash SHA-256 de título+resumo por registro (texto da última inferência do registro),
   conferência de processo, e
   relatório FR-016. Carga inicial a partir do git (`6240c302`, 169 ações) com `git cat-file --batch`.
2. **CI sem API externa** (US2): `MISTRAL_KEY` sai do workflow. As candidatas são inferidas **dentro do
   runner** por **Qwen3-4B Q4_K_M** (Apache-2.0, GGUF oficial em revisão `bc640142…`, SHA-256 `7485fe6f…`),
   executado pelo **binário oficial `llama-server` do llama.cpp** (MIT, build `b13098`, 23 MB, SHA-256
   `6e9891c4…`). A saída é restringida por JSON Schema com `enum` das listas fechadas. O passo é não
   bloqueante, tem timeout, só roda com candidatas e commita o arquivo.
3. **Fallback local** (US3): cadeia `[Mistral → modelo local]` com classificação de erros (401/402/403 levam a
   fallback imediato; 429/5xx/timeout passam por `tenacity` e depois fallback) e disjuntor. Pesos e runtime
   são baixados com hash verificado para `~/.cache/src-etl/`, só quando o fallback é necessário.
4. **Confiabilidade** (US4): `--limite` conta ações tentadas; negativas são persistidas e não reenviadas; códigos
   de saída distintos (0/3/4); leitor `.env` quote-aware reaproveitado de `credentials.py`; textos do painel
   neutros quanto à origem.

Nenhuma dependência Python nova. O runtime e os pesos são artefatos externos fixados por um manifesto
versionado (`config/modelo-aberto.json`). Detalhes e evidências em [research.md](./research.md).

## Technical Context

**Language/Version**: Python 3.10+ (declarado no `pyproject.toml`; CI em 3.12; convenção do repo 3.11+)

**Primary Dependencies**: já existentes: `httpx` (Mistral, `llama-server` e downloads), `pydantic>=2.6`
(schemas), `tenacity>=8.2` (retry). Externos, não-Python, fixados por hash em `config/modelo-aberto.json`:
llama.cpp `llama-server` build `b13098` (MIT) e Qwen3-4B-Q4_K_M.gguf (Apache-2.0). Nenhum extra opcional
novo (research R2).

**Storage**: arquivo JSON versionado `estado/categorias_inferidas.json`; ações em `data/serra/acao_*.json`
(não versionado); relatório `data/categorias_relatorio.json` (não versionado); cache de modelo em
`${XDG_CACHE_HOME:-~/.cache}/src-etl/`

**Testing**: `pytest` (extra `dev` existente), offline: `httpx.MockTransport` para Mistral e `llama-server`,
classificadores falsos para a cadeia, repositório git temporário com commits sintéticos para o seed, fixtures
sintéticas sem PII em `tests/fixtures/categorias/`. Teste `@pytest.mark.modelo_real` opcional, pulado por padrão.

**Target Platform**: Linux x86_64, em GitHub-hosted `ubuntu-latest` (4 vCPU, 16 GB) e na máquina do mantenedor
(12 núcleos, 14 GB, sem GPU, nada instalado)

**Project Type**: projeto único (pacote Python `src_etl`, CLIs) + workflow do GitHub Actions + script bash

**Performance Goals**: SC-005: ≤20 ações locais em < 15 min; no CI, ≤5 candidatas em < 15 min, incluindo o
download de ~2,5 GB. Reaplicação de ~200 ações em segundos e sem rede.

**Constraints**: zero chamadas a API externa de inferência no CI; publicação nunca bloqueada pela inferência;
arquivo versionado sem PII; serialização idempotente byte a byte; licenças Apache-2.0/MIT verificadas no cartão
do tamanho exato; nada instalado globalmente; o modelo só é baixado ou executado com ≥1 candidata

**Scale/Scope**: ~207 ações (Campus Serra), ~110 sem grande área e ~104 sem área temática no SRC; carga
inicial de 169 ações; poucas ações novas por semana; um mantenedor

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

Constituição **v1.0.0** (`.specify/memory/constitution.md`, ratificada em 2026-10-13).

### Avaliação inicial (antes da Fase 0)

| Princípio / Regra | Situação |
|---|---|
| I. Extração Ética e Legal (NON-NEGOTIABLE) | **PASS**: a feature não cria coleta nova. O download de pesos públicos respeita a licença (Apache-2.0, com `LICENSE` no espelho opcional). Nenhuma credencial é commitada, e o secret da Mistral sai do CI. |
| II. HTTP Antes de Browser | **N/A**: sem navegador; tudo por `httpx`. |
| III. Resiliência e Falha Rápida | **PASS com ressalva**: `tenacity` em 429/5xx/timeout (Mistral, download, `llama-server`); arquivo corrompido gera falha explícita (código 3). **Ressalva**: o passo de inferência no CI é não bloqueante por exigência do spec (FR-009b). Ver *Complexity Tracking* nº 3. |
| IV. Transformação Validada e Determinística | **PASS**: pydantic em todo registro persistido e em toda resposta de modelo; transforms puros (reaplicar, candidatas, resultado, seed, hash); datas ISO 8601 UTC; dedup por `acao_id`; strings normalizadas (NFC + strip). |
| V. Carga Idempotente e Código Observável | **PASS**: upsert por `acao_id`, sem carimbo global, bytes idênticos em reexecução; metadados de origem por campo; relatório com contagens; `logging` estruturado no código novo; config fora do código (manifesto, CLI, env). |
| Segurança e Configuração | **PASS com ressalva**: `.env` continua só leitura e no `.gitignore`; menor privilégio (o CI perde um secret). **Ressalva**: os artefatos não-Python (runtime e pesos) não são declaráveis no `pyproject.toml`. Ver *Complexity Tracking* nº 2. |
| Fluxo de Desenvolvimento e Portões de Qualidade | **DESVIO JUSTIFICADO**: o repositório não segue hoje a estrutura `extract/ transform/ load/ models/ config.py pipeline.py` (tem `etl/` e `dashboard/`). Ver *Complexity Tracking* nº 1. Parsers (seed do git, respostas de modelo) testados contra fixtures; type hints e suíte obrigatórios. |

**Resultado do gate inicial**: aprovado. Nenhuma violação não justificada; três desvios registrados em
*Complexity Tracking*.

### Reavaliação pós-design (depois da Fase 1)

| Princípio / Regra | Situação após o design |
|---|---|
| I | **PASS**: o manifesto fixa licença e fonte; `validar` roda `auditar_pii` no arquivo. |
| II | **N/A** |
| III | **PASS com ressalva (inalterada)**: a falha da inferência no CI é **sinalizada** (código 4 registrado, `::warning::`, `$GITHUB_STEP_SUMMARY`, relatório JSON), não silenciada nem dada como sucesso. Falhas de schema do arquivo continuam bloqueando (reaplicar/validar). Erros por ação são contados e relatados. |
| IV | **PASS**: o schema da resposta é imposto duas vezes (gramática no llama.cpp e pydantic no Python); `extra="forbid"` no arquivo. |
| V | **PASS**: gravação atômica por ação concluída (sem perda em timeout); `RelatorioExecucao` com fonte, timestamp e contagens. |
| Segurança e Configuração | **PASS com ressalva (inalterada)**: runtime e pesos fixados por SHA-256 em manifesto versionado; download sem privilégios, para o cache do usuário. |
| Fluxo / E→T→L | **DESVIO JUSTIFICADO (inalterado)**: o pacote novo `src_etl/categorias/` adota internamente `extract.py`, `transform.py`, `load.py`, `models.py`, `config.py` e `pipeline.py`; o resto do repo não é reestruturado. |

**Resultado do gate pós-design**: aprovado. Os mesmos três itens de *Complexity Tracking* e nenhum novo.

## Project Structure

### Documentation (this feature)

```text
specs/002-categorias-persistentes/
├── plan.md              # This file (/speckit.plan command output)
├── research.md          # Phase 0 output (/speckit.plan command)
├── data-model.md        # Phase 1 output (/speckit.plan command)
├── quickstart.md        # Phase 1 output (/speckit.plan command)
├── contracts/           # Phase 1 output (/speckit.plan command)
│   ├── cli-categorias.md
│   ├── arquivo-categorias.md
│   ├── classificador.md
│   └── fluxo-pipeline.md
├── checklists/          # (já existente, do /speckit.clarify)
└── tasks.md             # Phase 2 output (/speckit.tasks command - NOT created by /speckit.plan)
```

### Source Code (repository root)

```text
src/src_etl/
├── categorias/                 # NOVO pacote, separação E→T→L interna
│   ├── __init__.py
│   ├── models.py               # OpcoesValidas, Origem, InferenciaCampo, RegistroCategoria, ArquivoCategorias,
│   │                           # RespostaModelo, ManifestoModelo, RelatorioExecucao (pydantic)
│   ├── config.py               # caminhos padrão, modo (auto/local/ci), leitura do manifesto, chave Mistral
│   │                           # via credentials.load_env_values (obter_chave_mistral)
│   ├── extract.py              # lê data/serra → AcaoVista; lê arquivo de categorias; lê histórico git (cat-file --batch)
│   ├── transform.py            # PURO: hash_conteudo, reaplicar, candidatas, resultado_para_campo,
│   │                           # mesclar_seed, upsert, relatorio
│   ├── load.py                 # grava arquivo (estável, atômico); grava (inferida)/_inferencia nas ações;
│   │                           # relatório JSON e $GITHUB_STEP_SUMMARY
│   ├── pipeline.py             # orquestra reaplicar / candidatas / inferir / seed / relatorio / validar / podar
│   ├── cli.py                  # src-etl-categorias (subcomandos) + main_enrich (alias src-etl-enrich)
│   └── inferencia/
│       ├── __init__.py
│       ├── base.py             # Protocol Classificador; ErroAcesso/ErroTransitorio/ErroResposta/ErroIndisponivel
│       ├── prompt.py           # prompt + JSON Schema da resposta (enum das listas)
│       ├── mistral.py          # provedor atual (httpx + tenacity; classificação de erros)
│       ├── llamacpp.py         # ciclo de vida do llama-server + cliente /v1/chat/completions
│       ├── modelo.py           # download verificado (HF/release + espelho em partes), cache XDG
│       └── cadeia.py           # cadeia por modo, disjuntor, --limite, orçamento, contagens
├── etl/
│   ├── enriquecer.py           # MODIFICADO: vira fachada compatível. Mantém API_URL, MODELO_PADRAO,
│   │                           # carregar_chave (agora quote-aware, mesmo contrato), reexporta listas,
│   │                           # enriquecer_acoes delega a categorias.pipeline; _cli → categorias.cli.main_enrich
│   └── ...                     # (inalterados)
├── dashboard/
│   ├── relatorio.py            # MODIFICADO: textos de categorias inferidas neutros (FR-023)
│   └── ...                     # temas/relatorio_odt/extensionistas inalterados (usam carregar_chave)
└── credentials.py              # (inalterado; load_env_values reutilizado)

config/modelo-aberto.json       # NOVO: manifesto fixado (modelo, runtime, hashes, licenças, parâmetros)
estado/categorias_inferidas.json# NOVO: arquivo versionado (gerado pelo seed-historico --escrever)

site/src/lib/painelTextos.ts    # MODIFICADO: texto neutro, sem "85"/"Mistral" fixos (FR-023)

.github/workflows/atualizar.yml # MODIFICADO: sem MISTRAL_KEY; reaplicar/candidatas/cache/inferir/validar; git add do estado
scripts/atualizar.sh            # MODIFICADO: mesma ordem; código 4 → aviso alto; checagem de divergência; git add do estado
pyproject.toml                  # MODIFICADO: console script src-etl-categorias; src-etl-enrich → categorias.cli:main_enrich;
                                # marcador pytest modelo_real
README.md                       # MODIFICADO: seção de enriquecimento (modelo, licença, revisão, fluxo CI/local)

tests/
├── categorias/
│   ├── test_models.py          # invariantes, extra=forbid, ordem natural, versão
│   ├── test_transform.py       # reaplicar (SRC prevalece, processo/hash divergente, inválida), candidatas, resultado
│   ├── test_load.py            # serialização estável, idempotência byte a byte, atomicidade, corrompido não sobrescrito
│   ├── test_seed.py            # repo git temporário com commits sintéticos
│   ├── test_mistral.py         # MockTransport: 401/402/403/429/5xx/timeout/400/JSON inválido
│   ├── test_llamacpp.py        # MockTransport: /health, resposta válida/inválida, encerramento
│   ├── test_modelo.py          # download com hash, hash divergente, espelho em partes, URL não fixada rejeitada
│   ├── test_cadeia.py          # fallback, disjuntor, --limite, orçamento, cadeia vazia → 4, 0 candidatas
│   ├── test_cli.py             # códigos de saída, --github-output, alias src-etl-enrich
│   ├── test_chave_env.py       # obter_chave_mistral/carregar_chave quote-aware, precedência, contrato de erro
│   ├── test_privacidade.py     # validar + auditar_pii; chaves permitidas
│   └── test_textos.py          # relatorio.py sem atribuição a provedor único
└── fixtures/categorias/        # ações sintéticas (sem PII) + estados de exemplo
```

**Structure Decision**: projeto único, estendendo o pacote `src_etl`. Todo o domínio "categorias inferidas" vai
para o **novo subpacote `src_etl/categorias/`**, que segue internamente a separação E→T→L exigida pela
constituição (`extract.py`, `transform.py`, `load.py`, `models.py`, `config.py`, `pipeline.py`) e isola os
provedores em `inferencia/`. O código existente muda pouco: `etl/enriquecer.py` vira fachada compatível para
preservar o console script `src-etl-enrich`, a API pública `enriquecer_acoes` e os três consumidores de
`carregar_chave`; `dashboard/relatorio.py` e `painelTextos.ts` só mudam no texto. A orquestração entre
comandos continua nos dois pontos atuais (`atualizar.yml` e `atualizar.sh`).

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| 1. Estrutura E→T→L da constituição seguida só no pacote novo (`src_etl/categorias/`); o resto do repo continua em `etl/` + `dashboard/` | A feature precisa separar extração (ações, git), transformação pura (reaplicar, candidatas) e carga (arquivo, ações), e isso é feito dentro do pacote novo | Reestruturar todo o repo em `extract/ transform/ load/` está fora do escopo do spec, mexeria em dezenas de imports e console scripts sem relação com a feature, e aumentaria o risco de regressão no CI semanal. Pôr o código novo direto em `etl/enriquecer.py` violaria ainda mais a separação. |
| 2. Dependências não-Python (binário `llama-server` e pesos GGUF) fora do `pyproject.toml` | O FR-009 exige runtime local e pesos fixados. Não há distribuição pip do llama.cpp com binário pronto | `llama-cpp-python` (declarável como extra) só tem **sdist** no PyPI e compila C++ por minutos no runner e na máquina sem toolchain; Ollama tem 1,68 GB e instalador com `sudo`. A mitigação é um manifesto versionado `config/modelo-aberto.json` com URL de revisão fixa e SHA-256 de cada artefato, baixado sem privilégios por `src-etl-categorias modelo baixar`. Isso dá reprodutibilidade equivalente. |
| 3. Passo de inferência do CI não bloqueante (tensão com o princípio III, "falhas MUST NOT ser tratadas como sucesso") | O FR-009b e a clarificação de 2026-12-09 exigem que a falha do modelo não impeça a publicação | Bloquear o CI deixaria o painel desatualizado por causa de uma etapa opcional (o SC-002 exige publicar mesmo com o modelo falhando). A falha **não é silenciada**: código 4 distinto, `::warning::`, resumo do job e relatório JSON com contagens. Falhas de dados (arquivo corrompido, schema) continuam bloqueantes. |

## Notas de execução do `/speckit.plan`

- `.specify/scripts/bash/setup-plan.sh --json` executado: copiou o template para este arquivo
  (`BRANCH=002-categorias-persistentes`).
- `.specify/extensions.yml` não existe, então os hooks `before_plan`/`after_plan` foram pulados.
- O comando não referencia script de atualização de contexto do agente, e não existe
  `.specify/scripts/bash/update-agent-context.sh`. Nada foi executado nesse sentido; fica registrado.
- Nenhum peso foi baixado e nada foi instalado. Hashes e tamanhos foram lidos nas APIs públicas do Hugging
  Face e do GitHub em 2026-12-09.
- Revisão do plano (2026-12-09): o mantenedor aprovou o plano e decidiu manter **um** `hash_conteudo` por
  registro, como no spec (FR-024), em vez de um por campo. As regras de gravação, atualização, carga
  histórica e sinalização estão em `data-model.md` (ciclo de vida do `hash_conteudo`) e em
  `contracts/arquivo-categorias.md`. Não há desvio do spec nesse ponto.
