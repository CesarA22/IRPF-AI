# ADR 0000: stack e layout do repositório

- Status: aceito
- Data: 2026-12-21

## Contexto

PoC com marcos curtos (demo em 28/12/2026, Marco 1 em 10/01/2027) e vários agentes de código
trabalhando em paralelo. Precisamos de uma base única, tipada e fácil de testar.

## Decisão

- Python 3.12 com `uv` (lock commitado), pacote em `src/irpf_ai/` com build `uv_build`.
- FastAPI servido por `uvicorn --factory` (`irpf_ai.api.app:create_app`): a app só lê o
  ambiente ao ser criada, então testes injetam `Settings` sem variáveis globais.
- Configuração 12-factor em uma `Settings` (pydantic-settings) que falha no boot se faltar
  variável obrigatória; segredos como `SecretStr` e erros de validação sem ecoar valores.
- Nomes de modelos OpenAI sem default no código; a API sobe sem OpenAI (só quem usa valida).
- structlog para tudo (inclusive logs da stdlib), JSON fora de `local`, `request_id` em
  contextvars. Middleware ASGI puro (não `BaseHTTPMiddleware`) para não atrapalhar SSE.
- Erros da API num formato único `{"error": {code, message, request_id, details}}`, sem stack
  trace e sem ecoar o valor enviado (422 não devolve `input`, que pode ter CPF).
- ruff (lint + format), mypy `--strict` no pacote, pytest com `-m integration` separado.

## Consequências

- Rotas de negócio vão sob `/v1`; `/health` fica fora do versionamento (healthcheck).
- Pools de Neo4j/Redis/Postgres são abertos no `lifespan` (issues #4 e #6).
