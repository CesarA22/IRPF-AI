# ADR 0001: modelo do grafo (labels, chaves estáveis, índices e migrações)

- Status: aceito
- Data: 2026-12-21
- Participantes: Forja (infra do grafo), Garimpo (ontologia e carga), Sinapse (consultas e citações)
- Base: nota técnica "Grafos de conhecimento PoC IRPF" v5, seções 5, 6 e 7

## Contexto

Os dois grafos da nota técnica vivem **no mesmo banco** Neo4j: o Community só tem um banco
padrão, e o Aura não faz consulta entre bancos (nota 7.2). A consulta de completude da nota
(7.1) cruza os dois grafos por códigos estáveis (`tipo_codigo`, `verificacao_codigo`), não por
relações diretas. Os agentes citam nós por referência estável, porque o `elementId()` muda
entre recargas (ADR 0002).

## Decisão

### 1. Dois grafos lógicos, separados por rótulo

| Grafo | Rótulo extra em todo nó | Labels de domínio |
|---|---|---|
| Grafo 1: normativo e de referência | `:Normativo` | `SecaoDeclaracao`, `TipoDocumento`, `TipoItem`, `Verificacao`, `Fonte`, `Dispositivo`, `Interpretacao`, `Trecho` |
| Grafo 2: contribuinte | `:Contribuinte` | `Dossie`, `PessoaFisica`, `PessoaJuridica`, `Documento`, `ItemPatrimonial`, `Saldo`, `Movimento`, `FatoFiscal`, `Apontamento` |

`:SchemaMigration` é interno (controle de migrações). Fica fora dos dois grafos e da whitelist
de consultas dos agentes.

Todo nó e toda relação do Grafo 1 têm `origem` (`manual` | `llm` | `embedding` | `cypher`),
`status` (`proposto` | `aprovado` | `rejeitado`) e `versao_carga`. Só elementos `aprovado`
geram apontamentos. O que é `proposto` aparece sinalizado nas respostas.

### 2. Chave estável por label (formato das refs `Label:chave`)

Cada label tem **uma** propriedade-chave com constraint de unicidade. Ela é a usada no `MERGE`
das cargas e nas citações (`ref = "<Label>:<valor da chave>"`).

| Label | Chave (UNIQUE) | Formato / exemplo |
|---|---|---|
| `SecaoDeclaracao` | `numero` | inteiro 1..14 |
| `TipoDocumento` | `codigo` | `TD-INFORME-REND-PJ` |
| `TipoItem` | `codigo` | `TI-PARTICIPACAO-SOCIETARIA` |
| `Verificacao` | `codigo` | `V01`..`V15` |
| `Fonte` | `id` | URN LexML para norma; `rfb:manual-preenchimento`; `cp:treinamento-dirpf-2026` |
| `Dispositivo` | `id` | URN LexML com fragmento; `rfb:perguntao-2026:q123`; `rfb:preenchimento:<path>#<ancora>`; `cp:treinamento-2026:s12` |
| `Interpretacao` | `id` | id estável atribuído na estruturação |
| `Trecho` | `id` | sha256(fonte + localizador + ordem); o texto tem `hash` próprio |
| `Dossie` | `id` | id do dossiê |
| `PessoaFisica` | `id_pseudonimo` | `pseudonimizar_cpf(cpf)`: HMAC-SHA256 em hex de 64 caracteres (`docs/seguranca.md`) |
| `PessoaJuridica` | `cnpj` | 14 caracteres, sem pontuação (numérico ou alfanumérico) |
| `Documento` | `hash` | SHA-256 do arquivo (o mesmo do `POST /v1/documents`) |
| `ItemPatrimonial`, `Saldo`, `Movimento`, `FatoFiscal`, `Apontamento` | `id` | hash determinístico gerado na carga (MERGE idempotente) |

`Dispositivo.referencia` (ex.: "Art. 25, § 1º") e `Interpretacao.referencia` são rótulos para
leitura humana, **não** chaves: não são únicos entre fontes. Têm índice simples.

### 3. Relações

- **Grafo 1**: `EXIGE` (com `grupo` e `condicao`), `SUBSIDIA`, `DECLARADO_EM`, `CONFRONTA`,
  `FUNDAMENTA`, `TRATA_DE`, `PERTENCE_A`, `INTERPRETA`, `ALTERA`, `EXPLICA`. Para os trechos:
  `FROM_DOCUMENT`, `NEXT_CHUNK`, `FROM_CHUNK`.
- **Grafo 2** (nota, tabela 11): `TITULAR_DE`, `DEPENDENTE_EM`, `POSSUI` (`percentual`),
  `TEM_SALDO`, `TEM_MOVIMENTO`, `MANTIDO_EM`, `PARTICIPACAO_EM`, `CONTEM`, `CONTRAPARTE`,
  `BENEFICIARIO`, `INTEGRA`, `EMITIDO_POR`, `EM_NOME_DE`, `REFERE_SE_A`, `EXTRAIDO_DE`
  (`pagina`, `confianca`), `TEM_APONTAMENTO`, `FUNDAMENTADO_EM`.
- Entre os grafos não há relação: a ligação é por código (`Documento.tipo_codigo` →
  `TipoDocumento.codigo`, `ItemPatrimonial.tipo_codigo` → `TipoItem.codigo`,
  `Apontamento.verificacao_codigo` → `Verificacao.codigo`).

### 4. Tipos e unidades das propriedades com valor (proposta inicial)

Comparações de valor são feitas só em código (regra de produto 1). O grafo guarda os valores
assim:

| Propriedade | Tipo Neo4j | Unidade / regra |
|---|---|---|
| `Saldo.valor`, `Movimento.valor`, `FatoFiscal.valor`, `FatoFiscal.imposto`, `FatoFiscal.reembolso` | `FLOAT` | unidades da moeda de `moeda` (padrão `BRL`); o código compara com `Decimal` arredondado a 2 casas e a tolerância da `Verificacao` |
| `Saldo.moeda`, `Movimento.moeda` | `STRING` | ISO 4217 (`BRL`, `USD`...) |
| `Saldo.quantidade`, `Movimento.quantidade` | `FLOAT` | unidades do ativo (ações, cotas) |
| `Saldo.base` | `STRING` | `custo` \| `mercado` \| `contabil`: só se comparam saldos de mesma base (nota 6.5) |
| `POSSUI.percentual` | `FLOAT` | 0 a 100 |
| `Saldo.data`, `Movimento.data`, `FatoFiscal.data_pagamento` | `DATE` | data civil |
| `Dossie.exercicio`, `Dossie.ano_calendario`, `Documento.ano_calendario`, `*.ano_inicio`, `*.ano_fim` | `INTEGER` | ano (vigência em ano-calendário; `ano_fim` nulo = vigente) |
| `FatoFiscal.periodo` | `STRING` | `AAAA-MM` |
| `EXTRAIDO_DE.confianca` | `FLOAT` | 0 a 1 |
| `*.embedding` | `LIST<FLOAT>` | `OPENAI_EMBEDDING_DIMENSIONS` posições |

Mudanças nesta tabela são combinadas com Garimpo e Sinapse e registradas aqui.

### 5. Índices

| Nome | Tipo | Alvo | Para quê |
|---|---|---|---|
| `trecho_embedding` | VECTOR (cosine) | `Trecho.embedding` | rota vetorial do agente de respostas |
| `tipo_documento_embedding` | VECTOR (cosine) | `TipoDocumento.embedding` | classificador e resolução de entidades (nota 7.3) |
| `tipo_item_embedding` | VECTOR (cosine) | `TipoItem.embedding` | resolução de entidades |
| `trecho_texto` | FULLTEXT (`brazilian`) | `Trecho.texto` | busca híbrida: códigos, números, termos exatos |
| `dispositivo_referencia`, `interpretacao_referencia` | RANGE | `referencia` | busca pelo rótulo humano |
| `normativo_status` | RANGE | `:Normativo(status)` | filtro "só aprovados" |
| `documento_tipo_codigo`, `item_patrimonial_tipo_codigo`, `apontamento_verificacao_codigo` | RANGE | códigos de junção | consultas entre os grafos (nota 7.1) |

Dimensão dos vetores: `OPENAI_EMBEDDING_DIMENSIONS` (padrão 1536, de `text-embedding-3-small`),
lida pela migração e pelo pipeline de embeddings. O pipeline passa `dimensions` na chamada à
API e confere contra `SHOW INDEXES` antes de gravar.

Se os evals mostrarem que o stemming do `brazilian` atrapalha códigos e números, entra um
segundo índice full-text (`standard-no-stop-words`) na mesma propriedade, por migração nova.

### 6. Migrações

- Código em `src/irpf_ai/graph/migrations.py`; execução com
  `uv run python -m irpf_ai.graph.migrate` (`--status` só lê, não cria nada no schema). No
  Railway, roda como pre-deploy da `api`. `NEO4J_MIGRATE_ON_STARTUP=true` também aplica no
  startup, sem derrubar a API se falhar.
- Cada migração é uma lista de comandos `CREATE ... IF NOT EXISTS` com nome explícito, um por
  transação. A aplicada vira `(:SchemaMigration {version, name, checksum, applied_at})`, com
  `version` única. Rodar de novo não faz nada.
- A versão só é registrada depois de `db.awaitIndexes` e da verificação do schema efetivo (a
  0001 confere dimensão e similaridade dos índices vetoriais com `SHOW INDEXES`, porque
  `IF NOT EXISTS` compara só o nome). Execução interrompida não registra nada e é refeita na
  próxima; schema divergente falha com `MigrationSchemaError`.
- O checksum cobre comandos e parâmetros. **Editar uma migração aplicada é erro**: crie uma
  versão nova. Mudar a dimensão dos vetores exige migração nova, que derruba e recria os
  índices vetoriais, e recarga dos embeddings.
- Parâmetros (como a dimensão) vão por `$parametro`, nunca interpolados no Cypher.
- Só recursos do Community (que roda em development e staging): unicidade, RANGE, VECTOR e
  FULLTEXT. Node key e constraint de existência são Enterprise e ficam de fora.

## Consequências

- Isolar os dados dos clientes em produção depois (banco separado) é viável, porque a ligação
  entre grafos é por código.
- O agente de respostas (ADR 0002) monta a whitelist de labels a partir da seção 1 e exclui
  `:SchemaMigration`.
- Vetores gerados de texto de cliente (Grafo 2) recebem a mesma proteção dos dados de origem
  (nota 7.3). Quando existirem, ganham índice próprio em migração nova.
