# Infraestrutura no Railway

Projeto **IRPF-AI** no workspace **VitalicIA**. Segredos vivem só nas variáveis do
Railway: este documento lista **nomes**, nunca valores.

## Ambientes e branches

| Ambiente      | Branch da `api` | Neo4j                         | Deploy                    |
|---------------|-----------------|-------------------------------|---------------------------|
| `development` | `dev`           | serviço `neo4j` (container)   | automático no push em `dev` |
| `staging`     | `staging`       | serviço `neo4j` (container)   | automático no push em `staging` |
| `production`  | `main`          | Neo4j Aura (fora do Railway)  | automático no push em `main` |

`staging` e `main` só recebem código pelas promoções do Farol (`dev → staging → main`,
merge commit). Enquanto essas branches não tiverem o código, o build disparado nelas
falha e a `api` segue servindo o último deploy bom.

## Serviços por ambiente

| Serviço    | Origem                                          | Volume                      | Ambientes |
|------------|-------------------------------------------------|-----------------------------|-----------|
| `api`      | repo `CesarA22/IRPF-AI` (Dockerfile da raiz)    | não                         | os 3 |
| `Postgres` | template do Railway (`postgres-ssl:18`)         | `/var/lib/postgresql/data`  | os 3 |
| `Redis`    | template do Railway (`redis:8.2`)               | `/data`                     | os 3 |
| `neo4j`    | imagem `neo4j:5` (community)                    | `/data`                     | development e staging |

- `api`: healthcheck em `/health` (timeout 60 s), domínio público `*.up.railway.app`
  gerado em cada ambiente (veja com `railway status` no ambiente ligado ou no painel).
- `Postgres`, `Redis` e `neo4j` não têm domínio público nem proxy TCP: só a rede
  privada (`*.railway.internal`) chega neles.

## Variáveis da `api` (só nomes)

| Variável                      | De onde vem                                                         |
|-------------------------------|---------------------------------------------------------------------|
| `APP_ENV`                     | literal: `development`, `staging` ou `production`                   |
| `DATABASE_URL`                | referência `${{Postgres.DATABASE_URL}}` (rede privada)              |
| `REDIS_URL`                   | referência `${{Redis.REDIS_URL}}` (rede privada)                    |
| `NEO4J_URI`                   | dev/staging: `bolt://${{neo4j.RAILWAY_PRIVATE_DOMAIN}}:7687`; production: Aura (`neo4j+s://`) |
| `NEO4J_USERNAME`              | dev/staging: literal `neo4j`; production: Aura                      |
| `NEO4J_PASSWORD`              | dev/staging: referência `${{neo4j.DB_PASSWORD}}`; production: Aura  |
| `NEO4J_DATABASE`              | dev/staging: literal `neo4j`; production: Aura                      |
| `OPENAI_API_KEY`              | referência `${{shared.OPENAI_API_KEY}}` (variável compartilhada do ambiente) |
| `OPENAI_EMBEDDING_MODEL`      | literal                                                             |
| `OPENAI_EMBEDDING_DIMENSIONS` | literal                                                             |
| `PSEUDONIMO_KEY`              | literal, **diferente em cada ambiente** (64 hex)                    |

Opcionais lidas pela `Settings` (`src/irpf_ai/core/config.py`) quando o código que as
usa entrar: `OPENAI_MODEL_FAST`, `OPENAI_MODEL_STRONG`, `OPENAI_MODEL_VISION`,
`LOG_LEVEL`, `LOG_JSON`, `PLAYGROUND_USER`, `PLAYGROUND_PASSWORD`.

Quem coloca o quê:

- `OPENAI_API_KEY` (compartilhada, nos 3 ambientes): o Cesar.
- `NEO4J_*` de production (Aura): o Maestro.
- O resto: o dono da plataforma (Forja).

### Variáveis do `neo4j`

`DB_PASSWORD` (senha gerada), `NEO4J_AUTH = neo4j/${{DB_PASSWORD}}`,
`NEO4J_server_default__listen__address`, `NEO4J_server_memory_heap_initial__size`,
`NEO4J_server_memory_heap_max__size`, `NEO4J_server_memory_pagecache_size`.
O `NEO4J_AUTH` só vale na primeira subida com o volume vazio; trocar a senha depois
exige `ALTER USER` no próprio Neo4j.

### `PSEUDONIMO_KEY`

É a chave do HMAC que pseudonimiza CPF. O espaço de CPFs é pequeno: quem tem a chave
reverte um pseudônimo por força bruta. Por isso cada ambiente tem a sua, ela nunca é
copiada entre ambientes e nunca sai do Railway. Para gerar uma nova sem que o valor
apareça no terminal:

```bash
python -c "import secrets;print(secrets.token_hex(32),end='')" \
  | railway variable set PSEUDONIMO_KEY --stdin --skip-deploys -s api -e <ambiente>
```

Trocar a chave de um ambiente que já tem dados muda todos os pseudônimos dali em diante.

## Rodando comandos com segredos

O worktree precisa estar ligado ao projeto (uma vez):

```bash
railway link --project IRPF-AI --environment development
```

- **Só precisa de segredo, não de banco** (ex.: chamar a OpenAI, um eval): rode local
  com as variáveis da `api` injetadas.

  ```bash
  railway run -e development -s api -- uv run pytest evals/...
  ```

- **Precisa de Postgres, Redis ou Neo4j**: os hosts `*.railway.internal` não resolvem
  fora do Railway, então rode dentro do container da `api`, que já tem o pacote
  instalado:

  ```bash
  railway ssh -e development -s api -- python -m <modulo>
  ```

Nunca grave a saída de `railway variable list --json`/`--kv` em arquivo nem cole em
issue, PR ou mensagem: ela traz os valores.

## Recriar staging ou production

Os ambientes são cópias de `development`. Para recriar um:

1. Apague: `railway environment delete <nome> --yes`.
2. Duplique: `railway environment new <nome> --duplicate development`
   (o Railway aceita no máximo 1 ambiente novo a cada 30 s).
3. Ajuste a branch da `api` (`staging` ou `main`).
4. Ajuste `APP_ENV` e gere uma `PSEUDONIMO_KEY` nova (receita acima).
5. Em production: remova o serviço `neo4j` e o volume dele só nesse ambiente, e peça
   ao Maestro as credenciais do Aura (`NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`,
   `NEO4J_DATABASE`).
6. Confira que a `OPENAI_API_KEY` compartilhada veio na cópia.
7. Redeploy da `api` e `curl https://<domínio>/health`.

A duplicação copia os valores literais, inclusive as senhas de Postgres, Redis e Neo4j:
hoje staging e production usam as mesmas senhas de development. Os bancos só são
alcançáveis pela rede privada de cada ambiente, o que limita o risco.
