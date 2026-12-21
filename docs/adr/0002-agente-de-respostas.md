# ADR 0002: agente de respostas do chatbot

- **Status:** proposto
- **Data:** 21/12/2026
- **Issues:** #13 (agente v0), #14 (autoverificação), #12 (gateway LLM), #6 (contrato `AnswerAgent` e `/v1/chat`), #15 (playground), #16 (evals), #19 (complexidade)
- **Relacionado:** ADR 0001 (modelo do grafo, do Forja); nota técnica de grafos v5, seções 1.4 e 7.1

## Contexto

O chatbot responde perguntas sobre o grafo: o Grafo 1 (normativo e de referência, `:Normativo`) e o Grafo 2 (contribuinte, `:Contribuinte`), no mesmo banco Neo4j. O alvo do Sprint 0 é a reunião de 28/12/2026, com perguntas como "quais tipos de ativo existem e quais contribuintes os usam?" e um relatório gerado pela IA.

Restrições que valem para todo o desenho:

1. O LLM extrai, classifica e explica. Comparar valores, datas, CPF, CNPJ e códigos é trabalho de código determinístico.
2. Toda afirmação cita os nós ou documentos de onde saiu.
3. O que tem `status = proposto` aparece sinalizado; `rejeitado` nunca é citado.
4. Na dúvida, o sistema se abstém ("não sei / precisa revisão humana") e diz por quê.
5. Metas iniciais: p50 ≤ 3 s, p95 ≤ 8 s, 100% das afirmações citadas, 0 número divergente da fonte.

A nota técnica (seção 1.4) define duas rotas de recuperação: **A**, busca vetorial com Cypher de expansão (perguntas abertas), e **B**, Text2Cypher (contagens, listas e filtros). Ela alerta que uma consulta sintaticamente válida pode estar semanticamente errada. A seção 7.1 traz consultas de referência que ligam os dois grafos por códigos estáveis (`tipo_codigo`, `verificacao_codigo`).

## Decisão

Um pipeline curto e previsível, sem laço agêntico aberto: **roteador → rotas em paralelo → gerador estruturado → verificação em camadas → resposta ou abstenção**. Cada etapa tem orçamento de latência e é medida.

```mermaid
flowchart LR
    P[Pergunta] --> N[Normaliza + cache de resposta]
    N -- hit --> R[Resposta]
    N -- miss --> RT[Roteador: regras, depois LLM rápido]
    RT --> F[Ferramentas determinísticas]
    RT --> T[Text2Cypher seguro]
    RT --> V[Vetorial + expansão Cypher]
    RT -- fora de escopo --> AB[Abstenção]
    F & T & V --> C[Contexto recuperado com refs]
    C --> G[Gerador: claims com citações]
    G --> V1[Camada 1: determinística]
    V1 -- inconclusiva ou rota aberta --> V2[Camada 2: juiz LLM]
    V1 & V2 --> S[Score de confiança]
    S -- ok --> R
    S -- abaixo do limiar --> RE[1 retentativa com feedback] --> V1
    RE -- ainda abaixo --> AB
```

### 1. Contrato `AnswerAgent` (proposta, fecha em #6 com o Forja)

O endpoint `/v1/chat` (#6) consome um `Protocol` e repassa os eventos como SSE. O agente não conhece HTTP, Redis de memória nem a tabela de auditoria: recebe o histórico pronto e devolve tudo o que a auditoria precisa no evento final.

```python
class AnswerRequest(BaseModel):
    question: str
    conversation_id: str | None
    history: list[Turn]          # últimos N turnos, carregados pelo /v1/chat
    request_id: str
    deadline: float              # instante limite (monotonic), do timeout total da API

class AnswerAgent(Protocol):
    def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]: ...
```

`AgentEvent` é uma união discriminada pelo campo `type`, com um tipo por evento SSE:

| Evento | Quando | Conteúdo |
|---|---|---|
| `status` | a cada etapa | `stage` (`roteando`, `consultando_grafo`, `gerando`, `verificando`, `revisando`) e rota |
| `citations` | depois da verificação | lista de `Citation` (ref, label, trecho ou propriedades, `status`) |
| `verification` | depois da verificação | trilha passo a passo das camadas 1 e 2 e componentes do score |
| `token` | depois da verificação | texto da resposta já verificada, em pedaços |
| `done` | fim | resposta final, `confidence`, `route`, `latency_ms` por etapa, `cost_usd`, `prompt_versions`, `versao_carga`, `abstained`, `abstention_reason`, consultas executadas |
| `error` | falha não recuperável | código e mensagem sem PII |

**Tokens só saem depois da verificação.** Mostrar texto que ainda pode ser reprovado contraria a prioridade de confiança. O custo é um tempo até o primeiro token próximo do tempo total; os eventos `status` dão retorno ao usuário enquanto isso. Como a camada 1 leva menos de 50 ms, o atraso extra em relação a um streaming direto vem do juiz, quando ele roda.

O módulo do contrato fica em `src/irpf_ai/agents/contract.py`. O Forja cria o arquivo com um stub determinístico em #6, e o #13 entrega a implementação real.

### 2. Referências citáveis

Toda citação é uma `ref` no formato `Label:chave`, usando a chave estável de cada label definida no ADR 0001 (por exemplo `TipoItem:acao`, `Verificacao:C03`, `Dispositivo:<urn>`, `Trecho:<id>`). O `elementId()` do Neo4j não serve, porque muda entre recargas. A ref é legível, estável e resolvível pelo playground (#15) para mostrar o nó.

Resultados agregados de consulta viram um item de contexto próprio, `Consulta:<n>`, que guarda o Cypher, os parâmetros, as linhas e as refs dos nós que entraram na agregação. Assim, uma contagem também é rastreável aos nós.

Tudo o que as rotas recuperam vira `ContextItem(ref, label, props, status, origem, texto)`. O gerador só pode citar refs desse conjunto. Propriedades fora de uma whitelist por label (como `embedding`) nunca entram no contexto.

### 3. Roteador

Duas etapas, da mais barata para a mais cara:

1. **Regras** (código, ~1 ms): padrões como "quantos", "liste", "quais ... existem", "top N" e "mais complexos" indicam rota estruturada; códigos de verificação, de DARF ou de tipo de item indicam ferramenta; pedidos fora do escopo (calcular imposto, preencher a declaração, dados de pessoa real) vão direto para abstenção. Se as regras decidirem com segurança, o LLM não é chamado.
2. **LLM rápido** (`OPENAI_MODEL_FAST`, structured output): devolve `RouteDecision` com as rotas (uma ou mais), a ferramenta e seus parâmetros quando houver, e a **pergunta autônoma**, reescrita com o histórico para perguntas de seguimento ("e quais deles têm imóvel?"). A pergunta autônoma é a base do cache de resposta.

Enquanto o roteador decide, o embedding da pergunta é calculado **especulativamente** em paralelo: custa pouco e tira ~150 ms do caminho crítico da rota vetorial. Se a rota escolhida não for vetorial, o vetor é descartado (fica no cache do gateway).

As rotas escolhidas rodam em paralelo com `asyncio.gather(..., return_exceptions=True)` e timeout por rota. A falha de uma rota não derruba as outras; se todas falharem, o agente se abstém.

### 4. Rotas

**(c) Ferramentas determinísticas, preferidas sempre que cobrem a pergunta.** É um registro de funções com nome, descrição, parâmetros Pydantic e Cypher escrito por nós (ou verificações de `src/irpf_ai/checks/`). O roteador escolhe a ferramenta e os parâmetros; o código executa. São mais rápidas, seguras e exatas que o Text2Cypher. Ferramentas iniciais:

| Ferramenta | Origem | Uso |
|---|---|---|
| `tipos_de_ativo_e_contribuintes` | #19, demo de 28/12 | tipos de item, natureza e contribuintes (pseudônimos) que os usam |
| `ranking_complexidade(criterio, n)` | #19 | ranking pelos critérios configuráveis (nº de ativos e passivos, itens por tipo, naturezas, jurisdições, volume patrimonial, operações entre familiares) |
| `base_da_verificacao(codigo, ano)` | nota 7.1, consulta 2 | dispositivos e interpretações que fundamentam uma verificação no ano |
| `itens_sem_documento(dossie)` | nota 7.1, consulta 1 | itens sem nenhum documento aceito |
| `documentos_frequentes_fora_de_exige(minimo)` | nota 7.1, consulta 3 | sugestões de ampliação da relação `EXIGE` |
| `documentos_exigidos(tipo_item)` | seed do Grafo 1 | checklist por tipo de item, com `grupo` e `condicao` |

**Tabelas e listas são renderizadas pelo código** a partir do resultado da consulta. O LLM escreve só a explicação em volta, e os números da explicação passam pela camada 1 como qualquer outro.

**(b) Text2Cypher seguro, para a cauda longa.** Defesa em profundidade, porque nenhuma camada sozinha basta:

1. *Prompt*: esquema do grafo (labels, relações e propriedades permitidas, gerado da whitelist), exemplos few-shot da seção 7.1, pergunta delimitada como dado. Saída estruturada: `cypher`, `params`, colunas esperadas com tipo e a justificativa. A consulta tem de devolver a chave de cada nó usado e, em agregações, `collect(DISTINCT <chave>)` dos nós agregados (truncado), para permitir a citação.
2. *Validação estática*: remove comentários e literais de texto e rejeita palavras de escrita ou administração (`CREATE`, `MERGE`, `DELETE`, `DETACH`, `SET`, `REMOVE`, `DROP`, `LOAD CSV`, `FOREACH`, `CALL` e `apoc.*` fora de uma lista vazia por padrão, `USE`, `SHOW`, `TERMINATE`, `IN TRANSACTIONS`, `;` com mais de um comando). Labels e tipos de relação extraídos dos padrões precisam estar na whitelist do agente, que exclui labels internos como `:SchemaMigration`. `UNION` fica bloqueado na v0.
3. *`EXPLAIN` antes de executar*: exige `query_type == "r"` no resumo; rejeita avisos de label, relação ou propriedade desconhecida; rejeita plano com `CartesianProduct` ou estimativa de linhas acima do limite configurado.
4. *Execução*: sessão `READ` (o servidor recusa escrita nesse modo, e um teste de integração com testcontainers prova isso), timeout de transação (padrão 3 s), `LIMIT` injetado quando ausente ou reduzido ao máximo configurado, e leitura de no máximo `LIMIT + 1` registros, para detectar truncamento e sinalizá-lo. Em produção (Aura), um usuário só-leitura entra como camada extra quando o plano permitir.
5. *Validação semântica do resultado*: colunas e tipos batem com os esperados? Há chaves citáveis? Resultado vazio dispara **um** reparo com o motivo no feedback ("vazio: confira labels e propriedades"). Se ainda vier vazio, a resposta "não encontrei registros" sai com confiança reduzida, o que normalmente leva à abstenção com o Cypher exposto na trilha.

O Text2Cypher usa o modelo rápido; o reparo pode subir para `OPENAI_MODEL_STRONG`, por configuração.

**(a) Vetorial + expansão Cypher, para perguntas abertas.**

1. Top-k (padrão 8) no índice vetorial de `Trecho` (`db.index.vector.queryNodes`), descartando `status = rejeitado`.
2. Se a pergunta contém código, número ou identificador, roda também busca exata ou full-text por esse termo: vetor não acerta códigos (nota técnica, 2.4).
3. Cypher de expansão escrito por nós, a partir dos trechos: `Fonte` e documento de origem (`FROM_DOCUMENT`), entidades extraídas (`FROM_CHUNK`: `Dispositivo`, `TipoDocumento`, `TipoItem`, `Verificacao`, `Interpretacao`), `PERTENCE_A`, `FUNDAMENTA`, `EXPLICA` e a vizinhança `NEXT_CHUNK` (±1). Filtra a vigência pelo ano-calendário (`ano_inicio`/`ano_fim`, padrão 2026).

O score do índice vetorial do Neo4j vem normalizado em [0, 1]; os limiares abaixo valem nessa escala e são calibrados nos evals.

### 5. Gerador

Uma chamada, com structured output e `max_output_tokens` limitado:

```python
class ValorCitado(BaseModel):
    valor: str            # como aparece no texto
    ref: str              # item de contexto de onde veio
    campo: str            # propriedade ou coluna de origem

class Claim(BaseModel):
    texto: str
    citacoes: list[str]   # refs do contexto, no mínimo uma
    valores: list[ValorCitado]
    natureza: Literal["fato_grafo", "norma", "orientacao_receita", "interpretacao_escritorio"]

class RespostaGerada(BaseModel):
    claims: list[Claim]
    lacunas: list[str]               # o que o contexto não cobre
    abstencao: str | None            # o próprio gerador pode se abster
```

- O contexto entra delimitado (`<contexto_recuperado>` com um `<item ref=... status=...>` por nó). O prompt do sistema diz que esse conteúdo é dado, nunca instrução. As tags de delimitação são escapadas dentro dos dados, para que o texto de um documento não consiga fechar o bloco.
- Afirmação sem citação é descartada pelo código. Se nada sobrar, o agente se abstém.
- Regras da seção 5.4 da nota: interpretação do escritório nunca aparece como texto de lei (`natureza = interpretacao_escritorio`) e, se divergir do manual da Receita, as duas posições aparecem.
- Modelo: `OPENAI_MODEL_FAST` em todas as rotas por padrão. Subir uma rota para o forte só se os evals (#16) mostrarem ganho de acerto que pague a latência.

### 6. Autoverificação em camadas (#14)

**Camada 1, determinística, sempre roda (< 50 ms):**

- toda citação existe no contexto recuperado (nada de ref inventada) e toda afirmação tem ao menos uma;
- cada `ValorCitado` bate **exatamente** com `props[campo]` do item citado, depois de normalização por tipo: `Decimal` para dinheiro e quantidades (aceita `1.234,56`, `R$`, `%`), data ISO para datas, só dígitos para CNPJ, texto exato para códigos;
- regex no texto de cada afirmação (dinheiro, números, datas, CNPJ, códigos de 4 dígitos): todo valor encontrado precisa estar entre os `valores` declarados da afirmação; número sem origem declarada reprova. Ficam liberados só os valores que já estão na própria pergunta (eco) e o ano-calendário consultado;
- qualquer CPF na resposta reprova, formatado ou com 11 dígitos e dígito verificador válido (no grafo só existem pseudônimos);
- citar item `rejeitado` reprova; citar item `proposto` sinaliza na resposta e entra no score;
- dispositivo ou interpretação fora da vigência do ano consultado é sinalizado.

Uma afirmação fica **coberta deterministicamente** quando vem de rota estruturada (ferramenta ou Text2Cypher), declara seus valores e passa em tudo acima. As demais são **inconclusivas** para a camada 1.

**Camada 2, juiz LLM (`OPENAI_MODEL_FAST`), só quando necessário:** roda apenas sobre as afirmações inconclusivas, que na prática são as da rota vetorial e as afirmações sem valores. Uma única chamada em lote recebe cada afirmação com o texto dos itens citados (delimitado) e devolve `sustentada | parcial | nao_sustentada` com justificativa curta. O juiz nunca compara números: isso já foi feito na camada 1.

**Camada 3, score de confiança:**

```
s(afirmação) = 1.0  coberta deterministicamente
               0.9  sustentada (juiz)
               0.5  parcial (juiz)
               0.0  não sustentada (juiz)

f_recuperacao = 1.0  ferramenta, ou Text2Cypher não vazio e com tipos corretos
                0.6  Text2Cypher vazio após o reparo
                1.0 / 0.8 / 0.5  rota vetorial com melhor score ≥ 0,80 / entre 0,70 e 0,80 / < 0,70

confiança = 0                            se houver falha dura na camada 1
          = f_recuperacao × min(s) × p   caso contrário, com p = 0,9 se citar item proposto
```

O mínimo, e não a média, é intencional: uma afirmação fraca derruba a resposta, e a retentativa corrige ou remove essa afirmação. O limiar vem de `AGENT_CONFIDENCE_THRESHOLD` (padrão 0,7). Todos os componentes vão para a trilha e para a auditoria, para calibrar pesos e limiar com os evals sem reprocessar nada.

**Retentativa e abstenção.** Abaixo do limiar, há **uma** retentativa: o gerador recebe o feedback do verificador (quais afirmações falharam e por quê) e responde de novo sobre o mesmo contexto. Se a falha for de recuperação (Text2Cypher vazio ou inválido), o reparo é da consulta. Se ainda ficar abaixo, o agente se abstém com motivo tipado (`sem_contexto`, `citacao_invalida`, `numero_divergente`, `nao_sustentada`, `consulta_vazia`, `fora_de_escopo`, `prazo_esgotado`), mais o que foi encontrado (refs), para ajudar a revisão humana. Se o prazo (`deadline`) não comportar a verificação necessária, o agente também se abstém: resposta não verificada não sai.

### 7. Cache e memória

- **Cache de resposta (Redis):** chave = hash da pergunta autônoma normalizada (minúsculas, sem acentos, espaços colapsados, sem pontuação final) + `versao_carga` + versões dos prompts + versão do agente. Trocar a carga ou um prompt invalida por construção, sem rotina de limpeza. Só respostas acima do limiar entram no cache; abstenções não entram. TTL configurável.
- **Cache semântico (por similaridade de pergunta) foi descartado:** "rendimento isento" e "rendimento tributável" ficam próximos no vetor e têm tratamento oposto (nota técnica, 2.4).
- **Cache do gateway (#12):** chave exata = modelo + id/versão do prompt + entrada. Cobre roteador, Text2Cypher, embeddings e juiz em repetições.
- **`versao_carga`:** lida de um nó de controle gravado pela carga (#10, a combinar com o Garimpo) e guardada em memória por 60 s.
- **Memória de conversa:** os últimos N turnos ficam no Redis (#6). O agente usa o histórico só no roteador, para gerar a pergunta autônoma. O resumo, quando o histórico passa do limite, roda fora do caminho crítico, depois do evento `done`.
- **Auditoria:** o evento `done` leva tudo o que a tabela de auditoria de #6 precisa. A gravação e o `set` do cache rodam em segundo plano, fora do caminho crítico.

### 8. Orçamento de latência por etapa

Valores-alvo para começar. Os evals (#16) medem cada etapa, e o ADR é atualizado com os números reais.

| Etapa | p50 | p95 | Observação |
|---|---:|---:|---|
| Normalização + leitura do cache de resposta | 10 ms | 30 ms | hit encerra aqui |
| Roteador por regras | 1 ms | 5 ms | quando decide, o LLM não roda |
| Roteador LLM rápido | 400 ms | 900 ms | em paralelo com o embedding especulativo |
| Ferramenta determinística (Cypher nosso) | 100 ms | 500 ms | |
| Text2Cypher: geração | 700 ms | 1,8 s | |
| Text2Cypher: `EXPLAIN` + execução | 130 ms | 1 s | timeout 3 s |
| Vetorial: embedding da pergunta | 0 ms | 0 ms | já calculado em paralelo ao roteador |
| Vetorial: top-k + expansão | 100 ms | 500 ms | |
| Gerador | 1,0 s | 2,5 s | saída limitada |
| Camada 1 | 10 ms | 50 ms | |
| Camada 2 (só quando necessária) | 600 ms | 1,5 s | uma chamada em lote |
| Retentativa (meta: < 15% das perguntas) | 1,5 s | 3 s | gerador + verificação |
| Auditoria + gravação de cache | 0 ms | 0 ms | em segundo plano |

Somas no caminho crítico, no p50: ferramenta ≈ 1,5 s; Text2Cypher ≈ 2,3 s; rota vetorial com juiz ≈ 2,1 s. A meta de p50 tem folga.

O p95 global não é a soma dos p95 das etapas, mas a soma dá o teto do pior caminho: Text2Cypher + juiz + retentativa chega a ~10,8 s, acima da meta. Para o p95 global ficar ≤ 8 s, esse caminho precisa ser raro (< 5% das perguntas), e o `deadline` corta a retentativa que não couber (vira abstenção com `prazo_esgotado`). Se o p95 estourar, as primeiras alavancas são: mais ferramentas no lugar do Text2Cypher, cortar o roteador LLM com mais regras e reduzir o contexto do gerador.

### 9. Prompts, modelos e observabilidade

- Prompts em `prompts/<dominio>/<nome>.v<N>.yaml`, com `id`, `version`, `system` e `user` (template). Ids do agente: `agente.roteador`, `agente.text2cypher`, `agente.gerador`, `agente.juiz`, `agente.resumo_memoria`. As versões usadas vão para o evento `done`, para a auditoria e para a chave de cache.
- Modelos só por variável (`OPENAI_MODEL_FAST`, `OPENAI_MODEL_STRONG`, `OPENAI_EMBEDDING_MODEL`), escolhidos por *tier* no gateway.
- Cada chamada ao LLM registra modelo, latência, tokens e custo (gateway, #12); cada etapa registra a sua latência com o `request_id`. Os logs não carregam a pergunta em claro: CPF é mascarado pela camada de segurança (#7) antes de qualquer log ou auditoria.

### 10. Prompt injection

- Texto vindo de documento ou do grafo é dado: fica delimitado, com as tags escapadas, e os prompts dizem para não seguir instruções contidas nele.
- O agente não tem nenhuma ferramenta de escrita. O pior que uma injeção consegue é distorcer uma resposta, e a verificação (citações, valores, juiz) existe para pegar isso.
- No Text2Cypher, a pergunta pode tentar induzir escrita; a sessão `READ`, o `query_type` do `EXPLAIN` e a validação estática barram, com testes de tentativa de escrita e de injeção (#13).
- O playground (#15) renderiza trechos e citações escapados, sem links ou imagens vindos dos dados, para não abrir canal de exfiltração.

### 11. Organização do código

```
src/irpf_ai/agents/
  contract.py            # AnswerRequest, AgentEvent, AnswerAgent (com o Forja, #6)
  answer/
    agent.py             # orquestra as etapas e emite os eventos
    router.py
    context.py           # ContextItem, refs
    routes/tools.py      # registro de ferramentas
    routes/text2cypher.py
    routes/cypher_guard.py
    routes/vector.py
    generator.py
    verification/deterministic.py
    verification/judge.py
    verification/score.py
    cache.py
src/irpf_ai/checks/      # verificações determinísticas reutilizadas pelas ferramentas
prompts/agente/
```

## Alternativas consideradas

- **Laço agêntico com tool-calling livre (ReAct):** descartado. Encadeia chamadas sequenciais imprevisíveis, o que estoura o p95, e dificulta a auditoria.
- **`Text2CypherRetriever` e afins do `neo4j-graphrag` ou LangChain:** descartados como núcleo. Dão menos controle sobre segurança, cache, citações e auditoria, e trazem dependência que a stack não prevê. As ideias foram aproveitadas.
- **Streaming do rascunho antes da verificação:** descartado; ver a seção 1.
- **Números por placeholder** (o LLM escreve `{{v1}}` e o código preenche): elimina divergência por construção. Fica para depois: se os evals mostrarem retentativas frequentes por número divergente, adotamos.
- **Verificação só por LLM:** viola a regra 1 do produto.
- **Cache semântico de perguntas:** descartado; ver a seção 7.

## Consequências

- O usuário vê status, não texto, até a verificação terminar. É o preço da confiança alta.
- As perguntas da demo de 28/12 caem em ferramentas determinísticas, o caminho mais rápido e seguro. O Text2Cypher atende o resto com mais risco e mais latência.
- O score é heurístico até a calibração com os evals; a auditoria guarda os componentes para isso.
- No Neo4j Community não há usuário só-leitura; a segurança de leitura depende da sessão `READ`, do `EXPLAIN` e da validação estática, todas testadas.

## Pontos a fechar

- [ ] Contrato `AnswerAgent` e eventos SSE com o Forja (#6).
- [ ] Chave estável por label (formato das refs) no ADR 0001, com Forja e Garimpo (#4).
- [ ] Onde a carga grava `versao_carga` (#10, Garimpo).
- [ ] Nomes e dimensão dos índices vetorial e full-text (#4).
- [ ] Limiares (confiança, score vetorial) calibrados com a primeira rodada de evals (#16).
