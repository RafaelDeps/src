# SRC_ETL

Ferramenta de **ETL e análise das ações de extensão/ensino do SRC/Ifes**
(Sistema de Registro e Emissão de Certificados). Extrai ações públicas e
participações (com login), enriquece categorias com IA (persistidas entre execuções), consolida tudo e gera
um **painel analítico** publicável.

📊 **Painel do Campus Serra:** https://ifesserra-lab.github.io/src/

---

## O que ela faz

```mermaid
flowchart TD
    A["SRC público<br/>(Playwright)"] -->|src-etl| B["Ações (JSON)"]
    C["SRC autenticado<br/>(Playwright)"] -->|src-etl-part| D["Participações<br/>público-alvo + equipe, por atividade"]
    B --> D
    B -->|"src-etl-categorias (reaplicar + inferir, modelo aberto)"| E["Categorias vazias preenchidas<br/>(estado/categorias_inferidas.json)"]
    B --> F
    E --> F
    D --> F["src-etl-consolidate<br/><b>CONSOLIDADO</b> (1 JSON: ação + participações)"]
    F -->|src-etl-vinculadas| G["Programas → ações filhas"]
    F --> H["src-etl-painel · -site · -export"]
    G --> H
    H --> I["Painel HTML · mini-site · API JSON (sem PII) · llms.txt"]
```

## Modelo de dados

```mermaid
erDiagram
    ACAO ||--o{ ATIVIDADE : "tem"
    ACAO |o--o{ ACAO : "vincula (programa → filhas)"
    EXTENSIONISTA ||--o{ ACAO : "coordena"
    ATIVIDADE ||--o{ PUBLICO_ALVO : "atende"
    ATIVIDADE ||--o{ EQUIPE : "executada por"
    EXTENSIONISTA ||--o{ EQUIPE : "atua na equipe"

    ACAO {
        string acao_id PK
        string processo "Processo nº"
        string natureza "Extensão / Ensino"
        string tipo "Curso / Evento / Projeto"
        string titulo
        string coordenador
        string fomento
        string acao_vinculante "FK -> ACAO (programa)"
        string grande_area
        string area_tematica
        string relatorio_aprovado
        string data_cadastro
    }
    ATIVIDADE {
        string atividade_id PK
        string acao_id FK
        string num
        string nome
    }
    PUBLICO_ALVO {
        int total "contagem — sem PII"
        int aprovados
        int certificados
        string situacao "APROVADO / CURSANDO / ..."
    }
    EQUIPE {
        string nome "crédito público"
        string funcao "coordenador / bolsista / ..."
        string vinculo
    }
    EXTENSIONISTA {
        string nome PK
        string funcoes
        string anos_ativos
    }
```

> Privacidade: `PUBLICO_ALVO` (alunos atendidos) sai **apenas como contagens** — sem CPF,
> e-mail ou nome. `EQUIPE`/`EXTENSIONISTA` são crédito público de execução (nome + função).

## Instalação

```bash
pip install "git+https://github.com/ifesserra-lab/src.git"
playwright install chromium
```

Para a etapa autenticada e o enriquecimento, crie um `.env` (nunca commitado) a partir do
template `.env.example`:

```bash
cp .env.example .env
```

```
USER=seu_usuario_src
PASSWORD=sua_senha_src
MISTRAL_KEY=sua_chave_mistral     # opcional, só uso local (o CI nunca usa API externa de inferência)
```

> Se `USER`/`PASSWORD` não estiverem no `.env`, o ETL busca as credenciais no Infisical em
> runtime (sem gravá-las em disco) — veja [Credenciais (Infisical)](#credenciais-infisical).

## Credenciais (Infisical)

`USER`/`PASSWORD` são **opcionais** no `.env`. Na coleta autenticada (`src-etl-part`), a
resolução segue esta ordem:

1. `USER`/`PASSWORD` do `.env` (ou `SRC_USER`/`SRC_PASS` do ambiente) — usados **sem rede**.
2. Se algum estiver ausente, `src-user`/`src-password` são lidos do Infisical
   (Machine Identity / Universal Auth) **em memória**, apenas para a execução atual.

Os valores vindos do Infisical **nunca** são gravados no `.env` nem em qualquer outro arquivo,
cache ou log.

Para o fallback em runtime, configure a identidade de máquina (ambiente **ou** `.env`):

```bash
export INFISICAL_CLIENT_ID=...       # obrigatória
export INFISICAL_CLIENT_SECRET=...   # obrigatória
export INFISICAL_PROJECT_ID=...      # obrigatória
# opcionais:
export INFISICAL_HOST=https://app.infisical.com
export INFISICAL_ENV=dev
export INFISICAL_SECRET_PATH=/
```

- Lê **somente** `src-user` → `USER` e `src-password` → `PASSWORD`; demais segredos são ignorados.
- Saída mascarada por padrão; falhas transitórias (timeout/conexão/5xx) são repetidas com backoff
  exponencial e erros permanentes (401/403/404, config ausente) falham na hora, com mensagem acionável.
- Precedência das chaves de bootstrap: ambiente > `.env` > padrão.

## Passo a passo

```bash
# 1) Ações públicas de um campus (ou vários, ou todos)
src-etl --campus Serra --out data                 # um
src-etl --campus Serra Vitória --out data          # conjunto
src-etl --all --out data                           # todos
src-etl --campus Serra --workers 4 --out data      # paralelo (mais rápido)

# 2) Participações (público-alvo + equipe) — precisa de login
src-etl-part --from-index data/serra/_index.json --out data/participacoes --workers 3

# 3) Categorias: reaplicar as já inferidas e inferir só as ações novas
src-etl-categorias reaplicar --acoes data/serra
src-etl-enrich --acoes data/serra --modo local --min-conf 0.6   # alias de `src-etl-categorias inferir`

# 4) Consolidar ação + participações num único JSON
src-etl-consolidate --out data/serra_consolidado.json

# 5) Painel analítico (HTML, tema Horizon, 4 abas)
src-etl-painel --out docs/index.html
```

Relatórios separados, se preferir:

```bash
src-etl-report      --out relatorio.html      # visão geral
src-etl-indicadores --out indicadores.html    # indicadores avançados
src-etl-vinculadas  --acoes data/serra        # programas guarda-chuva (vínculos)
```

## Categorias inferidas (enriquecimento)

As categorias "Grande área" e "Área temática" que o SRC deixa vazias são inferidas por IA a partir de
título + resumo e **persistidas** em `estado/categorias_inferidas.json` (versionado, sem PII, serialização
estável; nunca editar à mão). Cada ação é inferida uma única vez: a cada coleta semanal as categorias já
inferidas são reaplicadas aos dados novos (`reaplicar`, sem modelo) e só as ações novas vão ao modelo.
Resultado negativo (`INDEFINIDO` ou confiança abaixo de `--min-conf`) também é registrado e não é reenviado.
Todo campo vazio é inferido quando possível, em qualquer natureza de ação (decisão do mantenedor).

- **Modelo aberto**: `Qwen3-4B Q4_K_M` (Apache-2.0), revisão `bc640142…` e SHA-256 fixados em
  `config/modelo-aberto.json`, executado pelo runtime `llama.cpp` build `b13098` (MIT) na máquina do mantenedor.
- **CI (GitHub Actions)**: só `reaplicar` (sem modelo, sem download). **O CI não faz inferência** nem usa
  API externa (sem `MISTRAL_KEY`); ações novas sem categoria no SRC ficam sem categoria até a próxima
  inferência local, que commita `estado/categorias_inferidas.json`. Motivo (avaliação de 2026-12-09): só
  ~5–12 ações/ano dependem do modelo, com precisão de 43–70% contra o rótulo oficial — não compensa
  baixar 2,5 GB e subir o llama.cpp no runner a cada semana.
- **Uso local**: `src-etl-categorias modelo baixar` (≈2,5 GB, uma vez), depois `src-etl-enrich --modo local`:
  usa a Mistral se houver `MISTRAL_KEY` e cai para o modelo local se ela falhar ou não houver chave.
  `--limite N` (ações tentadas) e `--orcamento-segundos S` limitam a execução.
- **Código de saída 4**: falha total de inferência (≥1 candidata e nenhuma resposta válida); o pipeline local
  avisa e segue com as categorias persistidas.
- **Manutenção**: `seed-historico` (carga inicial a partir do histórico git; dry-run por padrão),
  `reinferir --acao <id> [--campo ...]` (substitui o resultado de uma ação) e `podar` (remove categorias
  inválidas/órfãs; dry-run por padrão, só com `--escrever` grava).

## Comandos

| Comando | O que faz |
|---|---|
| `src-etl` | Baixa as ações públicas por campus (Playwright). `--workers` paraleliza. |
| `src-etl-part` | Público-alvo + equipe de cada atividade (login). `--workers` = N abas, 1 sessão. |
| `src-etl-categorias` | Categorias inferidas persistentes: `reaplicar`, `candidatas`, `inferir`, `reinferir`, `seed-historico`, `relatorio`, `validar`, `podar`, `modelo`. |
| `src-etl-enrich` | Alias de `src-etl-categorias inferir`: preenche "Grande área" / "Área temática" vazias (não-destrutivo). |
| `src-etl-consolidate` | Junta ação + participações num único JSON. |
| `src-etl-vinculadas` | Descobre ações filhas (programas guarda-chuva) na fonte oficial. |
| `src-etl-report` | Relatório-base (HTML agregado). |
| `src-etl-indicadores` | Indicadores avançados (alunos únicos, recorrência, turma...). |
| `src-etl-painel` | Painel único com 4 abas (visão geral, indicadores, rede, formados). |

## O painel (4 abas)

1. **Visão geral** — ações por natureza/tipo/fomento/ano, coordenadores, categorias (com inferência IA), certificação, ações sem participação.
2. **Indicadores** — alunos únicos vs participações, recorrência, tamanho de turma, aprovação/certificação por tipo, composição da equipe.
3. **Rede & programas** — programas guarda-chuva (LAMPEX, LEDS, "Ifes para todos") e rede de colaboração entre coordenadores.
4. **Formados na Extensão** — quantos formados participaram de ações de extensão (cruzamento com `data/formandos/`).

## Uso como biblioteca (Python)

```python
from src_etl import run, run_participacoes, processos_de_index, gerar_painel

run("Serra", out_dir="data")                                   # 1) ações
run_participacoes(processos_de_index("data/serra/_index.json"),
                  out_dir="data/participacoes", workers=3)     # 2) participações
gerar_painel(out_html="docs/index.html")                       # 5) painel
```

## Privacidade (importante)

- As **participações contêm dados pessoais** (nome, CPF, e-mail de alunos).
  Ficam **apenas locais** em `data/` (no `.gitignore`) — **nunca** commite nem publique.
- O **painel e os relatórios são agregados** (contagens, sem nomes/CPF/e-mail).
  São seguros para publicação; coordenadores(as) são dado público do sistema.
- Use somente com **acesso autorizado** ao SRC.

## Publicação (GitHub Pages via CI)

O painel é gerado **localmente** (onde ficam os dados) e commitado em `docs/`.
O workflow [`.github/workflows/pages.yml`](.github/workflows/pages.yml) faz o
deploy no GitHub Pages a cada push em `docs/` — o CI **não** acessa dados nem
credenciais.

## Desenvolvimento

```bash
pip install -e ".[dev]"
playwright install chromium
pytest
```

## Licença

MIT.
