# Contract: fluxo do pipeline no CI (`atualizar.yml`) e local (`scripts/atualizar.sh`)

Deriva de FR-002, FR-007–FR-009, FR-015, FR-022 e de `research.md` R6. A ordem é a mesma nos dois ambientes.

## Ordem

| # | Passo | Comando | Falha |
|---|---|---|---|
| 1 | ações públicas | `src-etl --campus Serra --out data --workers 4` | bloqueia |
| 2 | **reaplicar** | `src-etl-categorias reaplicar --acoes data/serra` | código 3 bloqueia; arquivo ausente só gera aviso |
| 3 | participações | `src-etl-part --from-index data/serra/_index.json --out data/participacoes --workers 3` | bloqueia |
| 4 | **candidatas** | `src-etl-categorias candidatas [--github-output]` | bloqueia (só falha com arquivo corrompido, que o passo 2 já teria pegado) |
| 5 | **inferir** | `src-etl-enrich --modo ci\|local …` | **não bloqueia** (CI: FR-009b; local: código 4 é aviso alto) |
| 6 | consolidar | `src-etl-consolidate --out data/serra_consolidado.json` | bloqueia |
| 7 | vínculos | `src-etl-vinculadas --acoes data/serra` | bloqueia |
| 8 | export | `src-etl-export … --out docs` | bloqueia |
| 9 | **validar** | `src-etl-categorias validar` | bloqueia (não commita arquivo inválido) |
| 10 | commit + push | `git add docs/api docs/llms.txt estado/categorias_inferidas.json` | CI: bloqueia; local: divergência de `origin/main` gera falha explícita (FR-022) |

## CI: `.github/workflows/atualizar.yml` (diferenças em relação ao atual)

```yaml
jobs:
  atualizar:
    runs-on: ubuntu-latest
    env:
      SRC_USER: ${{ secrets.SRC_USER }}
      SRC_PASS: ${{ secrets.SRC_PASS }}
      # MISTRAL_KEY REMOVIDA (FR-007); comentário de secrets atualizado
    steps:
      # … checkout, setup-python, instalar, raspar ações …
      - name: Reaplicar categorias persistidas
        run: src-etl-categorias reaplicar --acoes data/serra
      # … raspar participações …
      - name: Contar candidatas a inferência
        id: candidatas
        run: src-etl-categorias candidatas --acoes data/serra --github-output
      - name: Cache do modelo aberto
        if: steps.candidatas.outputs.candidatas != '0'
        uses: actions/cache@v4            # fixar no major corrente, como os demais actions
        with:
          path: ~/.cache/src-etl
          key: modelo-aberto-${{ hashFiles('config/modelo-aberto.json') }}
      - name: Inferir candidatas (modelo aberto no runner, não bloqueante)
        if: steps.candidatas.outputs.candidatas != '0'
        timeout-minutes: 25
        continue-on-error: true           # rede de segurança caso o timeout mate o passo
        run: |
          rc=0
          src-etl-enrich --acoes data/serra --modo ci --min-conf 0.6 \
            --limite 25 --orcamento-segundos 1200 || rc=$?
          if [ "$rc" -ne 0 ]; then
            echo "::warning title=Inferência de categorias::falhou (código $rc); candidatas publicadas sem categoria. Ver resumo do job."
          fi
          exit 0
      # … consolidar, vínculos, exportar …
      - name: Validar arquivo de categorias
        run: src-etl-categorias validar
      - name: Commit + push (dispara o deploy)
        run: |
          # … git config …
          git add docs/api docs/llms.txt estado/categorias_inferidas.json
          # … commit "[skip ci]" + push como hoje …
```

Garantias:
- Nenhuma chamada a API externa de inferência no CI: `--modo ci` não tem Mistral na cadeia, e o
  ambiente não tem a chave (FR-007, SC-002).
- 0 candidatas fazem cache e inferência serem pulados, sem download (SC-009).
- O relatório FR-016 vai para `$GITHUB_STEP_SUMMARY` em `reaplicar` e `inferir`, incluindo `hash_divergente`
  (registros cujo hash único de título+resumo difere do texto atual). Isso só sinaliza: não bloqueia, não
  reinfere e não altera o arquivo.
- O `hash_conteudo` do registro só muda no passo 5, quando algum campo da ação recebe resultado novo
  (`contracts/arquivo-categorias.md`).
- `concurrency: atualizar-dados` mantido (sem execuções concorrentes).

## Local: `scripts/atualizar.sh` (diferenças em relação ao atual)

```bash
log "2/8 reaplicando categorias persistidas…"
"$VENV/src-etl-categorias" reaplicar --acoes data/serra >>"$LOG" 2>&1 || falha "src-etl-categorias reaplicar"

log "4/8 inferindo categorias de ações novas…"
rc=0
"$VENV/src-etl-enrich" --acoes data/serra --modo local --min-conf 0.6 >>"$LOG" 2>&1 || rc=$?
case "$rc" in
  0) ;;
  4) log "AVISO ALTO: inferência de categorias falhou totalmente (código 4) — seguindo com as categorias persistidas." ;;
  *) falha "src-etl-enrich (código $rc)" ;;
esac

# … consolidar, vínculos, export …
"$VENV/src-etl-categorias" validar >>"$LOG" 2>&1 || falha "categorias inválidas"

git add docs/api docs/llms.txt estado/categorias_inferidas.json >>"$LOG" 2>&1 || true
# … sem mudanças → sai; SRC_NO_PUSH=1 → sai …
git fetch -q origin main >>"$LOG" 2>&1 || falha "git fetch"
git merge-base --is-ancestor origin/main HEAD \
  || falha "repositório local divergente de origin/main — rode 'git pull --rebase' e publique de novo (arquivo de categorias local preservado)"
git commit … && git push origin main …
```

Garantias:
- Sem `MISTRAL_KEY`: a cadeia vai direto ao modelo local, e o pipeline não é interrompido (FR-008).
- Código 4 vira aviso alto e o fluxo segue publicando com o que já estava persistido (FR-015).
- O arquivo de categorias entra no mesmo commit+push (FR-022). Se o repositório local estiver divergente,
  a publicação falha **antes** do commit, e o arquivo no disco fica intacto.
- `SRC_SKIP_SCRAPE=1` pula os passos 1–7 (inclusive reaplicar e inferir), como hoje.
