# Gateway LLM (`irpf_ai.llm`)

O único ponto do código que fala com a OpenAI. Agentes (#13) e pipelines (#8, #9, #10) usam só esta interface; testes usam o `FakeLLMGateway`.

## Uso

```python
from irpf_ai.core.config import get_settings
from irpf_ai.llm import get_gateway, load_prompt, track_usage

gateway = get_gateway(get_settings())  # abre um cliente Redis próprio para o cache
prompt = load_prompt("estruturacao.extrair_entidades", "v1")

with track_usage() as uso:
    result = await gateway.generate_structured(
        prompt=prompt,
        variables={"texto": trecho, "ontologia": ontologia},
        schema=Entidades,  # modelo Pydantic da saída
        tier="strong",  # "fast" = OPENAI_MODEL_FAST, "strong" = OPENAI_MODEL_STRONG
    )
    vetores = await gateway.embed(textos)  # lote interno, ordem preservada
    leitura = await gateway.vision(
        prompt=load_prompt("extracao.ler_pagina", "v1"),
        variables={"tipo": "informe"},
        images=[ImageInput(data=png, mime="image/png", detail="high")],
        schema=Pagina,
    )

log.info(
    "pipeline_custo", usd=uso.total_cost_usd, chamadas=len(uso.calls), sem_preco=uso.unpriced_calls
)
await gateway.aclose()
```

Na API, passe o pool Redis compartilhado: `get_gateway(settings, cache=RedisLLMCache(redis))`.

## Interface

| Método | Modelo | Devolve |
|---|---|---|
| `generate_structured(*, prompt, variables, schema, tier, cache=True, max_output_tokens=None, timeout_s=None, reasoning_effort=None, temperature=None)` | `OPENAI_MODEL_FAST` ou `OPENAI_MODEL_STRONG` | `StructuredResult[T]` (`value`, `usage`) |
| `vision(*, prompt, variables, images, schema, cache=True, max_output_tokens=None, timeout_s=None, reasoning_effort=None)` | `OPENAI_MODEL_VISION` | `StructuredResult[T]` |
| `embed(texts, *, cache=True, timeout_s=None)` | `OPENAI_EMBEDDING_MODEL`, `OPENAI_EMBEDDING_DIMENSIONS` | `EmbeddingResult` (`vectors`, `model`, `dimensions`, `usage`) |
| `aclose()` | | fecha cliente e cache próprios |

- **`Usage`** (uma por chamada, sem conteúdo): `kind`, `model`, `prompt_id`, `prompt_version`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `cost_usd` (None se o modelo não está em `LLM_PRICES`), `latency_ms`, `cached` (acerto do nosso cache: tokens e custo zero), `attempts` (requisições enviadas) e `error` (nome da classe do erro, ou `None`). Chamada que falha também gera um `Usage` e um evento `llm_call`, com o consumo já pago: recusa, resposta incompleta e saída fora do schema cobram tokens, e em `embed` entram os lotes concluídos antes da falha.
- **`track_usage()`** acumula o `Usage` de todas as chamadas do bloco, inclusive em tarefas criadas nele: `calls`, `total_cost_usd`, `unpriced_calls`, `input_tokens`, `output_tokens`, `cache_hits`.
- **`timeout_s`** é o prazo total da chamada: um instante absoluto fixado na entrada, que limita leitura do cache, espera na fila de concorrência, tentativas, esperas entre elas e lotes (o agente passa o tempo que resta do seu prazo). Nenhuma requisição sai depois dele; esgotado, a chamada levanta `LLMTimeoutError`. A gravação no cache depois do sucesso também respeita o prazo, mas, se não couber, vira só aviso. Sem `timeout_s`, vale só `LLM_TIMEOUT_S` por tentativa.
- **`reasoning_effort`** (`none` | `minimal` | `low` | `medium` | `high`, opcional): vai para a API como `reasoning.effort` e entra na chave de cache. Para roteador e juiz, use `none` ou `low` (latência); sem ele, vale o padrão do modelo.
- **`temperature`** (opcional, só em `generate_structured`): sem ela, vale o padrão da API. Com `0`, a saída varia menos, mas ainda varia (medido na #284): quem garante a mesma saída para a mesma entrada é o cache. Foi conferida com `reasoning_effort="none"`. Entra na chave de cache só quando é dada.
- **`cache`** (em `generate_structured`): `True`, `False` ou `CachePolicy(ttl_s, group, tags)`, que dá prazo próprio à chamada e deixa limpar as entradas dela com `RedisLLMCache.purge(group, tags)`. As `tags` dizem do que a entrada trata e vão só em hash, no nome da chave. O `group` vai em claro: use uma palavra fixa. Quem usa: a rota vetorial (`ROTA_VETORIAL_CACHE_TTL_S`; limpeza em `docs/infra.md`).
- **Campo que não pode ir para o cache:** o que se grava é `model_dump_json()` da saída. Um `field_serializer` no schema tira o texto sensível sem mudar o que o modelo recebe (exemplo: `Parecer`, na rota vetorial).
- **`embed`**: se um lote falha, os lotes em voo são cancelados e os da fila não saem; o erro tipado do lote que falhou é o que sobe.

## Erros

Todos herdam de `LLMError`. As mensagens nunca trazem conteúdo de prompt ou de resposta. Para mostrar ao usuário (SSE do `/v1/chat`, playground), use `exc.public_code` e `exc.user_message`, nunca `str(exc)`: `LLMQuotaError` vira `ia_indisponivel` ("O serviço de IA está indisponível no momento...") e os demais `ia_erro`.

| Erro | Quando | Retentado? |
|---|---|---|
| `LLMConfigError` | chave, modelo ou prompt ausente/inválido, variável faltando ou sobrando | não |
| `LLMTimeoutError` | timeout ou HTTP 408 | sim |
| `LLMRateLimitError` | HTTP 429 de limite de taxa | sim |
| `LLMQuotaError` | conta sem crédito: `code` ou `type` = `insufficient_quota` ou `credit_balance_exhausted` (qualquer status). Loga `conta OpenAI sem crédito` em ERROR no máximo uma vez a cada 5 min por gateway. **Pipelines em lote devem abortar** ao recebê-lo | não |
| `LLMUnavailableError` | HTTP 5xx, 409 ou falha de conexão | sim |
| `LLMRequestError` | outros 4xx | não |
| `LLMRefusalError` | recusa do modelo ou filtro de conteúdo | não |
| `LLMSchemaError` | resposta incompleta ou fora do schema; embeddings com dimensão errada | não |

Retry: até `LLM_MAX_RETRIES` vezes, com backoff exponencial (`LLM_RETRY_BASE_S`, dobrando até `LLM_RETRY_MAX_S`) e jitter, respeitando `Retry-After` do provedor. Um `Retry-After` acima de 30 s, ou que não caiba no prazo, encerra com o erro tipado, sem antecipar a tentativa. O retry interno do SDK fica desligado.

## Cache

Exato, em Redis, com TTL `LLM_CACHE_TTL_S`. A chave é o SHA-256 de: tipo de chamada, modelo, id, versão e hash do template do prompt, prompt renderizado, JSON schema da saída, `max_output_tokens`, `reasoning_effort`, `temperature` (se dada) e hash das imagens. Embeddings têm cache por texto (modelo + dimensão + texto), então reexecutar um pipeline só paga os textos novos. `cache=False` ignora o cache numa chamada; `LLM_CACHE_ENABLED=false` desliga tudo. Redis fora do ar vira aviso no log, e a chamada segue sem cache.

**A primeira saída gravada vale até vencer.** Duas chamadas iguais ao mesmo tempo acham o cache vazio, e as duas pagam. A que termina depois não troca a entrada: devolve a saída da outra, com o próprio `Usage`. A gravação usa `SET` com `NX` e `GET`, que exige Redis 7 ou mais novo.

## Prompts

Arquivos em `prompts/<dominio>/<nome>.v<N>.yaml` (formato em `prompts/README.md`). Placeholders são `{{nome}}`. Renderizar exige exatamente as variáveis do template. Em todo valor, sequências com cara de tag (`<algo`, `</algo`) viram `&lt;algo`, para que o texto de um documento não feche o delimitador do prompt. Fixe a versão no código: ela vai para o `Usage`, para a auditoria e para a chave de cache.

## Testes: `FakeLLMGateway`

```python
fake = FakeLLMGateway(
    {
        "estruturacao.extrair_entidades": Entidades(...),  # instância, dict ou callable(FakeCall)
        "agente.juiz": LLMTimeoutError("simulado"),  # exceção é levantada
    },
    embedding_dimensions=1536,
    vectors={"texto fixo": [...]},  # opcional: vetor fixo para um texto
)
```

- Responde pelo `prompt.id`; prompt sem resposta registrada levanta `LLMConfigError`.
- Renderiza o prompt de verdade: variável faltando ou sobrando quebra o teste.
- `embed` devolve vetor unitário determinístico pelo hash do texto, na dimensão pedida.
- `calls` / `calls_for(prompt_id)` guardam cada chamada (variáveis, prompt renderizado, schema, tier, imagens, textos) para asserções.

## Configuração

| Variável | Padrão | Uso |
|---|---|---|
| `OPENAI_API_KEY` | | obrigatória para o gateway real |
| `OPENAI_MODEL_FAST`, `OPENAI_MODEL_STRONG`, `OPENAI_MODEL_VISION`, `OPENAI_EMBEDDING_MODEL` | | nomes dos modelos; nunca no código |
| `OPENAI_EMBEDDING_DIMENSIONS` | 1536 | dimensão dos vetores (igual à do índice vetorial) |
| `LLM_TIMEOUT_S` | 60 | timeout por tentativa |
| `LLM_MAX_RETRIES` | 3 | retentativas em erro transitório |
| `LLM_RETRY_BASE_S`, `LLM_RETRY_MAX_S` | 0,5 / 8 | backoff |
| `LLM_MAX_CONCURRENCY` | 8 | chamadas simultâneas por gateway |
| `LLM_EMBEDDING_BATCH_SIZE` | 128 | textos por requisição de embedding |
| `LLM_CACHE_ENABLED`, `LLM_CACHE_TTL_S` | true / 30 dias | cache |
| `LLM_PRICES` | vazio | JSON com USD por 1 milhão de tokens: `{"<modelo>": {"input": ..., "cached_input": ..., "output": ...}}` |
