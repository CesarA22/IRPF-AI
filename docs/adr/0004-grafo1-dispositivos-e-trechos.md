# ADR 0004: Dispositivos e Trechos do Grafo 1 (chunking, origem e dono da carga)

- Status: aceito
- Data: 2026-12-21
- Participantes: Garimpo (carga), Sinapse (rota vetorial e citações)
- Base: ADR 0001, nota técnica (figura 2), issue #10

## Contexto

As unidades extraídas no #8 (seções de página e perguntas do Perguntão da Receita, slides do
Treinamento) precisam virar nós citáveis e chunks para a busca vetorial. A carga roda ao
lado de outras (seed do #9, sintéticos do #11), no mesmo banco.

## Decisão

1. **Uma unidade vira um `Dispositivo`** (id da unidade, `referencia` = título, texto,
   URL/âncora/página, `ano_inicio` = ano-calendário), com `PERTENCE_A` para a `Fonte`.
2. **Chunks (`Trecho`) de até 1.500 caracteres**, calibrados pela distribuição real das 896
   unidades da Receita: mediana de 792 a 885, p75 de 1.308 a 1.560 e p90 de 2.300 a 2.845
   caracteres; máximo de 21.916. Com 1.500, ~75% das unidades ficam num trecho só, e o
   trecho coincide com a unidade citada. O corte é por átomos: linha inteira; numa linha
   maior que o alvo, frase; numa frase maior, espaço. O enunciado curto de uma pergunta
   fica com o começo da resposta. Trechos de continuação começam com
   "<referência> (continuação)", para o vetor não perder o assunto. Resultado: 1.390 trechos
   para 953 dispositivos (1.433 com o prefixo de continuação dentro do alvo). O id do trecho é `sha256(fonte|dispositivo|ordem)`; o `hash` do
   texto permite saber quando o embedding ficou velho.
3. **Modelo léxico:** `(Dispositivo)-[:FROM_CHUNK]->(Trecho)-[:FROM_DOCUMENT]->(Fonte)` e
   `(Trecho)-[:NEXT_CHUNK]->(Trecho)` na ordem do documento, dentro da fonte.
4. **Origem e status:** texto copiado literalmente da fonte (HTML, texto do PDF) é
   `manual`/`aprovado`; texto que passou pelo modelo de visão é `llm`/`proposto`; slide
   pendente de visão é `manual`/`proposto`. O `TRATA_DE` para a seção vem do mapa capítulo
   → seções do Perguntão (heurístico) e entra `proposto`.
5. **Dono explícito:** nós e relações desta carga levam `carga = 'normativo-unidades'`, e as
   varreduras só tocam essa marca (lição do review do #41). Vínculo de outra carga nunca é
   tomado nem apagado: a relação desta carga não é criada se já houver a mesma relação de
   outra carga entre as pontas (um `TRATA_DE` curado prevalece), e um nó que sai das
   unidades mas ainda tem vínculo externo (ex.: `FUNDAMENTA`) fica, sem a marca.
6. **Uma transação, uma versão e um `CargaControle` por fonte** (`normativo-unidades:<fonte>`):
   recarregar a Receita muda só a versão da Receita, então o conjunto de versões lido pelo
   agente sempre corresponde ao que está no grafo. `Fonte` e `SecaoDeclaracao` são
   do seed: só referenciadas, nunca gravadas aqui (para não tomar a `versao_carga` delas),
   e uma guarda aborta a transação se faltarem. A carga usa `SET +=`, para recarregar sem
   apagar o `embedding` que a parte 2 grava.

## Embeddings (parte 2, 2026-12-23)

- **Alvos:** os três índices vetoriais da migração (cosseno, `OPENAI_EMBEDDING_DIMENSIONS`).
  - `Trecho`: o `texto`.
  - `TipoDocumento` e `TipoItem`: `nome. descricao`, a rota de classificação por similaridade.
  - Em development: 1.433 trechos (1,3 milhão de caracteres, uns 325 mil tokens), 31 tipos de documento e 8 tipos de item.
- **PII:** o texto é pseudonimizado antes de ir ao provedor, e a etapa aborta se sobrar CPF em claro. O vetor e o hash são do texto enviado.
- **Idempotência:** `embedding_hash` é o sha256 de modelo, dimensões e texto.
  - Texto igual não chama o gateway; texto, modelo ou dimensão diferentes geram vetor novo.
  - Trocar de modelo revetoriza tudo.
- **Gravação:** tudo é vetorizado antes do primeiro lote, para nada parcial ser gravado se a dimensão vier errada.
  - Os lotes usam `db.create.setNodeVectorProperty`, com guarda de existência.
  - A `versao_carga` e a `carga` dos nós não mudam (são da carga do Grafo 1).
  - O controle é `embeddings`.
- **Rota vetorial:** o teste usa `db.index.vector.queryNodes` com a pergunta pseudonimizada. O relatório traz ids, fonte e score, nunca o texto.

## Consequências

- `base_da_verificacao` continua vazia até existir `FUNDAMENTA` (estruturação por LLM, #9
  parte 2, ou um mapeamento manual de dispositivos públicos).
- Os testes de integração do Grafo 1 usam um Neo4j exclusivo por módulo: o seed e o Grafo 1
  são globais e não dá para isolá-los num banco compartilhado.
