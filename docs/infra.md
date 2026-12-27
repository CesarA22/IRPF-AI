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
  `/ready` checa Neo4j, Redis e Postgres, mas não é o healthcheck: um banco lento não pode
  derrubar a api.
- `Postgres`, `Redis` e `neo4j` não têm domínio público nem proxy TCP: só a rede
  privada (`*.railway.internal`) chega neles.

### Pre-deploy: migrações do Neo4j e do Postgres

A `api` roda `python -m irpf_ai.migrate` (timeout 600 s) como **pre-deploy** nos três
ambientes, antes de cada deploy. Ele roda, nesta ordem e parando na primeira falha:

1. `python -m irpf_ai.graph.migrate`: schema do Neo4j do ambiente (em production, o Aura). Só
   registra a versão depois de os índices ficarem prontos e o schema ser conferido (ADR 0001,
   seção 6);
2. `python -m irpf_ai.db.migrate`: revisões do Alembic no Postgres do ambiente (tabela
   `chat_audit` e as próximas). As revisões moram no pacote (`irpf_ai/db/migrations`).

As migrações são idempotentes: sem pendências, não fazem nada. Se uma falhar, o deploy falha
e a versão anterior segue no ar. Até a parte 4 do #6, o pre-deploy era só o passo 1; a troca
do comando no Railway acompanha o merge dela (em production, com OK do Maestro).

| Ambiente      | Desde      | Observação |
|---------------|------------|------------|
| `development` | 21/12/2026 | rodou no redeploy: `schema_inicial` aplicada, índices vetoriais conferidos |
| `staging`     | 21/12/2026 | rodou na promoção #42: `schema_inicial` aplicada; `/health` e `/ready` 200 |
| `production`  | 21/12/2026 | só configuração, sem deploy, com OK do Maestro; roda na primeira promoção para `main` |

Para ver o estado sem alterar nada: `railway ssh -e <ambiente> -s api -- python -m
irpf_ai.migrate --status` (só leitura, nos dois bancos).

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
| `PSEUDONIMO_KEY`              | literal, **diferente em cada ambiente** (ver abaixo)                |
| `APP_USER`, `APP_PASSWORD`    | literal: a semente do primeiro admin (#201). Usadas na subida só quando não há admin ativo; trocar a senha na variável depois não muda a gravada. `APP_USER` fora do formato (3 a 64 de `a-z`, `0-9`, `.`, `_`, `-`) derruba o deploy |
| `ANO_CALENDARIO_PADRAO`       | literal, **igual nos três ambientes**: o ano-calendário da temporada, um antes do exercício (`2025` na DIRPF 2026). Vale para quem não diz o ano nem está falando de um dossiê. Muda uma vez por ano, no começo da temporada. Vazia, a app sobe, e o agente pede o ano na pergunta |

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
reverte um pseudônimo por força bruta. Por isso cada ambiente tem a sua.

Nada no Railway impede a chave de vazar ou de ser copiada. Os cuidados ficam com a gente:

- **Duplicar um ambiente copia a chave da origem.** Troque a chave herdada antes de o
  ambiente novo processar qualquer dado.
- **`railway run` entrega ao processo local todas as variáveis não seladas da `api`**,
  inclusive esta, mesmo que o comando só precise de outra. Só rode código confiável e
  não persista nem exiba variáveis (nada de `env`, `print` ou arquivo `.env` gerado a
  partir delas).
- A `Settings` exige pelo menos 32 caracteres e não exige hexadecimal. A receita abaixo
  gera 64 caracteres hexadecimais (32 bytes aleatórios) sem que o valor apareça no
  terminal:

```bash
python -c "import secrets;print(secrets.token_hex(32),end='')" \
  | railway variable set PSEUDONIMO_KEY --stdin --skip-deploys -s api -e <ambiente>
```

Com `--skip-deploys`, o processo no ar continua com a chave antiga. Faça o redeploy da
`api`, confirme que o deploy terminou com sucesso e que `/health` responde com o `env`
certo. Só então libere o ambiente para receber dados.

Trocar a chave de um ambiente que já tem dados muda todos os pseudônimos dali em diante.

## Rodando comandos com segredos

O worktree precisa estar ligado ao projeto (uma vez):

```bash
railway link --project IRPF-AI --environment development
```

- **Só precisa de segredo, não de banco** (ex.: chamar a OpenAI, um eval): rode local
  com as variáveis da `api` injetadas. O processo recebe todas as variáveis não seladas
  da `api`, não só a que ele usa: veja os cuidados em `PSEUDONIMO_KEY`.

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

## Carga em production (Aura)

As etapas da pipeline e o executor remoto recusam production. A única entrada é
`irpf_ai.pipelines.carga_production` (#301), usada só pelo Farol, com o OK do Cesar repassado pelo
Maestro. Ela aplica um plano já gerado, conferido pelo SHA-256.

1. **Gerar.** Rode a etapa em simulação, com `--env production`, no commit que o roteiro da entrega
   indica. O plano nunca vai para o repositório: o do manual interno traz o texto do manual.
2. **Conferir.** O Garimpo confere o plano e escreve no roteiro, na issue da entrega, o SHA-256, a
   `versao_carga` e as contagens esperadas. O plano dos sintéticos depende da `PSEUDONIMO_KEY` de
   production: o Farol o gera, e o Garimpo confere o arquivo antes da carga.
3. **Carregar**, na ordem do roteiro. Sem `--carregar`, o comando só confere o arquivo e não
   conecta a nada.

   ```bash
   railway run -e production -s api -- uv run python -m irpf_ai.pipelines.carga_production \
     --plano <arquivo> --sha256 <o do roteiro> --carregar
   ```

- O comando roda na máquina de quem carrega, porque o Aura é alcançável de fora. Os valores das
  variáveis não aparecem na saída, nem em erro.
- Cada plano é uma transação. Depois de cada comando, a entrada lê os contadores do próprio Neo4j:
  se saiu um nó, uma relação, um rótulo, um índice ou uma restrição, ou se algo que já existia
  perdeu uma propriedade, a transação é desfeita inteira. Uma versão nova que precise retirar algo
  da anterior é recusada: a decisão volta para o Maestro e o Cesar.
- Trocar um valor não conta como apagar. Repetir o plano logo depois não muda nada, mas não o repita
  depois que alguém decidir algo no sistema: o valor decidido voltaria ao do plano.

## Limpar as escolhas da rota vetorial

O agente guarda por 7 dias (`ROTA_VETORIAL_CACHE_TTL_S`) o texto que o modelo escolheu para
cada pergunta aberta (ADR 0002, seção 5a, item 10). Se uma escolha estiver errada, apague-a
antes disso. A pergunta seguinte já é lida de novo, sem reiniciar nada.

```bash
# as leituras de uma pergunta, escrita como na conversa, com a mesma pontuação
railway ssh -e development -s api -- python -m irpf_ai.agents.answer.limpar_escolhas --pergunta "Onde vejo os DARFs que já paguei?"

# as leituras em que o modelo leu um texto (o id que aparece na citação)
railway ssh -e development -s api -- python -m irpf_ai.agents.answer.limpar_escolhas --trecho Dispositivo:rfb:perguntao-2026:q067

# todas
railway ssh -e development -s api -- python -m irpf_ai.agents.answer.limpar_escolhas --todas
```

- `--pergunta` e `--trecho` juntos apagam só as leituras dessa pergunta que leram esse texto.
- O comando diz quantas leituras apagou. Uma pergunta costuma ter de duas a quatro: a seleção
  e a conferência, nos textos aprovados e nos propostos.
- O resto do Redis não muda: explicações guardadas, memória das conversas, vetores e as outras
  chamadas ao modelo.
- Apagar não garante outra escolha: o modelo lê de novo e costuma escolher igual. Se a errada
  voltar, corrija o status do texto no grafo ou o prompt.

## Testes só contra recursos isolados (#289)

Regra: um teste nunca apaga nada além do que ele mesmo criou, e não roda fora de um ambiente
isolado.

- `TEST_NEO4J_URI`, `TEST_POSTGRES_URL` e `TEST_REDIS_URL` só podem apontar para esta máquina
  (`localhost`, `127.0.0.1` ou `::1`), como no CI. Se uma delas aponta para outro host, para um
  domínio do Railway ou do Aura, ou usa TLS (`neo4j+s://`, `bolt+s://`, `rediss://`), a sessão
  do pytest para antes de coletar qualquer teste. A regra fica em `tests/servicos_de_teste.py`,
  e o hook em `tests/conftest.py`. Sem essas variáveis, os testes sobem contêineres próprios
  (testcontainers).
- Nenhum serviço do Railway, nos três ambientes, define `TEST_*` (conferido em 26/12/2026, só
  pelos nomes). Não crie: com `railway run`, elas chegariam aos testes.
- O que apaga por padrão (o grafo inteiro, os índices e constraints, uma carga que limpa o
  escopo dela) roda no Neo4j exclusivo do módulo (`neo4j_exclusivo`). Uma sentinela no banco
  compartilhado precisa sobreviver ao módulo inteiro. No banco compartilhado, o teste apaga só
  pelo id ou pelo rótulo do que ele mesmo criou (`TesteFerramentas`, ids com uuid).
- No Postgres, o teste que grava usa um schema próprio (`postgres_isolado`), apagado no fim, e
  uma sentinela em `public` precisa sobreviver. No Redis, o teste apaga só as chaves que criou,
  e o que varre ou apaga por padrão (a limpeza das escolhas, #284) usa o Redis exclusivo do
  módulo (`redis_exclusivo`); nos dois casos, uma sentinela alheia precisa sobreviver.

## Como staging e production foram criados (histórico)

Em 21/12/2026, no provisionamento inicial e com autorização explícita do Cesar,
staging e production foram apagados e recriados como cópias de `development`.
Antes de apagar, conferimos o projeto e o ambiente (`railway status`) e que os dois
estavam vazios: staging tinha só um Postgres sem nenhuma tabela, production nenhum
serviço, e ambos apenas a `OPENAI_API_KEY` compartilhada.

Depois da cópia (`railway environment new <nome> --duplicate development`):

1. A branch da `api` passou a ser `staging` ou `main`.
2. `APP_ENV` foi ajustado e cada ambiente ganhou uma `PSEUDONIMO_KEY` própria no lugar
   da herdada de development.
3. Em production, o serviço `neo4j` e o volume dele foram removidos só nesse ambiente,
   e o Maestro colocou as credenciais do Aura (`NEO4J_URI`, `NEO4J_USERNAME`,
   `NEO4J_PASSWORD`, `NEO4J_DATABASE`).
4. Conferimos que a `OPENAI_API_KEY` compartilhada veio na cópia.
5. Redeploy da `api` e `/health` 200 com o `env` certo nos três ambientes.

**Apagar um ambiente não é procedimento de rotina.** A cópia de development não
restaura os dados do ambiente apagado. Só repita isso em um ambiente comprovadamente
vazio, com autorização explícita do Cesar (via Maestro), depois de conferir projeto e
ambiente com `railway status`. Se houver qualquer dado ou serviço inesperado, pare e
avise o Maestro.

A duplicação copiou os valores literais, inclusive as senhas de Postgres, Redis e
Neo4j: hoje staging e production usam as mesmas senhas de development. Os bancos só
são alcançáveis pela rede privada de cada ambiente, o que limita o risco.
