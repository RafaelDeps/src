# Contract: arquivo `estado/categorias_inferidas.json`

Formato versionado no repositório público. Deriva de FR-001, FR-005, FR-006, FR-013, FR-017, FR-021, FR-024 e
SC-007. A fonte de verdade é o schema pydantic `ArquivoCategorias` (`data-model.md`); o JSON Schema abaixo é a
versão legível e serve de teste de contrato.

## Exemplo

```json
{
  "versao_schema": 1,
  "registros": [
    {
      "acao_id": "108",
      "processo": "23158.000916/2013-02",
      "hash_conteudo": "sha256:9c0e…(64 hex)",
      "grande_area": {
        "status": "positivo",
        "categoria": "Ciências Sociais Aplicadas",
        "motivo": null,
        "origem": "histórica",
        "modelo": null,
        "data": "2026-08-30T00:00:00Z",
        "confianca": null,
        "ref_commit": "6240c302"
      },
      "area_tematica": {
        "status": "negativo",
        "categoria": null,
        "motivo": "confianca_baixa",
        "origem": "ci-modelo-aberto",
        "modelo": "Qwen/Qwen3-4B-GGUF@bc640142c66e1fdd12af0bd68f40445458f3869b:Qwen3-4B-Q4_K_M.gguf",
        "data": "2026-12-13T06:20:11Z",
        "confianca": 0.41,
        "ref_commit": null
      }
    }
  ]
}
```

## JSON Schema (draft 2020-12)

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "required": ["versao_schema", "registros"],
  "properties": {
    "versao_schema": {"const": 1},
    "registros": {"type": "array", "items": {"$ref": "#/$defs/registro"}}
  },
  "$defs": {
    "registro": {
      "type": "object",
      "additionalProperties": false,
      "required": ["acao_id", "processo", "hash_conteudo", "grande_area", "area_tematica"],
      "properties": {
        "acao_id": {"type": "string", "minLength": 1},
        "processo": {"type": "string", "minLength": 1},
        "hash_conteudo": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
        "grande_area": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/campo"}]},
        "area_tematica": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/campo"}]}
      }
    },
    "campo": {
      "type": "object",
      "additionalProperties": false,
      "required": ["status", "categoria", "motivo", "origem", "modelo", "data", "confianca", "ref_commit"],
      "properties": {
        "status": {"enum": ["positivo", "negativo"]},
        "categoria": {"type": ["string", "null"]},
        "motivo": {"enum": ["indefinido", "confianca_baixa", null]},
        "origem": {"enum": ["histórica", "provedor-atual", "modelo-local", "ci-modelo-aberto"]},
        "modelo": {"type": ["string", "null"]},
        "data": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z$"},
        "confianca": {"type": ["number", "null"], "minimum": 0, "maximum": 1},
        "ref_commit": {"type": ["string", "null"], "pattern": "^[0-9a-f]{7,40}$"}
      }
    }
  }
}
```

As regras condicionais (positivo/negativo, histórica/não-histórica, "ao menos um campo não nulo") são
validadas pelos `model_validator` pydantic (ver `data-model.md`). O JSON Schema acima cobre a forma.

Neste exemplo, a área temática foi inferida no CI em 2026-12-13, depois da grande área histórica. Por isso o
`hash_conteudo` do registro é o do texto da ação em 2026-12-13, e não mais o do commit `6240c302`.

## `hash_conteudo` (um por registro, FR-024)

- Valor: `"sha256:" + sha256(normaliza(título) + "\n" + normaliza(resumo))`, com `normaliza` = NFC + colapso de
  espaços + strip.
- **Gravado ou atualizado**: na criação do registro (seed ou primeira inferência) e sempre que qualquer campo
  recebe resultado novo (positivo ou negativo) por inferência ou reinferência forçada. Passa a valer o texto
  atual da ação.
- **Histórico**: calculado no seed com o título e o resumo do commit de maior precedência que cria o registro
  (nunca `null`).
- **Inalterado** em `reaplicar`/`relatorio`/`validar`/`candidatas` e em reinferência que termina em erro.
- **Datas diferentes por campo**: o hash reflete o texto da última inferência do registro. Uma mudança de texto
  anterior a essa inferência deixa de ser detectável para o campo mais antigo. Na execução que substitui o hash,
  essa divergência é relatada (`hash_divergente`) e registrada em log antes da gravação.
- **Sinalização**: se o hash do registro ≠ o hash do texto atual da ação (com processo conferido), o `acao_id`
  entra em `hash_divergente`. A categoria continua aplicada e não há reinferência automática.

## Garantias de serialização

1. `registros` ordenados por chave natural de `acao_id` (numérica se só dígitos), sem duplicatas.
2. Ordem das chaves fixa (a do exemplo: `acao_id`, `processo`, `hash_conteudo`, `grande_area`, `area_tematica`); indentação de 2 espaços; `ensure_ascii=False`; `\n` final; UTF-8 sem BOM.
3. Sem carimbo global: reexecução sem mudança semântica gera **bytes idênticos** (FR-021).
4. Gravação atômica (`tempfile` no mesmo diretório + `os.replace`).

## Garantias de privacidade (FR-006, SC-007)

- Só as chaves do schema (`additionalProperties: false` / `extra="forbid"`).
- Nenhum título, resumo, nome, CPF, e-mail ou credencial. Título e resumo só entram como `hash_conteudo`.
- `src-etl-categorias validar` também roda `export_json.auditar_pii` sobre o texto do arquivo.
- **Exceção estreita para o hash**: sequências de 11 dígitos dentro de `sha256:<64 hex>` disparavam o falso
  positivo "possível CPF" de `auditar_pii`. O `validar` exige o formato estrito `^sha256:[0-9a-f]{64}$` (schema
  pydantic, rejeita qualquer outro valor) e **só então** substitui esse valor por um marcador antes da varredura.
  Todo o resto do texto (inclusive `ref_commit`, `modelo`, `processo`) continua sob `auditar_pii`, sem
  enfraquecê-la. `export_json.auditar_pii` em si não foi alterada.

## Leitura (FR-017)

| Situação | Resultado |
|---|---|
| arquivo ausente, 0 bytes ou só espaços | aviso; conjunto vazio; segue |
| JSON inválido, schema inválido, `versao_schema ≠ 1`, `acao_id` duplicado | `ArquivoCategoriasInvalido`, código 3, sem sobrescrever |
| `categoria` positiva fora das opções vigentes | carrega; campo marcado como inválido; não aplicado; relatado |
