# IRPF-AI

PoC DIRPF (Choaib & Paiva / K&F): agentes de IA sobre grafo de conhecimento que leem a
documentação do contribuinte, classificam nas 14 seções da declaração e apontam o que falta
(completude) e o que não confere (consistência).

> Repositório **público**. Só dados sintéticos ou pseudonimizados. Nunca commite `.env`,
> credenciais, PDFs/planilhas do escritório, dumps ou dados reais de cliente.

## Stack

Python 3.12 · uv · FastAPI · Pydantic v2 · Neo4j 5 · Redis 7 · Postgres 16 (SQLAlchemy async +
Alembic) · OpenAI · structlog · pytest + testcontainers · ruff · mypy.

```
src/irpf_ai/
  core/        configuração (Settings), logging, segurança
  api/         app FastAPI, middleware, erros, routers (/health, /v1/...)
  graph/       driver Neo4j, migrações, consultas
  db/          Postgres (auditoria, chat, evals)
  cache/       Redis
  llm/         gateway OpenAI
  agents/      agentes
  checks/      verificações determinísticas
  pipelines/   carga de conhecimento
  playground/  Gradio
tests/unit  tests/integration  evals/  data/seed/  docs/adr/
```

## Rodar local

```bash
uv sync                          # cria .venv com deps de runtime e dev
cp .env.example .env             # só valores fictícios/locais, nunca segredos reais
uv run pre-commit install        # ruff + gitleaks em cada commit
uv run uvicorn irpf_ai.api.app:create_app --factory --reload
curl localhost:8000/health       # docs em http://localhost:8000/docs
```

Docker: `docker build -t irpf-ai . && docker run --env-file .env -p 8000:8000 irpf-ai`.

Para rodar com os segredos reais de development, sem gravá-los em arquivo:
`railway run -e development -- <comando>`.

## Testar

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                    # unitários (rápidos, sem rede, sem OpenAI)
uv run pytest -m integration     # integração com Neo4j/Redis/Postgres reais (Docker)
```

## Fluxo de branches

- Branches longas: `dev` (padrão) → `staging` → `main`. Ninguém faz push direto: tudo por PR.
- Trabalho em `<tipo>/<n-issue>-<slug>` (`feat/`, `fix/`, `chore/`, `data/`, `docs/`) a partir
  de `origin/dev`; PR para `dev` com `Closes #<n>`. Merge em `dev` é squash.
- Deploy no Railway: `dev` → development, `staging` → staging, `main` → production.
- Commits em português, no imperativo, com prefixo convencional (`feat:`, `fix:`, `chore:`...).

## Regras de produto

1. O LLM extrai, classifica e explica; comparações de valores, datas, CPF, CNPJ e códigos são
   código determinístico (`checks/`).
2. Toda resposta cita os nós/documentos de origem.
3. CPF só sai da camada de pseudonimização como HMAC; logs não carregam PII.
4. Na dúvida, o sistema se abstém.
