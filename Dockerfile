# syntax=docker/dockerfile:1

# ---------- build: resolve dependências com uv a partir do uv.lock
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Camada de dependências (só muda quando o lock muda).
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-install-project

# Camada do projeto.
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-default-groups --no-editable

# ---------- runtime: só o venv, usuário não root
FROM python:3.12-slim AS runtime

RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
# Prompts versionados (lidos de ./prompts relativo ao WORKDIR).
COPY --chown=app:app prompts /app/prompts
# Harness de evals (#16): roda dentro da api para alcançar o /v1/chat e o Postgres internos
# (railway ssh ... sh -c "cd /app && python -m evals.run --alvo http --url http://127.0.0.1:$PORT").
COPY --chown=app:app evals /app/evals

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000

WORKDIR /app
USER app
EXPOSE 8000

# O Railway injeta PORT. Log de acesso fica a cargo do nosso middleware. --no-proxy-headers:
# o uvicorn nunca troca o peer por um X-Forwarded-For (nem vindo de loopback); com
# --forwarded-allow-ips='*' ele tomaria o 1º valor, que o cliente escreve. O IP do cliente
# vem do X-Real-IP, lido no limite de login (#95).
CMD ["sh", "-c", "exec uvicorn irpf_ai.api.app:create_app --factory --host 0.0.0.0 --port \"${PORT}\" --no-proxy-headers --no-access-log"]
