# evals

Harness de avaliação do chatbot (issue #16): perguntas-ouro, acerto, citação, abstenção,
latência e custo.

- `golden/*.yaml`: perguntas-ouro (com o Garimpo) sobre os dossiês sintéticos (#11) e o seed
  do Grafo 1 (#9). Cada caso diz se a resposta deve se abster (e por quê), a ferramenta
  esperada, trechos que precisam aparecer e refs que precisam ser citadas. Nos casos da rota
  vetorial (`busca_vetorial`, #200), a verdade é o texto que a Receita publicou.
- `run.py`: roda os casos contra um alvo e imprime o resumo em markdown; os resultados por caso
  vão em JSON para `evals/resultados/` (fora do git).

## Rodar

```bash
# development: ponta a ponta no /v1/chat do deploy (a URL vem do Railway)
railway run -e development -s api -- uv run python -m evals.run --alvo http

# offline (CI): app em processo com agente roteirizado; exercita SSE, contrato e pontuação
uv run python -m evals.run --alvo offline
```

O alvo `http` manda o `EVALS_TOKEN` da api (variável do Railway, só em memória) no header
`X-Evals-Token`: sem ele, o `done` sai no perfil público (#137), sem consultas, custo nem
versões, e cada caso vira erro do alvo. O offline gera um token só para a app em processo.
Rodada com erro do alvo não regrava `--gravar-respostas`: o arquivo anterior fica, e o aviso
sai no stderr.

O modo offline também roda nos testes unitários (`tests/unit/evals`), como regressão do
pipeline. Nada aqui chama a OpenAI de verdade sem crédito e sem o alvo `http`.

## Métricas e metas

| Métrica | Meta |
|---|---|
| Acerto (ferramenta, trechos e citações esperadas) | — |
| Abstenção correta / indevida / faltando | todas corretas, 0 indevida |
| Afirmações com citação válida | 100% |
| Números divergentes (camada 1) | 0 |
| Item proposto sem a marca, em qualquer resposta ou abstenção | 0 (conta como resposta errada) |
| Latência p50 / p95 (cliente, ponta a ponta) | ≤ 3 s / ≤ 8 s |
| Custo da rodada | registrado (None se algum modelo não tem preço) |

**A latência depende do cache.** Da segunda rodada em diante, a pergunta da rota vetorial reaproveita as
leituras do modelo (ADR 0002, seção 5a, item 10): cai de cerca de 2 s para 0,3 s, com custo zero. Para medir a
pergunta feita pela primeira vez, rode contra uma instância com `LLM_CACHE_ENABLED=false`.

A gravação no Postgres entra com a migração da auditoria (#6, parte 4).
