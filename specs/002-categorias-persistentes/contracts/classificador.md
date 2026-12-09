# Contract: classificadores (provedor atual, modelo local, modelo aberto no CI)

Interface interna entre a cadeia de inferência e cada provedor. Deriva de FR-009–FR-015 e de `research.md`
R1, R2 e R7.

## Interface Python (`src_etl/categorias/inferencia/base.py`)

```python
class Classificador(Protocol):
    nome: str                     # "mistral" | "llamacpp"
    origem: Origem                # "provedor-atual" | "modelo-local" | "ci-modelo-aberto"
    def iniciar(self) -> None: ...                      # pode levantar ErroIndisponivel
    def classificar(self, titulo: str, resumo: str,
                    campos: frozenset[Campo]) -> tuple[RespostaModelo, str]: ...
        # devolve (resposta validada, identificador exato do modelo)
    def encerrar(self) -> None: ...
```

## Erros

| Exceção | Gatilho | Efeito na cadeia |
|---|---|---|
| `ErroAcesso` | sem chave; HTTP 401, 402, 403 | **disjuntor abre já**; a mesma ação vai ao próximo da cadeia; o provedor não volta mais na execução |
| `ErroTransitorio` | HTTP 429, 5xx; `httpx.TimeoutException`; `httpx.TransportError` | repetido com `tenacity` (`stop_after_attempt(4)`, `wait_exponential(multiplier=1, max=30)`, respeita `Retry-After`); esgotado, **disjuntor abre** e a ação vai ao próximo |
| `ErroResposta` | outros 4xx; JSON inválido; falha na validação de `RespostaModelo` | erro **da ação** (conta no `--limite` e em `erros`); sem fallback; disjuntor fechado |
| `ErroIndisponivel` | modelo local sem binário ou pesos e download proibido ou falho; `/health` não fica 200 em `timeout_carga_s`; processo morre | provedor removido da cadeia; se a cadeia esvaziar, as candidatas restantes ficam como "não tentadas (indisponível)" |

## Cadeias por modo

| Modo | Cadeia | Origem registrada |
|---|---|---|
| `local` | `[mistral, llamacpp]` | `provedor-atual` / `modelo-local` |
| `ci` | `[llamacpp]` | `ci-modelo-aberto` |

A chave da Mistral vem de `obter_chave_mistral()`, que não levanta exceção. Sem chave, a Mistral entra já com o
disjuntor aberto (`ErroAcesso("sem chave")`), sem requisição. O `llamacpp.iniciar()` é **preguiçoso**: só roda
quando a cadeia chega a ele, de modo que, sem fallback, nada é baixado nem iniciado.

## Prompt (igual para todos os provedores)

- Sistema: o texto atual de `enriquecer._classificar` ("Você classifica ações acadêmicas … Escolha SEMPRE
  dentro das listas fechadas … use \"INDEFINIDO\" … Responda APENAS um objeto JSON.").
- Usuário: `Título: …\n\nResumo: <resumo truncado em max_chars_resumo>\n\n` + lista dos campos pedidos com as
  opções + formato.

## JSON Schema da resposta (montado por requisição, só com os campos pedidos)

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["grande_area", "confianca_grande_area", "area_tematica", "confianca_area_tematica"],
  "properties": {
    "grande_area": {"enum": ["Ciências Exatas e da Terra", "Ciências Biológicas", "Engenharias", "Ciências da Saúde", "Ciências Agrárias", "Ciências Sociais Aplicadas", "Ciências Humanas", "Linguística, Letras e Artes", "Outros", "INDEFINIDO"]},
    "confianca_grande_area": {"type": "number", "minimum": 0, "maximum": 1},
    "area_tematica": {"enum": ["Comunicação", "Cultura", "Direitos Humanos e Justiça", "Educação", "Meio Ambiente", "Saúde", "Tecnologia e Produção", "Trabalho", "INDEFINIDO"]},
    "confianca_area_tematica": {"type": "number", "minimum": 0, "maximum": 1}
  }
}
```

## Provedor atual (Mistral)

`POST https://api.mistral.ai/v1/chat/completions`, `Authorization: Bearer <chave>`, `temperature: 0`,
`response_format: {"type": "json_object"}`, timeout de 60 s. O identificador gravado é o `model` da resposta,
ou o modelo pedido se não vier. A resposta é validada por `RespostaModelo`, então categoria fora da lista
gera `ErroResposta`.

## Modelo local / CI (llama.cpp `llama-server`)

Ciclo de vida (`inferencia/llamacpp.py`):
1. `modelo.garantir(manifesto, baixar=…)`: runtime e GGUF no cache com SHA-256 conferido (ou `ErroIndisponivel`).
2. Subprocesso: `llama-server -m <gguf> --host 127.0.0.1 --port <livre> -c <ctx> -t <threads|os.cpu_count()> -np 1 --jinja --reasoning-budget 0 --no-webui`,
   com `LD_LIBRARY_PATH=<dir do binário>`, stdout/stderr para o log em nível DEBUG.
3. Espera `GET /health` = 200 por até `timeout_carga_s` (120 s).
4. Requisição:
   ```json
   POST /v1/chat/completions
   {
     "messages": [{"role": "system", "content": "…"}, {"role": "user", "content": "…"}],
     "temperature": 0, "seed": 42, "max_tokens": 128,
     "response_format": {"type": "json_schema", "json_schema": {"name": "categorias", "schema": {…acima…}}},
     "chat_template_kwargs": {"enable_thinking": false}
   }
   ```
   timeout `timeout_requisicao_s` (180 s). Timeout ou conexão recusada após o servidor estar pronto: `ErroTransitorio`
   (2 tentativas); persistindo, `ErroIndisponivel`.
5. `encerrar()`: `terminate()`, espera 10 s, `kill()`. Também roda no `finally` e no orçamento esgotado.

O identificador gravado é `manifesto.modelo.id_registro`.

## Testes de contrato (sem rede, sem modelo)

- `httpx.MockTransport` simulando a Mistral: 200 válido, 401, 402 (corpo `billing_no_api_budget_configured`), 403,
  429 seguido de 200, 5xx persistente, timeout, 400, JSON fora do schema.
- `httpx.MockTransport` simulando o `llama-server`: `/health` 503→200, resposta válida, resposta inválida.
- Cadeia com classificadores falsos: fallback imediato, fallback após tentativas, disjuntor (o provedor não é
  chamado de novo), `--limite`, cadeia vazia → código 4, 0 candidatas → nenhum `iniciar()`.
- Teste opcional `@pytest.mark.modelo_real`, **pulado por padrão**: sobe o modelo real se o cache existir.
