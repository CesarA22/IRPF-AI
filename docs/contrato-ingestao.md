# Contrato de ingestão: `POST /v1/documents` (#5)

Este é o contrato entre o fluxo do n8n e a API da PoC DIRPF. O n8n envia **um registro por
documento**, com o texto de cada página, a origem, o hash SHA-256 do arquivo original, a
confiança do OCR e metadados livres. O schema completo, com exemplo, está no OpenAPI da API
(`/docs`, com sessão).

## Autenticação

O n8n se autentica com um token de serviço próprio, sem usar a sessão do usuário:

```
Authorization: Bearer <INGEST_TOKEN>
```

Cada ambiente do Railway tem o seu `INGEST_TOKEN` na variável do serviço `api`. Guarde-o como
credencial do n8n e nunca o grave em fluxo exportado, log ou planilha. Se o ambiente não tem
token configurado, a resposta é `503 ingestao_indisponivel`.

## Requisição

| Campo | Tipo | Regras |
|---|---|---|
| `dossie_id` | texto | Id do dossiê no escritório, com letras, dígitos, `.`, `_` e `-` (até 64). **Nunca um CPF**: são recusados CPF, CNPJ e 11 ou mais dígitos seguidos. O prefixo `SINT-` é reservado aos dossiês sintéticos. |
| `origem` | texto | Caminho ou nome do arquivo (até 1024). |
| `hash_sha256` | texto | SHA-256 do **arquivo original** em hexadecimal (64). É a chave de idempotência. |
| `mime` | texto | Ex.: `application/pdf`, `image/jpeg`. |
| `ano_calendario` | inteiro, opcional | Ano-calendário do documento, se o fluxo souber. |
| `paginas` | lista (1 ou mais) | `numero` (a partir de 1, sem repetir), `texto` (até 200 mil caracteres) e `confianca_ocr` (0 a 1, ou `null` quando o texto é nativo do arquivo). O teto de páginas por documento é a variável `INGEST_MAX_PAGINAS` (padrão 2000). |
| `metadados` | objeto, opcional | Livres, até 32 KiB em JSON. |

Campos fora da tabela são recusados com 422. Se aparecer um CPF no texto, na origem ou nos
metadados (inclusive nas chaves), ele é trocado pelo pseudônimo (`<cpf:...>`, HMAC) **antes**
de qualquer gravação: com ou sem pontuação, encostado em letras (`informe52998224725.pdf`) e
também como número nos metadados (`52998224725` ou `52998224725.0`, como sai de planilha). Em
campo cujo nome tem `cpf`, todo número é tratado como CPF, completado com zeros à esquerda
(`000.123.456-01` chega como `12345601`); se o DV não bate, sai `<cpf>`. O resto do texto
fica exatamente como veio. O caractere nulo (U+0000) é removido.

## Respostas

| Status | Quando | Corpo |
|---|---|---|
| `202` | Primeiro envio deste hash | `{id, hash_sha256, dossie_id, paginas, status: "recebido"}` |
| `200` | Reenvio do mesmo hash para o mesmo dossiê | O mesmo `id`, com `status: "existente"`. Nada é regravado. |
| `401 token_invalido` | Token ausente ou errado | Erro padrão (`error.code`, `error.message`, `error.request_id`) |
| `409 documento_em_outro_dossie` | O mesmo arquivo já veio para outro dossiê, pela ingestão ou por uma carga do grafo | Erro padrão. Nada é gravado. |
| `422` | Campo inválido; `paginas_demais` acima do teto | Erro padrão, com `details` |
| `503 ingestao_indisponivel` | Ambiente sem `INGEST_TOKEN` | Erro padrão |
| `503 grafo_indisponivel` | O Neo4j não respondeu, antes de gravar (nada gravado) ou depois (texto gravado, ainda fora da fila de extração) | Erro padrão, com `Retry-After: 30`. **Reenvie o mesmo documento**: o reenvio completa o grafo e devolve o mesmo `id`. |

Para o n8n, a regra de repetição é simples: reenviar é sempre seguro. Repita em `503` e em
falha de rede, com espera; não repita em `401`, `409` nem `422`.

## O que acontece do lado da API

1. O grafo é consultado primeiro: se o mesmo arquivo (hash) já está ligado a outro dossiê,
   a resposta é 409 e nada é gravado. Se havia uma reserva deste arquivo para um dossiê que o
   grafo não confirma (um envio que pegou 503 antes de outra carga ligar o arquivo a outro
   dossiê), ela é descartada, e o dono confirmado consegue enviar.
2. O texto por página, a origem e os metadados (já pseudonimizados) vão para o Postgres
   (`documentos` e `documento_paginas`) numa transação.
3. No Neo4j (Grafo 2), o documento vira `(:Documento:Contribuinte {hash, id, mime, paginas,
   status: 'recebido', ano_calendario})-[:INTEGRA]->(:Dossie:Contribuinte {id})`. O dossiê é
   criado se ainda não existir. O tipo do documento (`tipo_codigo`) fica para o Classificador.
   Se o nó já existe no mesmo dossiê (carga do grafo), os dados dele ficam e a ingestão só
   preenche o que falta.
4. O log registra `documento_recebido` com id, dossiê, número de páginas e latência. Nenhum
   texto, origem ou metadado vai para o log.
5. O documento nasce com `extracao_status = 'aguardando_grafo'` e só passa a `'pendente'`
   (a fila da extração) depois que o grafo confirma o nó; um reenvio não devolve à fila uma
   extração já em andamento ou concluída. O Extrator
   (#91) reserva os pendentes (`irpf_ai.db.documentos.reservar_pendentes`, com `FOR UPDATE
   SKIP LOCKED`), lê com `obter` e marca o resultado com `marcar_extracao`.

## Exemplo

O exemplo usa dados sintéticos. `API` é o endereço do ambiente, que você pega no Railway.

```bash
curl -sS -X POST "$API/v1/documents" \
  -H "Authorization: Bearer $INGEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "dossie_id": "CT-042",
    "origem": "drive/CT-042/2025/informe_rendimentos_banco.pdf",
    "hash_sha256": "9f2c4e0000000000000000000000000000000000000000000000000000000000",
    "mime": "application/pdf",
    "ano_calendario": 2025,
    "paginas": [
      {"numero": 1, "texto": "Informe de rendimentos ...", "confianca_ocr": 0.97},
      {"numero": 2, "texto": "Rendimentos tributáveis ...", "confianca_ocr": 0.95}
    ],
    "metadados": {"pasta": "2025", "remetente": "n8n"}
  }'
```

Resposta do primeiro envio (`202`):

```json
{"id": "3f1d...", "hash_sha256": "9f2c4e00...", "dossie_id": "CT-042", "paginas": 2, "status": "recebido"}
```

O mesmo comando outra vez devolve `200` com o mesmo `id` e `"status": "existente"`.

## Regras do projeto que valem aqui

- Só entram documentos **anonimizados** pelo escritório ou sintéticos. A pseudonimização de
  CPF na API é uma segunda barreira, não a primeira.
- O hash é do arquivo original, calculado no n8n: a API não recebe o arquivo e não o confere.
