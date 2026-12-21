## O quê

<!-- O que muda, em poucas linhas. -->

## Por quê

<!-- Motivo / issue / decisão. -->

## Como testar

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

<!-- Passos específicos desta mudança (endpoints, comandos, dados sintéticos usados). -->

## Riscos

<!-- O que pode quebrar, migrações, mudanças em arquivos compartilhados, dependências novas. -->

- [ ] Sem segredo, `.env`, PDF/planilha do escritório ou dado real de cliente no diff.
- [ ] Sem CPF em claro em código, testes, fixtures ou logs.

Closes #
