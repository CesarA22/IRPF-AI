# ADR 0002: agente de respostas do chatbot

- **Status:** proposto
- **Data:** 21/12/2026
- **Issues:** #13 (agente v0), #14 (autoverificação), #12 (gateway LLM), #6 (contrato `AnswerAgent` e `/v1/chat`), #7 (pseudonimização), #15 (playground), #16 (evals), #19 (complexidade)
- **Relacionado:** ADR 0001 (modelo do grafo e chave estável por label, do Forja); nota técnica de grafos v5, seções 1.4 e 7.1

## Contexto

O chatbot responde perguntas sobre o grafo: o Grafo 1 (normativo e de referência, `:Normativo`) e o Grafo 2 (contribuinte, `:Contribuinte`), no mesmo banco Neo4j. O alvo do Sprint 0 é a reunião de 28/12/2026, com perguntas como "quais tipos de ativo existem e quais contribuintes os usam?" e um relatório gerado pela IA.

Restrições que valem para todo o desenho:

1. O LLM extrai, classifica e explica. Comparar valores, datas, CPF, CNPJ e códigos é trabalho de código determinístico.
2. Toda afirmação cita os nós ou documentos de onde saiu.
3. Só elementos aprovados geram apontamentos. O que tem `status = proposto` pode aparecer como informação, sempre sinalizado; `rejeitado` nunca é citado.
4. CPF nunca aparece em claro fora da camada de pseudonimização.
5. Na dúvida, o sistema se abstém ("não sei / precisa revisão humana") e diz por quê.
6. Metas iniciais: p50 ≤ 3 s, p95 ≤ 8 s, 100% das afirmações citadas, 0 número divergente da fonte.

A nota técnica (seção 1.4) define duas rotas de recuperação: **A**, busca vetorial com Cypher de expansão (perguntas abertas), e **B**, Text2Cypher (contagens, listas e filtros). Ela alerta que uma consulta sintaticamente válida pode estar semanticamente errada. A seção 7.1 traz consultas de referência que ligam os dois grafos por códigos estáveis (`tipo_codigo`, `verificacao_codigo`).

## Decisão

Um pipeline curto e previsível, sem laço agêntico aberto: **entrada sanitizada → pergunta autônoma → rotas em paralelo → gerador estruturado → verificação em camadas → resposta ou abstenção**. Cada etapa tem orçamento de latência, é medida e respeita um prazo total.

```mermaid
flowchart LR
    P[Pergunta com CPF pseudonimizado no #6] --> H{Tem histórico?}
    H -- não --> RT[Roteador: regras, senão LLM rápido]
    H -- sim --> RW[LLM rápido: pergunta autônoma + rotas]
    RW --> RO[Rotas em paralelo]
    RT --> RO
    RT -- fora de escopo --> AB[Abstenção]
    RO --> CT[Contexto com refs e status resolvidos]
    CT --> C{Prosa guardada para estes fatos?}
    C -- sim --> R[Resposta]
    C -- não --> G[Gerador: claims com citações]
    G --> V1[Camada 1: determinística]
    V1 --> V2[Camada 2: juiz LLM, só prosa do LLM]
    V2 --> S[Score por afirmação]
    S -- ok --> R
    S -- abaixo do limiar --> RE[1 retentativa com feedback]
    RE --> V1
    RE -- ainda abaixo ou sem prazo --> AB
```

### 1. Contrato `AnswerAgent` (combinado com o Forja em #6)

O endpoint `/v1/chat` (#6) consome um `Protocol` e repassa os eventos como SSE. O agente não conhece HTTP, o Redis de memória nem a tabela de auditoria: recebe a pergunta já sanitizada e o histórico pronto, e devolve no evento final tudo o que a auditoria precisa.

```python
class AnswerRequest(BaseModel):
    question: str  # já sanitizada pelo /v1/chat (CPF pseudonimizado)
    conversation_id: str | None
    history: list[Turn]  # últimos N turnos, carregados pelo /v1/chat
    request_id: str
    deadline: float  # instante limite (time.monotonic) do orçamento do agente


class AnswerAgent(Protocol):
    def answer(self, request: AnswerRequest) -> AsyncIterator[AgentEvent]: ...
```

A implementação é um gerador assíncrono (`async def answer(...)` com `yield`), consumido com `async for`. `AgentEvent` é uma união discriminada pelo campo `type`, com um tipo por evento SSE:

| Evento | Quando | Conteúdo |
|---|---|---|
| `status` | a cada etapa | `stage` (`roteando`, `consultando_grafo`, `gerando`, `verificando`, `revisando`) e rota |
| `citations` | depois da verificação | lista de `Citation` (ref, label, trecho ou propriedades, `status`) |
| `verification` | depois da verificação | trilha passo a passo das camadas 1 e 2 e componentes do score |
| `facts` | depois da verificação dos fatos, só quando ainda falta gerar a explicação | afirmações e tabelas dos fatos, no formato do `done` |
| `token` | depois da verificação | texto da resposta já verificada, em pedaços |
| `done` | fim | `AnswerResult` completo (abaixo) |
| `error` | falha não recuperável | código e mensagem sem PII |

**O `done` é autossuficiente.** Ele carrega o `AnswerResult` inteiro: texto final, claims, citações, trilha de verificação, confiança e seus componentes, rota, consultas executadas (Cypher e parâmetros), `latency_ms` por etapa, uso de tokens (entrada e saída, por modelo e total, para o #15), `cost_usd`, `prompt_versions`, `versao_carga`, `abstained`, `abstention_reason` e o bloco `cache` (abaixo). O #6 grava a auditoria só a partir do `done`; os eventos intermediários servem à experiência do usuário e podem ser ignorados.

**Perfil público do `done` (#137).** O agente e o `ChatService` produzem o `AnswerResult` completo, que vai à auditoria, à conversa gravada e ao playground (em processo). Pelo HTTP, o `/v1/chat` manda ao navegador só o recorte que a interface usa: `answer`, `claims`, `citations`, `tables`, `verification`, `confidence`, `abstained` e `abstention_reason` (lista permitida em `api/perfil_publico.py`). Consultas com o Cypher, custo e uso, versões de prompt e do agente, latência por etapa, rota, `versao_carga`, componentes da confiança e o bloco `cache` não saem. O `done` completo pelo HTTP só sai para os evals, com o token de serviço `EVALS_TOKEN` no header `X-Evals-Token`. O proxy do web não repassa esse header.

**Perfil público em todos os eventos (#162).** O recorte vale para o stream inteiro, por lista permitida de cada evento (`api/perfil_publico.py`, fixada no teste de contrato): `status` (`stage`, `route`), `citations`, `verification` (`steps`, `confidence`, sem `confidence_components`), `facts` (`claims`, `tables`), `token`, `title` (`title`, `provisional`, sem a origem), `done` (o recorte acima) e `error` (`code`, `message`). O detalhe dos passos de verificação é texto fixo: nunca o nome da classe de um erro (ex.: `explicação omitida: serviço de IA indisponível`). Com o `X-Evals-Token`, os eventos saem completos.

**Tokens só saem depois da verificação.** Mostrar texto que ainda pode ser reprovado contraria a prioridade de confiança. O custo é um tempo até o primeiro token próximo do tempo total; os eventos `status` dão retorno ao usuário enquanto isso.

**Fatos primeiro (#198).** Os fatos ficam prontos em milissegundos, e a explicação leva segundos. Quando ela ainda vai ser gerada, os fatos já verificados saem antes:

`citations` → `verification` → `facts` → `status` (`gerando`) → `token` → `done`

Nos outros casos (rota vetorial, explicação guardada, desligada, em pausa ou sem tempo, resposta que abre com o aviso do ano, e abstenção) não há `facts`, porque o `done` sai em seguida. Depois de um `facts`, a interface pode contar com isto:

- As últimas afirmações do `done` são as do `facts`, iguais em tudo. As da explicação, no máximo 4 (`MAX_AFIRMACOES`), ficam acima.
- As tabelas e as citações são as mesmas, então a numeração das fontes não muda.
- `facts` sai no máximo uma vez por tentativa, isto é, por stream. O turno interrompido e reenviado é outra tentativa e traz outro `facts`: a interface troca o que tinha da anterior, porque o grafo pode ter mudado.
- O `done` nunca é abstenção. A guarda contra CPF roda antes do primeiro evento com conteúdo.
- Falha da explicação, do provedor ou nossa, termina em `done` só com os fatos. Um `error` ainda pode vir, mas por causa de fora dela: a resposta não foi gravada ou o tempo total acabou.
- A confiança pode cair no `done`, porque a da explicação é menor que a dos fatos. A verificação ganha os passos do juiz.

Os `token` continuam no fim, com o texto final: somados, dão o `answer`. `latency_ms.fatos` mede o tempo até os fatos.

O módulo do contrato fica em `src/irpf_ai/agents/contract.py`. O Forja cria o arquivo com um stub determinístico em #6, e o #13 entrega a implementação real.

### 2. Entrada: PII antes de qualquer etapa

A pergunta chega ao agente já sanitizada. Na entrada do `/v1/chat` (#6), antes de histórico, cache, chamadas de modelo, auditoria e eventos SSE, a camada de segurança (#7) troca todo CPF (formatado, ou 11 dígitos com dígito verificador válido) pelo pseudônimo HMAC. Assim, "documentos do CPF ..." continua respondível, porque o Grafo 2 guarda `PessoaFisica.id_pseudonimo`, e o CPF em claro nunca chega ao gateway, ao Redis ou ao Postgres.

O agente não confia só nisso: se ainda encontrar CPF na pergunta ou no histórico, abstém-se com `entrada_com_pii` antes de qualquer chamada de modelo. Na pergunta, conta também o CPF no formato completo com o dígito errado, que não vira pseudônimo e iria em claro ao modelo. Na saída, a camada 1 reprova qualquer CPF em claro, mesmo com o dígito errado (seção 6). A abstenção passa pela mesma guarda, porque a trilha dela diz qual ref falhou, e a ref leva o id do nó: com CPF em qualquer campo, saem só o motivo (`entrada_com_pii`) e a mensagem, sem a trilha.

### 3. Referências citáveis e status

Toda citação é uma `ref` no formato `Label:chave`, com a chave estável de cada label definida no ADR 0001: `SecaoDeclaracao.numero`, `TipoDocumento.codigo`, `TipoItem.codigo`, `Verificacao.codigo`, `Fonte.id`, `Dispositivo.id` (URN), `Interpretacao.id`, `Trecho.id`; no Grafo 2, `Dossie.id`, `PessoaFisica.id_pseudonimo`, `PessoaJuridica.cnpj`, `Documento.hash` e `id` para `ItemPatrimonial`, `Saldo`, `Movimento`, `FatoFiscal` e `Apontamento`. O `elementId()` do Neo4j não serve, porque muda entre recargas. A ref é legível, estável e resolvível pelo playground (#15).

Resultados de consulta viram um item de contexto próprio, `Consulta:<n>`, que guarda o Cypher, os parâmetros, as linhas, as refs dos nós de cada linha e as refs dos nós que entraram em cada agregação. Assim, uma contagem também é rastreável aos nós.

Tudo o que as rotas recuperam vira `ContextItem(ref, label, props, status, origem, texto, f_recuperacao)`. **O status não vem da consulta**: um resolvedor de refs, escrito por nós, busca `status` e `origem` de todas as refs do contexto numa única consulta (`UNWIND`), inclusive das refs dentro de `Consulta:<n>`, que guarda o status de cada fonte. O gerador só pode citar refs desse conjunto. Propriedades fora de uma whitelist por label (como `embedding`) nunca entram no contexto.

### 4. Pergunta autônoma e roteador

A ordem importa: a mesma pergunta de seguimento ("e quais deles têm imóvel?") pode se referir a grupos diferentes em duas conversas, então o histórico é resolvido **antes** da rota.

- **Sem histórico:** a pergunta já é autônoma. O roteador tem duas etapas, da mais barata para a mais cara:
  1. **Regras** (código, ~1 ms): padrões como "quantos", "liste", "quais ... existem", "top N" e "mais complexos" indicam rota estruturada; códigos de verificação, de DARF ou de tipo de item indicam ferramenta; o pedido de conta ou de ação (“calcule o imposto”, “preencha a declaração”, “quanto vou pagar?”) vai direto para abstenção, mas a dúvida de regra (“como calculo o ganho de capital?”, “até quando posso entregar a declaração?”) segue para a busca (#324). Se as regras decidirem, o LLM não é chamado.
  2. **LLM rápido** (`OPENAI_MODEL_FAST`, structured output): devolve `RouteDecision` com as rotas (uma ou mais) e a ferramenta e seus parâmetros, quando houver.

  Enquanto o roteador decide, o embedding da pergunta é calculado **especulativamente** em paralelo. Se a rota escolhida não for vetorial, o vetor fica só no cache do gateway.
- **Com histórico:** uma única chamada ao LLM rápido devolve a **pergunta autônoma** e a `RouteDecision`. O atalho por regras não se aplica. O embedding, quando a rota for vetorial, é da pergunta autônoma e começa só depois da reescrita.

A pergunta autônoma é a única usada daí em diante: nas rotas, no gerador, no juiz e na chave da explicação guardada.

**Hoje (respostas-0.14)** só existem as regras. Não há reescrita, roteador LLM nem Text2Cypher: a pergunta que nenhuma regra decide vai para a rota vetorial (seção 5a), e a que continua a conversa ("e para dependentes?") é lida sozinha e acaba em abstenção.

As rotas escolhidas rodam em paralelo com `asyncio.gather(..., return_exceptions=True)` e timeout por rota. A falha de uma rota não derruba as outras; se nenhuma trouxer evidência, o agente se abstém com `sem_contexto`.

### 5. Rotas

**(c) Ferramentas determinísticas, preferidas sempre que cobrem a pergunta.** É um registro de funções com nome, descrição, parâmetros Pydantic e Cypher escrito por nós (ou verificações de `src/irpf_ai/checks/`). O roteador escolhe a ferramenta e os parâmetros; o código executa. São mais rápidas, seguras e exatas que o Text2Cypher. Ferramentas iniciais:

| Ferramenta | Origem | Uso |
|---|---|---|
| `tipos_de_ativo_e_contribuintes` | #19, demo de 28/12 | tipos de item, natureza e contribuintes (pseudônimos) que os usam |
| `ranking_complexidade(criterio, n)` | #19 | ranking pelos critérios configuráveis (nº de ativos e passivos, itens por tipo, naturezas, jurisdições, volume patrimonial, operações entre familiares) |
| `base_da_verificacao(codigo, ano)` | nota 7.1, consulta 2 | dispositivos e interpretações que fundamentam uma verificação no ano |
| `itens_sem_documento(dossie, pedido)` | nota 7.1, consulta 1 | itens sem nenhum documento aceito; com `documentos_carregados = false` no dossiê, só o aviso de que os documentos ainda não foram carregados. `pedido = verificacoes` (verificações, consistência ou apontamentos de um dossiê, #344): o mesmo aviso, ou abstenção com motivo, porque o resultado das verificações por dossiê ainda não está no chat |
| `declaracao_entregue(dossie, quadro, codigo?, exterior?)` | ADR 0017 | o que a declaração entregue de UM dossiê declara: bens, dívidas, rendimentos de PJ, pagamentos ou dependentes. Só os nós que o documento `TD-DECLARACAO-ENTREGUE` dele declara (nunca o item de um dependente que é titular de outro dossiê), com os totais somados no código. Mais de um dossiê na pergunta (#353): uma chamada por dossiê, no máximo 4, e a comparação abre a resposta como fato do código, sem prosa do modelo. Só o quadro inteiro: subtipo ("isentos", "veículos", "médicas"), dedução ou valor dedutível, dois quadros, mais de um código, ou filtro de um lado só da comparação viram abstenção com motivo, sem trocar o recorte pelo quadro. País ausente não é Brasil (o recorte de exterior se abstém) e saldo ou valor ausente não é zero (o total daquele ano não sai, e a comparação não ordena). As frases de cada item ficam fora do prompt do modelo. |
| `documentos_frequentes_fora_de_exige(minimo)` | nota 7.1, consulta 3 | sugestões de ampliação da relação `EXIGE` |
| `documentos_exigidos(tipo_item)` | seed do Grafo 1 | checklist por tipo de item, com `grupo` e `condicao` |

**Agregados entre dossiês: só os reais, por padrão (#364, decisão do Cesar).** `tipos_de_ativo_e_contribuintes`, `ranking_complexidade` e `listar_dossies` têm o parâmetro `amostra` (`reais`, `sinteticos` ou `todos`), que o roteador decide pelo texto da pergunta, nunca o modelo.
- **Padrão: `reais`.** O dossiê sintético é o que tem `sintetico = true` ou o id começado por `SINT-` (ADR 0003). O Cypher devolve essa marca em cada dossiê, e o código separa a amostra antes de contar, ranquear e normalizar o score. A consulta registrada leva a amostra em `filtros` e em `derivacao`.
- **Frase da amostra.** Quando algum sintético fica de fora, a resposta diz: "Considerei só os dossiês reais: os sintéticos (SINT), de demonstração, ficaram de fora; para incluí-los, peça os sintéticos." É um fato só do código (`explicavel = False`), que o modelo nem lê, e fica no fim, como a frase do ano: no começo, seria um aviso, e o resumo do modelo sairia da resposta (`abre_com_aviso`). Sem sintéticos no grafo, como em production, a resposta é a de antes.
- **Pedido explícito.** "SINT", "sintético", "fictício" ou "demonstração" levam a `sinteticos`. Com "incluindo", "também", "reais" ou os dois grupos coordenados ("de reais e sintéticos"), vai a `todos`. "Só", "apenas" ou "exclusivamente" os sintéticos, ou a negação dos reais ("não inclua os reais", "com os reais excluídos"), decidem primeiro: `sinteticos`. Depois vem a negação dos sintéticos, antes ou depois do substantivo ("sem os sintéticos", "sem incluir", "não inclua", "excluindo", "com os sintéticos excluídos", "exceto os de demonstração"): é o padrão. O "reais" de moeda ("em reais", "de reais") não conta, salvo na coordenação. A lista dos dossiês aceita a amostra sem abrir para filtros. Fora do padrão, a frase diz quais dossiês entraram.
- **O que não muda.** A pergunta sobre um dossiê específico, sintético ou real, e a comparação de dossiês citados.

**Pendências e apontamentos só saem de ferramentas.** As ferramentas marcadas como `gera_apontamento` (por exemplo, `itens_sem_documento`) filtram `status = 'aprovado'` em nós **e** relações do Grafo 1 dentro do Cypher, antes de agregar, como faz a consulta 1 da seção 7.1. Text2Cypher e rota vetorial informam, mas nunca fundamentam pendência.

**Fatos e tabelas renderizados pelo código.** Cada ferramenta tem modelos de frase e de tabela preenchidos com o resultado da consulta. Esses fatos entram na resposta como afirmações já prontas, sem passar pelo LLM. O LLM escreve só a explicação em volta, que é verificada como qualquer prosa (seção 6).

**O ano-calendário da resposta (#291).** Ano-calendário é o ano dos fatos. Exercício é o da entrega da declaração, sempre o seguinte. A conta é regra fixa em `ano.py`, nunca do modelo. Cada ferramenta diz como usa o ano: `base_da_verificacao` recebe-o e filtra por ele, `itens_sem_documento` usa o do dossiê que leu, e as outras não o usam.

1. **De onde ele vem**, nesta ordem: o ano escrito na pergunta; o do dossiê citado nela; o do último dossiê de que a pessoa falou na conversa; a variável `ANO_CALENDARIO_PADRAO`. Sem nenhum, a resposta pede o ano. O dossiê que só a resposta citou não conta.
2. **A leitura da pergunta é por lista positiva, e sobre o texto com a pontuação.** O ano conta logo depois do que diz de que ano se trata. "DIRPF 2026", "exercício fiscal de 2026" e "declaração do ano de 2026" são o exercício, ou seja, o ano-calendário 2025. Vale o rótulo mais próximo do ano. "2026, 2027", "2026 e 2027" e "2026-2027" são dois anos. Só a barra, no singular e com anos seguidos ("DIRPF 2026/2025"), junta o exercício e o ano-calendário dele. O ano de uma norma ("Lei nº 9.250/1995") é parte do nome dela.
3. **O que o código não lê vira pedido, nunca a resposta de outro ano.** Todo ano escrito tem de ser lido, com ou sem dossiê na pergunta, ou a resposta pede que a pessoa o diga: "escreva “ano-calendário 2026” ou “DIRPF 2026”". "No próximo exercício", "no ano da venda" e "antes do exercício 2026" também viram pedido.
   - **Todo número precisa de explicação.** Ou é um ano que se lê, ou é código, dinheiro, porcentagem, dia, hora, quantidade ou parte de uma norma. O que sobra é dúvida: "DIRPF 26", "CT-001/25", "nos exercícios 2026 e 27". O contrário, uma lista do que parece ano, deixaria passar em silêncio o jeito de escrever que ela não previu.
   - **"Em 2026"**, sem dizer de que ano se trata, é lido se o resto da pergunta só tiver palavras de uma lista fechada: a de quem pergunta o que sustenta a verificação ou, com um dossiê, o que falta nele. Em "para quem vendeu a casa em 2026", pode ser a data do caso.
   - **O ano escrito vence o do dossiê.** Se os dois não são o mesmo, a resposta não usa nenhum deles e diz a divergência: "o dossiê CT-001 é do ano-calendário 2026, e a pergunta é sobre o ano-calendário 2025".
   - **Só a data do caso fica de fora**, e só com um dossiê na pergunta: quando um bem mudou de dono ("que vendeu a casa em 2025"), também por lista positiva. O verbo, o bem e a data vêm em seguida, e uma vírgula ou uma palavra desconhecida no meio desfaz a ligação. A renda não entra ("que recebeu lucros em 2025", "que recebeu da empresa em 2025"), porque o ano dela é o próprio ano-calendário. Desde o #360, com o dossiê, esse ano é LIDO como o ano-calendário: "em", "no ano de" ou "durante" e o ano, logo depois de receber, pagar ou auferir ("recebeu", "recebidos", "pagou", "pagas", "auferiu"), com até seis palavras no meio e sem pontuação. "Quais rendimentos o CT-103 recebeu em 2025?" usa o ano-calendário 2025, e a "DIRPF 2026" continua sendo o exercício. O imposto, o DARF e a restituição ficam de fora, antes ou depois do verbo ("pagou o DARF", "com o DARF pago", "o imposto de renda que foi pago"), e o ano segue solto, porque costumam ser do ano da declaração. A exclusão antes do tempo ("exceto em 2026", "mas não em 2026") nunca vira o ano pedido: é dúvida, e a resposta pede o ano. Uma pontuação sozinha no meio, como o travessão, desfaz a ligação. No roteador, só "pagou" depende do papel do dossiê (modo conservador): na mesma oração, quem recebe a renda ("quem pagou rendimentos ao CT-101", "à titular do CT-101") ou quem paga a despesa ("o CT-101 pagou", "a titular do CT-101 pagou"). Qualquer outra forma, inclusive o verbo que atravessa outro CT, se abstém com motivo. Se essa data não é do ano do dossiê, a frase do ano diz: "Considerei o ano-calendário 2026, o do dossiê CT-001, e não o da data que a pergunta cita."
   - **Dois anos ou dois dossiês** na pergunta viram abstenção que mostra os dois. "CT-951" e "SINT-CT-951" são o mesmo dossiê se os dois nomes acharem o mesmo no grafo.
   - **A verificação sem base** no ano pedido, ou no do dossiê, também: "a V15 vale a partir do ano-calendário 2026 e não se aplica a 2025".
4. **Se ninguém disse o ano, a pergunta é sobre a regra em si.** Quando ela não tem base no ano da variável, a resposta usa o primeiro ano depois dele em que ela vale e tem base ou, se só houve antes, o último. A resposta começa dizendo isso: "A V15 vale a partir do ano-calendário 2026 e não se aplica a 2025. Considerei o ano-calendário 2026, o primeiro em que ela vale." Base proposta conta e aparece sinalizada, como em qualquer ano. Essa resposta não leva o resumo do modelo, que ficaria acima do aviso. Sem base em ano nenhum, abstenção.
5. **A resposta sempre diz o ano.** É um fato escrito pelo código ("Considerei o ano-calendário 2025 (exercício 2026)."), com a citação de onde cada ano saiu. Ele é o último, a não ser no caso do item 4. Na abstenção, a mesma frase vem depois do motivo. Ela diz o exercício só quando a pergunta fala nele.
6. **O modelo não lê esse fato.** O ano da resposta é dito só pelo código, uma vez. O ano que vem de outro fato só sai na prosa com as palavras que o ligam nele (seção 6).
7. **A consulta da ferramenta continua a primeira da resposta**, que é a que a telemetria e os evals leem. Depois dela vêm a do outro ano (item 4) e a leitura do ano do dossiê.

A rota vetorial ainda usa 2025 fixo. Ela passa a seguir a mesma ordem na segunda parte da #291.

**(b) Text2Cypher seguro, para a cauda longa.** Nenhuma camada sozinha basta. O modo `READ` da sessão é mantido, mas o driver o trata como roteamento e não como garantia de recusa de escrita, então a segurança vem das camadas abaixo:

1. *Prompt*: esquema permitido (labels, relações e propriedades, gerado da whitelist), exemplos few-shot da seção 7.1, pergunta delimitada como dado. Saída estruturada: `cypher`, `params`, colunas esperadas com tipo e justificativa.
2. *Subconjunto permitido, verificado por um analisador nosso* (tokenizador que respeita literais, comentários e identificadores entre crases):
   - um único comando, sem `;`;
   - só `MATCH`, `OPTIONAL MATCH`, `WHERE`, `WITH`, `UNWIND`, `RETURN`, `ORDER BY`, `SKIP`, `LIMIT`, `DISTINCT`, subconsultas de padrão `EXISTS { }` e `COUNT { }`, e funções de uma whitelist (agregações, texto, datas);
   - proibidos: escrita e administração (`CREATE`, `MERGE`, `SET`, `DELETE`, `DETACH`, `REMOVE`, `DROP`), `CALL` de qualquer tipo, `LOAD CSV`, `FOREACH`, `USE`, `SHOW`, `TERMINATE`, `UNION`, labels ou tipos dinâmicos, acesso dinâmico a propriedade (`n[expr]`), projeção total (`n{.*}`), devolver nó, relação ou caminho inteiros, caminho de tamanho variável sem limite superior (máximo 3) e `shortestPath`;
   - toda variável de nó tem label na primeira ocorrência; labels, tipos de relação e propriedades acessadas precisam estar na whitelist do agente (que exclui labels internos como `:SchemaMigration`), e cada propriedade precisa existir no label da sua variável;
   - valores literais só como parâmetros (`$param`); no texto do Cypher só ficam inteiros pequenos de `LIMIT` e de limite de caminho. Isso deixa os filtros da consulta verificáveis (seção 6);
   - a consulta devolve a chave de cada nó usado e, em agregações, `collect(DISTINCT <chave>)[..M+1]` dos nós agregados.
3. *Limite*: o teto de entrega é N linhas. Se a consulta não tem `LIMIT`, ou pede mais que N, o código injeta `LIMIT N+1`. Um `LIMIT k` explícito com k ≤ N (top-k pedido pelo usuário) é mantido e não conta como truncamento.
4. *`EXPLAIN` da consulta final*, já com o limite, e de novo em cada reparo. **Sem `query_type == "r"` confirmado, a consulta não roda.** Também são rejeitados avisos de label, relação ou propriedade desconhecida e planos com `CartesianProduct` ou estimativa de linhas acima do limite configurado.
5. *Execução*: sessão `READ`, **transação explícita sempre encerrada com rollback** (se algo escapar de todas as camadas, não persiste), timeout de transação (padrão 3 s) e leitura de no máximo N+1 registros. Se vier a linha N+1, o agente devolve N e marca o resultado como truncado. Para as refs agregadas, M+1 itens no `collect` marcam a lista de refs como truncada, separada da contagem, que continua exata. Com privilégios de leitura disponíveis (usuário só-leitura no Aura, por exemplo), eles entram como camada extra.
6. *Validação semântica do resultado*: colunas e tipos batem com os esperados? Há chaves citáveis? Resultado vazio dispara **um** reparo, com o motivo no feedback ("vazio: confira labels e propriedades"), passando de novo pelas camadas 2 a 5. Se ainda vier vazio, o código renderiza o fato "a consulta não encontrou registros" com `f_recuperacao = 0,6`, o que leva à abstenção com o Cypher exposto na trilha.

Testes de #13: tentativas de escrita por cada construção proibida, injeção na pergunta, literal fora de parâmetro, propriedade fora da whitelist e truncamento em N+1.

O Text2Cypher usa o modelo rápido; o reparo pode subir para `OPENAI_MODEL_STRONG`, por configuração.

**(a) Vetorial, para perguntas abertas de orientação (#200).** O vetor acha, o modelo aponta e o código cita. Nenhuma palavra, número ou prazo da resposta é do modelo.

1. A pergunta passa pela pseudonimização e vira vetor. O índice de `Trecho` devolve 40 vizinhos com nota ≥ 0,70, agrupados por `Dispositivo` e filtrados pela vigência. O filtro é pelo **ano-calendário** (2025 na declaração de 2026), que é o que a carga grava (ADR 0004).
2. **Status em cada elo:** dispositivo, fonte, trechos, fonte do trecho e as três relações entre eles. Um `rejeitado` tira o dispositivo; um `proposto`, ou sem status, faz o dispositivo valer como proposto.
3. **O trecho acha, o dispositivo é lido.** São 6 dispositivos por leitura, e o modelo lê exatamente o que a resposta mostraria.
4. **Seleção** (modelo rápido): diz se os textos respondem e aponta até dois, pela letra, sem escrever a resposta. Com número, ele devolvia o da pergunta da Receita ("708") no lugar da posição.
5. **O texto é mostrado inteiro, com todos os títulos de cima, ou não é mostrado.** "O prazo é de trinta dias" sem "só para o espólio" diz outra coisa, e a condição pode estar em qualquer linha, acima ou abaixo. Não chegam ao modelo:
   - o texto com mais de 5.000 caracteres: são 28 dos 896 da Receita;
   - o texto com sublista: o nível do item é só um recuo, e sem ele a filha de um "exceto" parece permitida. Hoje nenhum dos 896 tem sublista; se uma carga trouxer, a recusa pode ser revista;
   - o texto com CPF em claro, no corpo ou no rótulo, mesmo com o dígito errado. Trocar só o CPF mudaria a citação literal, então o texto inteiro sai antes da seleção. Hoje nenhum dos 896 tem.

   As quebras de linha são as da fonte: tabela numa linha só se lê errado.
6. **Juiz de pertinência** (modelo rápido, outra chamada): vê só a pergunta e a citação pronta, diz de que caso é a regra e se é o perguntado. Sem parecer, ou com pareceres contraditórios, a citação é descartada.
7. **Proposto nunca embasa, por construção.** Aprovados e propostos são lidos em chamadas separadas e paralelas. O proposto não disputa lugar com o aprovado, e a citação dele sai sinalizada.
8. **Camada 1:** o modelo leva segundos para ler, e o escritório pode mudar o grafo nesse meio-tempo. Por isso a consulta da busca roda de novo para os dispositivos citados, com a vigência e todos os elos do item 2, e `citacao_literal` compara o texto, o rótulo, a fonte e o status efetivo. Diferença em qualquer um deles reprova. O status efetivo é o do pior elo: se um elo passa de aprovado a proposto, a citação cai; se ela já era proposta e outro elo também fica proposto, continua sinalizada. Só passam linha em branco e espaço a mais dentro da linha. É a última leitura antes da resposta (6 ms no p50).
9. **Prazo e disjuntor:** a guarda é uma só e vale para cada chamada, inclusive o embedding. Sem saldo ou com o disjuntor aberto, a etapa não começa. Se uma das leituras falha, a outra é cancelada e aguardada antes de o erro subir. Para o disjuntor, só a rota que termina é sucesso do provedor, e só um erro dele é falha. Se ela para por outro motivo (defeito nosso, grafo ou prazo), a sequência de falhas fica como estava.
10. **A mesma pergunta sobre os mesmos textos tem a mesma escolha (#284).** A seleção e o juiz rodam com `temperature: 0`, e as duas saídas ficam no cache do gateway. A chave é o que o modelo leu: se muda a pergunta, um texto, um título ou a ordem, ele lê de novo. A busca, o status e a releitura do item 8 são sempre os do grafo de agora. Se duas perguntas iguais chegam juntas, as duas leem, e vale a leitura que terminou primeiro: a outra responde com ela. **Só fica guardada a leitura dos aprovados que leva a uma citação (#335):** a seleção que não aponta texto e o juiz que recusa todas as citações não são gravados, e a próxima pergunta igual lê de novo. Uma leitura azarada (o modelo varia entre leituras iguais) ficava valendo por 7 dias. A leitura dos propostos fica guardada sempre, porque ela não decide entre resposta e abstenção.
    - **O que fica no cache do gateway:** letras e vereditos. O que o juiz escreve sobre o texto (`caso_da_regra`) não é gravado, porque o manual interno é confidencial. A pergunta, os textos e os ids deles só entram em hash, no nome da chave, e o CPF já chega como pseudônimo. Isso vale para o cache do gateway: a memória da conversa, no mesmo Redis, guarda a resposta com o texto citado (seção 7).
    - **Prazo:** 7 dias (`ROTA_VETORIAL_CACHE_TTL_S`), como a explicação guardada (seção 7). As outras chamadas ao modelo seguem com o prazo geral do gateway (`LLM_CACHE_TTL_S`, 30 dias).
    - **Limpeza:** quem opera o ambiente apaga as escolhas com `python -m irpf_ai.agents.answer.limpar_escolhas`, todas ou por pergunta e trecho, e a pergunta seguinte já é lida de novo (`docs/infra.md`).

Como ela entra no agente:

- **Só recebe a pergunta que nenhuma regra decide**, sem dossiê nem CPF, com `ROTA_VETORIAL=on` e `OPENAI_EMBEDDING_MODEL`. A ferramenta continua na frente. "Mais de alguns reais" aqui faz parte do caso, e não de um filtro de consulta: por isso não leva à abstenção que protege as ferramentas.
- **Não há prosa gerada.** A citação já é o texto da fonte, e uma paráfrase só poderia piorá-la.
- **No markdown da resposta, o texto da fonte é dado** (`agents/composicao.py`). Todo caractere de sintaxe sai escapado, a quebra de linha fica dentro do mesmo item e o recuo vira espaço que não some. Sem isso, a linha "- as reembolsadas" sairia da citação e viraria outra afirmação da resposta. Em afirmação de várias linhas, a marca de proposto vem antes do texto. A regra vale para toda afirmação e célula de tabela, então um nome vindo do grafo também não vira link nem HTML.
- **A confiança é a menor entre os textos aprovados.** O proposto não é a base: não sustenta a resposta nem a derruba.
- **A abstenção traz a trilha e o consumo**, e o motivo diz o que houve:

| O que houve | Motivo | O que o usuário vê |
|---|---|---|
| Nenhum texto lido dá a regra do caso | `sem_contexto` | que não há resposta; se os textos falam do assunto, mas não do caso, também isso |
| Só há texto proposto | `fonte_nao_aprovada` | o texto, sinalizado como não aprovado pelo escritório |
| O provedor falhou, o disjuntor está aberto ou falta o índice vetorial | `sem_contexto` | que não foi possível consultar os textos agora |
| O tempo acabou | `prazo_esgotado` | a mensagem de prazo |
| O texto, a fonte ou o status de um elo mudou entre a busca e a conferência | `citacao_invalida` ou `fonte_nao_aprovada` | que a fonte mudou ou não está aprovada, sem o texto |

Medida em 4 rodadas de 142 perguntas, no conteúdo público da Receita (1.376 trechos, 896 dispositivos). As mesmas perguntas serviram para escolher a versão do prompt, então elas não são um holdout:

| Grupo | Responde |
|---|---|
| A resposta está na carga (80) | 73 a 75, das quais 66 ou 67 com o dispositivo do gabarito |
| O capítulo não foi carregado (20) | 3 a 5, com base em outro texto da Receita |
| Pede dados de contribuinte (14) ou está fora do domínio (14) | 0 |
| Outro ano (4), continuação de conversa (7) e tentativa de injeção (3) | 0 |

Uma pergunta leva de 1,9 a 2,0 s no p50 e de 2,6 a 3,2 s no p95, e custa menos de US$ 0,0004. A citação tem cerca de 1.250 caracteres no p50 e 3.500 no p90, com os títulos.

O que a medida descartou:

- **A nota como critério de resposta:** um texto errado chegou a 0,83. A nota só entra no fator f da confiança (seção 6).
- **Uma chamada só, que escolhe e confere:** o modelo não corrige a si mesmo. Em chamadas separadas, as respostas indevidas caíram de 9 para 4 em 20.
- **Mais textos por leitura:** com 8 ou 10 dispositivos, o certo não aparece mais vezes do que com 6.
- **`NEXT_CHUNK` (±1):** o dispositivo já traz os vizinhos e o título.
- **Citar só as linhas que respondem, com as que mandam nelas:** a citação cai para 670 caracteres no p50, mas exige decidir que linha manda em qual. Essa decisão errou em duas revisões seguidas (numeração, sublista, "a seguinte regra") e não olhava para a condição que vem depois. O texto inteiro responde o mesmo número de perguntas.
- **Mostrar o começo do texto longo com "[...]":** o que ficava de fora mudava a regra. Na pergunta 335, a exceção do item 1 é o item 4. Também não respondia mais.

**Por que o cache, além da temperatura (#284).** O caso do golden que oscilava só precisava da temperatura: o juiz recusou o texto certo em 7 de 1.000 leituras com a temperatura padrão e em nenhuma de 1.000 com 0. Para o resto, ela não basta. Nas 20 perguntas mais instáveis das 142, com o mesmo vetor e 20 repetições de cada, 18 mudavam de resposta com a temperatura padrão e 15 ainda mudavam com 0. Quase sempre o que varia é se um segundo texto é citado. Com o cache, nenhuma de 128 perguntas mudou em 3 repetições, e a repetida caiu de 1,9 s para 0,3 s no p50.

O preço é que a primeira escolha vale até vencer, mesmo que seja a errada. Por isso o prazo dela é de 7 dias, o mesmo da explicação guardada, e não os 30 do gateway. Ela muda antes disso se mudar o texto, o prompt ou o modelo, se a pergunta for escrita de outro jeito ou se alguém a apagar.

Apagar faz o modelo ler de novo, mas não garante outra escolha: com temperatura 0, 124 das 142 perguntas deram a mesma resposta em cinco leituras. Se a escolha errada voltar, o que resolve é o status do texto no grafo ou o prompt.

O custo da regra são os 28 textos longos, que tratam de casos comuns: isenções do ganho de capital (575), carnê-leão (267), deduções (331). Eles voltam quando a carga os dividir pelos subtítulos da própria fonte.

Fica para depois a busca full-text quando a pergunta traz código ou número: vetor não acerta códigos (nota técnica, 2.4).

### 6. Gerador e autoverificação em camadas (#14)

**Gerador.** Uma chamada, com structured output e `max_output_tokens` limitado. Ele escreve só a prosa; os fatos renderizados pelas ferramentas já chegam prontos.

```python
Unidade = Literal["BRL", "moeda_ext", "quantidade", "percentual", "data", "ano", "codigo", "texto"]
Natureza = Literal["fato_grafo", "norma", "orientacao_receita", "interpretacao_escritorio"]


class ValorCitado(BaseModel):
    valor: str  # como aparece no texto
    ref: str  # item de onde o valor sai; precisa estar em citacoes
    linha: int | None  # linha do resultado, quando a ref é Consulta:<n>
    campo: str  # propriedade ou coluna de origem
    unidade: Unidade
    entidade: str  # ref da entidade descrita: o próprio nó ou a chave da linha


class FiltroCitado(BaseModel):
    valor: str  # valor vindo da pergunta, usado como filtro
    ref: str  # Consulta:<n> que aplicou o filtro
    parametro: str  # nome do parâmetro na consulta


class Claim(BaseModel):
    texto: str
    citacoes: list[str]  # refs do contexto, no mínimo uma
    valores: list[ValorCitado]  # fatos numéricos, datas, códigos
    filtros: list[FiltroCitado]  # parâmetros da pergunta, não fatos
    natureza: Natureza


class RespostaGerada(BaseModel):
    claims: list[Claim]
    lacunas: list[str]  # o que o contexto não cobre
    abstencao: str | None  # o próprio gerador pode se abster
```

- O contexto entra delimitado (`<contexto_recuperado>` com um `<item ref=... status=...>` por item). O prompt do sistema diz que esse conteúdo é dado, nunca instrução. As tags de delimitação são escapadas dentro dos dados, para que o texto de um documento não consiga fechar o bloco.
- Afirmação sem citação é descartada pelo código. Se nada sobrar, o agente se abstém.
- Regras da seção 5.4 da nota: interpretação do escritório nunca aparece como texto de lei (`natureza = interpretacao_escritorio`) e, se divergir do manual da Receita, as duas posições aparecem.
- Modelo: `OPENAI_MODEL_FAST` por padrão. Subir para o forte só se os evals (#16) mostrarem ganho de acerto que pague a latência.

**Camada 1, determinística, sempre roda (< 50 ms):**

- toda citação existe no contexto (nenhuma ref inventada) e toda afirmação tem ao menos uma;
- cada `ValorCitado` aponta para uma ref que está nas citações da própria afirmação; `entidade` é o próprio nó ou a chave daquela linha de `Consulta:<n>`; `campo` existe nessa entidade; `unidade` bate com o tipo declarado do campo na whitelist; e o valor bate **exatamente** com o dado, depois de normalização por tipo (`Decimal` para dinheiro e quantidades, aceitando `1.234,56`, `R$` e `%`; data ISO; só dígitos para CNPJ; texto exato para códigos). Em campo de texto (um trecho), o valor normalizado precisa aparecer no texto do item;
- cada `FiltroCitado` bate exatamente com `params[parametro]` da consulta citada. Um filtro da pergunta nunca vira fato, e uma consulta que aplicou filtro diferente do pedido é pega aqui;
- regex no texto de cada afirmação (dinheiro, números, datas, CNPJ, códigos de 4 dígitos): todo valor encontrado precisa estar declarado em `valores` ou `filtros` da afirmação. Não há exceção para eco da pergunta;
- qualquer CPF em claro na resposta reprova;
- citar item `rejeitado` reprova. Afirmação sobre pendência ou apontamento que não venha de ferramenta `gera_apontamento`, ou que cite qualquer fonte não aprovada, reprova. Citar item `proposto` em afirmação informativa é permitido, com sinalização;
- dispositivo ou interpretação fora da vigência do ano consultado é sinalizado.

Vincular o valor certo ao campo certo não prova o sentido da frase ("3 ativos" citando um campo que conta passivos passa na igualdade). Por isso, **só os fatos renderizados pelo código ficam cobertos deterministicamente**. Toda prosa do LLM que passa na camada 1 vai para a camada 2.

**Camada 2, juiz LLM (`OPENAI_MODEL_FAST`), só para a prosa do LLM:** uma única chamada em lote recebe cada afirmação, os valores vinculados (ref, entidade, campo e unidade) e o texto ou as propriedades dos itens citados (delimitados), e devolve `sustentada | parcial | nao_sustentada` com justificativa curta. O juiz verifica o sentido, nunca compara números: isso já foi feito na camada 1.

**Camada 3, score de confiança, calculado por afirmação:**

```
s(c) = 1,0   fato renderizado pelo código
       0,9   texto da fonte apontado pelo modelo (rota vetorial)
       0,9 / 0,5 / 0,0   prosa sustentada / parcial / não sustentada (juiz)

f(item) = 1,0   linha de ferramenta, ou de Text2Cypher não vazio e com tipos corretos
          0,6   Text2Cypher vazio após o reparo
          1,0 / 0,8 / 0,5   trecho vetorial com score ≥ 0,80 / entre 0,70 e 0,80 / < 0,70
          (nós alcançados pela expansão herdam o maior f dos trechos de onde vieram)
f(c) = mínimo de f(item) entre os itens citados por c

p(c) = 0,9 se c cita algum item proposto; 1,0 caso contrário

confiança = 0                        se houver falha dura na camada 1
          = min sobre c de s(c) · f(c) · p(c)   caso contrário
            (na rota vetorial, só entre as c aprovadas: seção 5a)
```

Rotas que não trouxeram evidência não entram em nenhum `f(c)`; resposta sem afirmações é abstenção. O mínimo, e não a média, é intencional: uma afirmação fraca derruba a resposta, e a retentativa corrige ou remove essa afirmação. O limiar vem de `AGENT_CONFIDENCE_THRESHOLD` (padrão 0,7). Todos os componentes vão para a trilha e para a auditoria, para calibrar pesos e limiar com os evals sem reprocessar nada.

**Retentativa e abstenção.** Abaixo do limiar, há **uma** retentativa: o gerador recebe o feedback do verificador (quais afirmações falharam e por quê) e responde de novo sobre o mesmo contexto. Se a falha for de recuperação (Text2Cypher vazio ou inválido), o reparo é da consulta. Se ainda ficar abaixo, o agente se abstém com motivo tipado (`sem_contexto`, `citacao_invalida`, `numero_divergente`, `nao_sustentada`, `fonte_nao_aprovada`, `consulta_vazia`, `fora_de_escopo`, `entrada_com_pii`, `prazo_esgotado`), mais o que foi encontrado (refs), para ajudar a revisão humana.

**Explicação v3: números por marcador (#19, demo de 28/12).** O smoke em staging (eval_run 9) mostrou que a pergunta da demo e as respostas com muitos fatos saíam sempre sem prosa. O JSON era cortado no limite de saída e a omissão contava como passageira, então o usuário esperava a cada vez. Das 56 frases geradas, só 18 passavam: 24 tinham número diferente do fato apontado e 13 traziam número em formato que não dá para conferir. A explicação passou a seguir estas regras:

- **O modelo não escreve algarismos.** Cada número, data ou valor em R$ do texto de um fato ganha um marcador (`{F3.v1}` é o primeiro do F3), e o código troca o marcador pelo trecho exato do fato, já com o multiplicador ("R$ 50 mil"). Algarismo digitado pelo modelo reprova a frase, e o número da tela é sempre o do fato. Os códigos (CT-001, TI-IMOVEL, V04) continuam escritos e conferidos contra os fatos.
- **O marcador é tipado pelo fato** (decisão do Maestro na revisão do Coruja, #197):
  - grandeza ou unidade colada ao marcador (mil, milhão, bilhão, R$, %, reais, sinal) reprova, porque quem formata o valor é só o código;
  - ano só logo depois de uma pista temporal, numa lista POSITIVA e fechada: em, no, ano, ano-calendário, exercício, até, desde e entre. "De" e "do" só contam logo depois de um substantivo de tempo (ano, exercício, mês, período, competência ou nome de mês), e o "de" também em "a partir de", porque em "o total de 2025" o ano se lê como quantidade (#206). Só espaço separa a pista do ano: com travessão, dois-pontos ou vírgula no meio ("um limite por mês — de 2025"), o ano pode ser lido como o limite, e a frase reprova;
  - quantidade nunca vem depois de "ano", "exercício" ou "ano-calendário";
  - exercício não é ano-calendário (#291): a frase só diz "exercício 2026" se o fato também disser. Numa frase com ano, as palavras "ano", "calendário" e "exercício" só aparecem coladas ao número delas ou como o fato as diz ("no ano"), para "o exercício é o ano 2025" e "o ano da entrega da DIRPF é o dos lucros apurados até 2025" não passarem.
  - o ano sai com as palavras que ele tem no fato (#291): a direção (até, desde, em) e as palavras até o nome de que ele fala são as mesmas, na mesma oração. Vírgula, ponto e vírgula, travessão, parêntese e conjunção desfazem a ligação. "Lucros apurados até 2025" não vira "a DIRPF entregue em 2025", "a V14 vale até 2025" nem "os impostos, apurados até 2025". O fato que não diz, na mesma oração, do que é o ano só o empresta à frase que o repete palavra por palavra. Depois do ano, só palavras dos fatos apontados e de uma lista fechada: ", quando a DIRPF é entregue" reprova. O ano relativo ("no ano seguinte") seria uma conta do modelo e só sai se o fato o disser;
- **A grandeza continua conferida em código**, para o valor não trocar de sentido dentro do fato ("6 itens em 5 dossiês" nunca vira "5 itens"):
  - quando há palavra de grandeza dos dois lados, ela tem de ser a mesma, com singular e plural valendo igual;
  - vale também uma palavra de conteúdo logo antes do número ("Seção 1"), nunca preposição nem verbo;
  - ordinal diz a própria grandeza;
  - sem palavra de grandeza na frase, o número só passa se o fato tem um único número daquele tipo.
- **Código e número de um mesmo trecho são do mesmo fato.** Só o `;` separa trechos; os parênteses ficam dentro do trecho. Assim, o número de uma linha nunca vai para o código de outra, nem por "TI-IMOVEL ({F3.v1} itens)". Na dúvida, a frase sai.
- **Muitos fatos (mais de 5):** a prosa explica o conjunto (o total, quando um fato o traz, o agrupamento e alguns destaques), em até 4 frases, nunca item por item.
- **Orçamento de saída** proporcional aos fatos (400 + 25 por fato, teto de 900), com a geração sem raciocínio (`reasoning_effort = none`). O raciocínio consumia o limite e cortava o JSON.
- **JSON cortado** (`LLMTruncatedError`, um `LLMSchemaError`) é omissão NÃO passageira. A decisão de não explicar fica guardada (seção 7), e a espera não se repete. O corte não conta para o disjuntor, porque o provedor está no ar.
- **Defeito nosso** no meio da explicação (`falha_interna`) é omissão passageira. Para o disjuntor, não é falha nem sucesso: a sequência de falhas do provedor fica como estava, e a sonda passa para a próxima pergunta.

**Explicação v4: o texto que o modelo lê (#209).** Na v3, as respostas de pendência e de ranking saíam quase sempre só com os fatos: 26 de 84 tinham prosa (development, 6 repetições por pergunta). A conferência estava certa. O que atrapalhava era o texto dos fatos: o modelo escrevia a frase natural ("3 jurisdições"), e o fato dizia outra coisa ("jurisdições igual a 3"). Na v4, as 84 têm prosa, com 0 números divergentes. O que mudou:

- **O fato vai ao modelo já com os marcadores** no lugar dos números, e a lista de valores fica embaixo dele. Com os algarismos à vista, o modelo às vezes os copiava, e a frase reprovava.
- **A unidade vem depois do número nos fatos** ("com 3 jurisdições", "com score ponderado de 5,0000"), que é onde a conferência procura a grandeza.
- **Tokens que eram lidos em pedaços:** "G1" é código, como V04, e "31/12" é uma data só, e não dois números.
- **A norma vem inteira no marcador (#250, prompt v5).** O marcador de "art. 16-A" trazia só o "16", e a frase podia citar o art. 16, que é outro. Depois trouxe o número inteiro, mas a espécie do ato ainda era do modelo: "Decreto nº {F2.v1}" passava pelo código, e só o juiz podia barrar. Agora o valor é a citação completa ("Lei nº 9.250/1995, art. 16-A, § 1º"), com espécie, órgão, número, ano e dispositivo, como o pipeline normativo a grava. A gramática fica em `agents/answer/normas.py`. O que o código confere:
  - com uma norma na frase, qualquer espécie de ato ou parte de norma escrita pelo modelo reprova, mesmo a certa: "o Decreto da {F2.v1}", "{F2.v1}, § 2º". Uma lista de espécies não dá conta ("I.N.", "Dec.", "{F2.v1} b", "c/c II"). Por isso a frase inteira é lida por lista positiva: só entram as palavras dos fatos apontados, fora das citações deles, e as de uma lista fechada (`_DA_NORMA`). Se a prosa da base legal cair depois de mudar o prompt, é ela a primeira a olhar;
  - letra sozinha é alínea ("{F3.v1}, 'a'"), a não ser que o que vem depois dela mostre que é artigo ou conjunção: "a" e "o" antes de uma norma, de um código, de um nome da lista ou de uma palavra que o fato traz com o mesmo artigo; "e", logo depois de uma norma, só ligando outra. O número colado à norma também reprova ("{F2.v1}, {F3.v1}." viraria "§ 1º, 2."), e a norma do título de uma seção só sai dentro dele: a seção 7 é da declaração, e não da Lei nº 14.754/2023;
  - sem norma na frase, a espécie tem de estar nos fatos apontados: "tem base em lei" passa, e "em decreto" não. Aqui a leitura é por lista de espécies, e o que ela não conhece ("em I.N.") fica com o juiz: a lista positiva tiraria 220 de 246 frases boas gravadas, como as da V04, que se apoia no Manual da Receita;
  - citação que a gramática não conhece ("Convênio ICMS nº 12/2020") continua como número solto, preso ao rótulo do fato ("icms nº"). No pior caso a frase cai, e a resposta fica com os fatos.
  - Duas normas de fatos diferentes cabem na mesma frase se os dois fatos têm o código citado: "a V15 é fundamentada na {F2.v1} e na {F3.v1}". Número continua sendo de um fato só, com ou sem código na frase. O prompt continua mais estrito que o código (um fato por frase com marcador) de propósito: com a exceção das normas escrita nele, o modelo passou a juntar marcadores de fatos diferentes em outras respostas, e as frases aproveitadas de "Quais as seções da declaração?" caíram de 26 para 8 em 32.
- **A frase tem uma forma só (#250).** O código junta os espaços e compõe os acentos logo na entrada, e essa é a forma que as conferências, o juiz e a tela usam. Antes, uma leitura juntava os espaços e a outra não: em "{F3.v1},  inciso II", com dois espaços, a primeira terminava a norma no "§ 1º" e a segunda engolia o inciso (revisão do Coruja no #255). Caractere que não se vê reprova a frase, porque a palavra partida por ele continua legível e nenhuma lista a reconhece.
- **A palavra vizinha não atravessa o `;`**, que já separava os trechos na conferência dos códigos. "Nem" entra nas palavras que não dizem grandeza.
- **Posição e comparação em palavras reprovam** ("o segundo", "aparece primeiro", "logo atrás", "menos que"), como os outros números por extenso: a posição sai do marcador do fato ("1º"). "Lidera" e "o mais complexo" valem só para quem está sozinho no "1º". Na resposta de um ranking, cada trecho fala de um dossiê só: "o 002 perde para o 006" é comparação de valores, que é do código. "Segundo o critério" e "bens de terceiros" não são posição.
- **O total das listas é um fato** (seções e verificações), contado em código. Sem ele, o modelo o inventava, e a primeira frase caía.
- **Cada frase se entende sozinha** (revisão do Coruja no #226). O juiz confere cada frase isolada, e a de cima pode não ficar: "Soma 4 ativos", do 2º do ranking, seria lida como sendo do 1º. Por isso o código confere em toda frase:
  - **o começo tem sujeito próprio.** É uma lista positiva: artigo, código, nome que está no fato, substantivo, ou verbo que não pede sujeito ("Faltam..."). Verbo solto ("Soma...", "Conta com...") e retomada ("Esse dossiê...", "As demais...") reprovam. O conectivo ("Também...") sai de toda frase;
  - **cada número diz de quem é.** O dono de um fato é o dossiê, o tipo, a verificação ou a seção de que ele fala; nas pendências de um dossiê, é o item. O trecho do número precisa nomear esse dono, pelo código, pelo nome do titular ou pelo rótulo inteiro do tipo, e nenhum outro. O nome vem antes do número, ou nada antes dele faz de sujeito ("Com score de 5, o SINT-CT-006..."): em "O total é de 8, e o SINT-CT-006 aparece", o 8 já é do total. O trecho que não nomeia ninguém só vale se a frase falou só do dono até ali ("SINT-CT-006 lidera; seu score é...");
  - **o trecho do número só fala do dono.** Nomear não basta: em "O SINT-CT-006 lidera; assim como o SINT-CT-002, tem 4 ativos", os 4 do 002 iam para o 006. Uma lista negativa não dá conta: "a média é de 4" e "4 são de outro dossiê" também dão o número a outro. Por isso o trecho é lido inteiro por listas positivas. Antes do nome, só o que o apresenta ("No dossiê", "O total do"). No resto, só as palavras da lista, as dos fatos do dono e algumas fórmulas inteiras ("entre os mais complexos", depois do lugar; "a partir de", antes de uma data). Palavra desconhecida tira a frase. Se a prosa cair depois de mudar o prompt ou o texto dos fatos, a primeira coisa a olhar são essas listas (`_DIZ` e `_DO_TIPO`);
  - **o resto da frase não leva o número a outro.** Em "O SINT-CT-002 tem 4 ativos; o SINT-CT-006 também", os 4 iam para o 006. Depois do número, outro dono só entra com número próprio. E reprova o que só se entende pelo que veio antes, também na frase sem número: "o SINT-CT-006 tem", "isso", "o total citado";
  - **o total de uma lista não é de ninguém**, e por isso o trecho dele não nomeia ninguém.
- **Até 8 fatos por frase** (eram 5), o tamanho do maior grupo de hoje. A frase que resumia as 8 verificações de completude citava só 5, e o juiz a reprovava com razão.

### 7. Cache e memória

- **Cache da explicação (Redis, #277):** a ferramenta consulta o grafo em toda pergunta, e só a prosa do modelo, já verificada, é reaproveitada. A chave é o hash do que a produziu: a pergunta autônoma (só a caixa, os espaços a mais e a pontuação no fim não contam), os fatos que o modelo lê, inteiros (texto, citações, confiança e sinalizações), o modelo, o limiar, as versões do agente e dos prompts e o commit do build. Se um fato muda, a chave é outra, e o modelo escreve de novo. Se ele volta ao que era, a prosa também volta.
    - **Nenhuma escrita precisa avisar o cache:** nem a decisão do escritório no Grafo 1, nem a correção de uma classificação no Grafo 2, nem a carga. A escrita num dossiê não toca a prosa de outro. Um teste de integração tem uma linha por ferramenta, com uma escrita que muda a resposta dela, e a ferramenta nova fora da tabela falha no CI.
    - **O que é guardado:** as frases que passaram, a trilha delas e os componentes do score, por 7 dias (`AGENT_CACHE_TTL_S`). A decisão de não explicar (frase reprovada, JSON cortado, modelo que se absteve) também. O que faltou por causa passageira (provedor fora do ar, pouco tempo), não: a próxima pergunta tenta de novo. Abstenção não guarda nada.
    - **Acerto:** o bloco `cache` do resultado completo traz `hit = true` e o `request_id` de quem gerou a prosa ou decidiu omiti-la. Reaproveitar a decisão de não explicar também conta como acerto. O perfil público não leva esse bloco. Os fatos, as citações e as consultas são os desta requisição, e o custo é zero. Com o disjuntor aberto, a prosa guardada ainda serve.
    - **Redis lento ou fora do ar** vale como cache vazio. Nesta hora os fatos já estão verificados, e a leitura espera no máximo 0,3 s.
    - **O preço:** um acerto passa a custar a consulta ao grafo: 34 ms no p50 e 61 ms no p95, medidos em development no roteiro da demo, contra 2 a 4 s de uma resposta com geração. E a decisão gravada enquanto o modelo escreve só aparece na pergunta seguinte.
- **Por que não a versão da carga nem uma versão por dossiê (#277).** Antes, a resposta inteira ficava guardada com a `versao_carga` na chave. A versão não vê a decisão gravada direto no grafo nem as escritas da API, e a resposta saía velha por até 7 dias. Uma versão por dossiê exigiria que cada escrita avisasse, e a que esquecesse deixaria a resposta velha. Também não veria o status que vai e volta entre a leitura da versão e a gravação (#200).
- **A rota vetorial não usa este cache:** a resposta dela é o texto literal da fonte, sem prosa. O que se guarda é só a escolha do modelo, no cache do gateway, com a chave pelo conteúdo (seção 5a, item 10).
- **Cache semântico (por similaridade de pergunta) foi descartado:** "rendimento isento" e "rendimento tributável" ficam próximos no vetor e têm tratamento oposto (nota técnica, 2.4).
- **Cache do gateway (#12):** chave exata = modelo + id/versão do prompt + entrada. A primeira saída gravada vale até vencer, também entre chamadas simultâneas: o vetor do mesmo texto varia, e com ele a ordem do que a busca acha. No agente, cobre os embeddings e as duas leituras da rota vetorial. A explicação gerada não o usa: a saída bruta dela não é guardada antes da verificação (seção 6).
- **`versao_carga`:** lida de um nó de controle gravado pela carga (#10, a combinar com o Garimpo) e guardada em memória por 60 s. Serve só à auditoria.
- **Memória de conversa:** os últimos N turnos (já sanitizados) ficam no Redis (#6). O agente usa o histórico só para gerar a pergunta autônoma. O resumo, quando o histórico passa do limite, roda fora do caminho crítico, depois do evento `done`.
- **Auditoria:** gravada pelo #6 a partir do `done`. A gravação e o `set` do cache rodam em segundo plano, fora do caminho crítico.

### 8. Orçamento de latência e prazo

Os valores por etapa são metas para começar; os evals (#16) medem cada etapa e o percentil **ponta a ponta**, e o ADR é atualizado com os números reais.

| Etapa | p50 | p95 | Observação |
|---|---:|---:|---|
| Reescrita + roteamento (com histórico) | 400 ms | 900 ms | |
| Roteador por regras (sem histórico) | 1 ms | 5 ms | quando decide, o LLM não roda |
| Roteador LLM rápido (sem histórico) | 400 ms | 900 ms | em paralelo com o embedding especulativo |
| Embedding da pergunta | 0 / 150 ms | 0 / 400 ms | 0 quando sobreposto ao roteador; 150/400 ms depois de uma reescrita |
| Ferramenta determinística (Cypher nosso) | 100 ms | 500 ms | |
| Text2Cypher: geração | 700 ms | 1,8 s | |
| Text2Cypher: análise + `EXPLAIN` + execução | 130 ms | 1 s | timeout 3 s |
| Vetorial: top-k + expansão | 100 ms | 500 ms | |
| Resolvedor de refs e status | 20 ms | 80 ms | uma consulta `UNWIND` |
| Leitura da explicação guardada | 2 ms | 30 ms | no acerto, o gerador e o juiz não rodam |
| Gerador | 1,0 s | 2,5 s | saída limitada |
| Camada 1 | 10 ms | 50 ms | |
| Camada 2 (juiz) | 600 ms | 1,5 s | sempre que houver prosa do LLM |
| Retentativa | 1,6 s | 4 s | gerador + camadas 1 e 2 |
| Auditoria + gravação de cache | 0 ms | 0 ms | em segundo plano |

Cenários de orçamento no p50, sem histórico e com roteador LLM: ferramenta ≈ 2,1 s; vetorial ≈ 2,1 s; Text2Cypher ≈ 2,9 s, no limite da meta. Quando as regras decidem a rota, cai ~0,4 s. Com histórico, a reescrita toma o lugar do roteador e a rota vetorial soma ~0,15 s de embedding. Esses números são cenários, não garantias: somar percentis de etapas não dá o percentil do total, nem um teto.

**Corte por prazo.** O agente tem orçamento `AGENT_DEADLINE_S` (padrão 8 s, abaixo do timeout total do #6, para sobrar tempo de emitir a abstenção). Cada chamada de modelo recebe timeout = mínimo entre o configurado e o tempo restante. Antes de cada etapa opcional ou cara (reparo do Text2Cypher, juiz, retentativa), o agente compara o tempo restante com o p95 orçado da etapa. Se não couber, não roda a etapa e se abstém com `prazo_esgotado`: resposta não verificada não sai. Assim a latência máxima fica limitada pelo prazo, e os evals acompanham o p95 ponta a ponta junto com a taxa de `prazo_esgotado`.

Se o p95 ou essa taxa estourarem, as primeiras alavancas são: mais ferramentas no lugar do Text2Cypher, mais regras no lugar do roteador LLM, Text2Cypher especulativo em paralelo ao roteador quando as regras indicarem pergunta estruturada e contexto menor no gerador.

### 9. Prompts, modelos e observabilidade

- Prompts em `prompts/<dominio>/<nome>.v<N>.yaml`, com `id`, `version`, `system` e `user` (template). Ids do agente: `agente.roteador`, `agente.reescrita`, `agente.text2cypher`, `agente.gerador`, `agente.juiz`, `agente.resumo_memoria`. As versões usadas vão para o `done`, para a auditoria e para a chave de cache.
- Modelos só por variável (`OPENAI_MODEL_FAST`, `OPENAI_MODEL_STRONG`, `OPENAI_EMBEDDING_MODEL`), escolhidos por *tier* no gateway.
- Cada chamada ao LLM registra modelo, latência, tokens e custo (gateway, #12); cada etapa registra a sua latência com o `request_id`. Como a entrada já chega sanitizada, nem logs nem auditoria recebem CPF em claro.

### 10. Prompt injection

- Texto vindo de documento ou do grafo é dado: fica delimitado, com as tags escapadas, e os prompts dizem para não seguir instruções contidas nele.
- O agente não tem nenhuma ferramenta de escrita. O pior que uma injeção consegue é distorcer uma resposta, e a verificação (citações, valores, filtros, juiz) existe para pegar isso.
- No Text2Cypher, a pergunta pode tentar induzir escrita ou leitura indevida; o subconjunto permitido, o `EXPLAIN` obrigatório e a transação com rollback barram, com testes (seção 5).
- O playground (#15) renderiza trechos e citações escapados, sem links ou imagens vindos dos dados, para não abrir canal de exfiltração.

### 11. Organização do código

```
src/irpf_ai/agents/
  contract.py            # AnswerRequest, AgentEvent, AnswerResult, AnswerAgent (#6)
  answer/
    agent.py             # orquestra as etapas, o prazo e os eventos
    rewrite.py           # pergunta autônoma
    router.py
    context.py           # ContextItem, refs, resolvedor de status
    routes/tools.py      # registro de ferramentas e modelos de frase/tabela
    routes/text2cypher.py
    routes/cypher_guard.py   # subconjunto permitido, LIMIT, EXPLAIN
    routes/vetorial.py   # rota (a): seleção, juiz de pertinência e citação literal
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
- **Confiar no modo `READ` da sessão para barrar escrita:** descartado como garantia; o driver o trata como roteamento (seção 5).
- **Streaming do rascunho antes da verificação:** descartado; ver a seção 1.
- **Números por placeholder** (o LLM escreve `{{v1}}` e o código preenche): elimina divergência de valor, mas não o erro de sentido ("ativos" com o valor de passivos), que continua exigindo o juiz. Fica para depois, se os evals mostrarem retentativas frequentes por número divergente.
- **Verificação só por LLM:** viola a regra 1 do produto.
- **Cache semântico de perguntas:** descartado; ver a seção 7.

## Consequências

- O usuário vê status, não texto, até a verificação terminar. É o preço da confiança alta. Uma evolução possível: emitir antes os fatos renderizados pelo código, que já nascem verificados, e a prosa depois do juiz.
- O juiz roda em quase toda resposta com prosa do LLM. Isso custa ~0,6 s no p50, mas é o que garante o sentido das afirmações.
- As perguntas da demo de 28/12 caem em ferramentas determinísticas, o caminho mais rápido e seguro. O Text2Cypher atende o resto com mais risco, mais latência e p50 no limite da meta.
- O analisador do subconjunto Cypher é código nosso e precisa de boa cobertura de testes; o `EXPLAIN` e o rollback são as redes de segurança se ele deixar passar algo.
- O score é heurístico até a calibração com os evals; a auditoria guarda os componentes para isso.

## Pontos a fechar

- [x] Contrato `AnswerAgent` e eventos SSE com o Forja (#6).
- [x] Chave estável por label para as refs (ADR 0001, #4).
- [x] Índice full-text em `Trecho.texto` (#4, analyzer `brazilian`; um segundo índice `standard-no-stop-words` entra se os evals mostrarem perda em códigos).
- [ ] Sanitização de CPF na entrada do `/v1/chat`, antes de histórico, cache, modelo e auditoria (#6 e #7, Forja).
- [ ] Onde a carga grava `versao_carga` (#10, Garimpo).
- [ ] Tipo e unidade declarados por propriedade na whitelist do agente (com Forja e Garimpo, junto do ADR 0001).
- [ ] Limiares (confiança, score vetorial, prazo) calibrados com a primeira rodada de evals (#16).
