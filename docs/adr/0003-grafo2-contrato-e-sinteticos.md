# ADR 0003: contrato do Grafo 2 e dossiês sintéticos

- Status: aceito
- Data: 2026-12-21 (seção 4 em 2026-12-22, com o Sinapse)
- Participantes: Garimpo (carga), Sinapse (ferramentas do #13 e métricas do #19)
- Base: ADR 0001, nota técnica (tabelas 10 e 11, seções 6.3 e 6.5), issue #11

## Contexto

As ferramentas determinísticas do agente de respostas (#13) e as métricas de complexidade
(#19) leem o Grafo 2. Para a demo de 28/12 e para medir o Verificador, o grafo precisa de
dossiês **sintéticos** com supressões e divergências conhecidas. O contrato abaixo foi
combinado com o Sinapse e validado contra Neo4j 5 real dos dois lados.

## Decisão

### 1. O que as consultas leem (todo nó com `:Contribuinte`)

| Elemento | Propriedades / regra |
|---|---|
| `Dossie` | `id` (sintéticos: `SINT-CT-001`; reais pseudonimizados: `CT-101` em diante, um por titular, #344), `exercicio`, `ano_calendario` (INTEGER), `status`; `verificado_em` (DATETIME) é a última rodada do Verificador, gravada só por ele (ADR 0011); `documentos_carregados` (BOOLEAN, ausente vale `true`): `false` enquanto só a declaração entregue foi carregada, e aí pendências e verificações dizem isso em vez de apontar cada item (#344) |
| `(PessoaFisica)-[:TITULAR_DE\|DEPENDENTE_EM]->(Dossie)` | `PessoaFisica {id_pseudonimo, rotulo}`. Os itens dos dependentes contam no dossiê do titular. |
| `(PessoaFisica)-[:POSSUI {percentual}]->(ItemPatrimonial)` | `id`, `tipo_codigo` = `TipoItem.codigo`, `natureza` `ativo`\|`passivo`, `identificador`, `pais` ISO 3166-1 alfa-2 maiúsculo (`BR` = Brasil) |
| `(ItemPatrimonial)-[:TEM_SALDO]->(Saldo)` | `id`, `data` DATE (31/12), `valor` FLOAT, `moeda` ISO 4217, `base` `custo`\|`mercado`\|`contabil`, **`fonte_dado`** `declaracao`\|`documento` |
| `(Dossie)-[:CONTEM]->(FatoFiscal)` | `id`, `natureza`, `codigo`, `periodo` `AAAA-MM`, `valor`, `imposto`, `data_pagamento` DATE |
| `(ItemPatrimonial)-[:TEM_MOVIMENTO]->(Movimento)` | `id`, `data`, `tipo` (`aumento_capital`, `cessao_quotas`, `distribuicao_lucros`, `doacao`, `alienacao`, `emprestimo`), `valor`, `moeda` |
| `(Documento)-[:INTEGRA]->(Dossie)`, `-[:REFERE_SE_A]->(ItemPatrimonial)` | `hash`, `tipo_codigo` = `TipoDocumento.codigo`, `ano_calendario` |

### 2. Extensões à tabela 11

- **`fonte_dado` no `Saldo`**: a nota (6.3) manda gravar dois saldos na mesma data quando
  declaração e extrato divergem, cada um com sua origem. Volume patrimonial e comparações
  usam `fonte_dado = 'declaracao'`. O saldo de documento tem `EXTRAIDO_DE` para o `Documento`.
- **`CONTRAPARTE` também a partir de `Movimento`**: cessão ou doação de quotas e mútuo têm
  contraparte. Antes, só `FatoFiscal` tinha.
- **`(PessoaFisica)-[:PARENTE_DE {grau}]->(PessoaFisica)`**: "de é `grau` de para", com
  `grau` em `conjuge`, `filho`, `pai_mae`, `irmao` e `outro`. Operação entre familiares (C6) é um
  `FatoFiscal` ou `Movimento` cuja contraparte é membro do dossiê ou parente, em qualquer
  direção, de um membro.
- **`(:CargaControle {id, versao_carga, concluida_em})`**: um por carga lógica (aqui,
  `contribuinte-sintetico`), gravado no fim da transação da carga. Fica fora dos dois grafos,
  como o `:SchemaMigration`, e fora da whitelist dos agentes.

### 3. Dossiês sintéticos

- A especificação está em `data/seed/sinteticos/dossies.yaml`; o gabarito gerado, em
  `gabarito.yaml`. Os dois vão para o git: são inteiramente sintéticos.
- **Sem CPF nem CNPJ na especificação.** O gerador deriva números válidos da chave da pessoa
  ou empresa, em memória. A pessoa física recebe o HMAC (`pseudonimizar_cpf`, #7) da
  `PSEUDONIMO_KEY` do ambiente como `id_pseudonimo`.
- **A identidade sintética não depende da chave.** A `PSEUDONIMO_KEY` é diferente em cada
  ambiente e pode ser rotacionada. Por isso a pessoa física sintética faz `MERGE` por
  `id_sintetico` (`SINT-PF-<chave>`) e guarda o HMAC como propriedade, e os dossiês usam
  `SINT-CT-<n>`, que nunca colide com dossiê real. Trocar a chave atualiza o `id_pseudonimo`
  dos mesmos nós, sem duplicar nada. O gabarito cita pessoas pela chave da especificação.
- **Seções do gabarito.** `supressoes` (documento tirado de propósito) e `divergencias` são o
  que as verificações têm de apontar. `atencao` é o `sinalizado` (ADR 0014): exige atenção
  humana, não é pendência e é medido à parte. `controles` são os casos de borda que NÃO podem
  virar achado: vêm do `controle` do fato, na especificação, e saem de documento de um tipo que
  a verificação CONFRONTA (por outro tipo, o fato fica fora da conta e não controla nada).
  `outros` é o que nenhuma verificação mede.
- Todo nó tem `sintetico = true` e `versao_carga = sint-<sha256 da especificação>`. Numa só
  transação, a carga faz quatro coisas, em ordem:
  1. **guardas**: aborta, sem gravar nada, se algum nó NÃO sintético já usa uma chave do plano
     (ou o mesmo `id_pseudonimo`);
  2. **varredura de nós pelo conjunto atual de chaves**, só entre os sintéticos (pega também
     os nós de uma versão anterior gravados por outra chave);
  3. `MERGE`s;
  4. varredura das relações sintéticas não regravadas nesta versão.

  Rodar duas vezes não muda nada (teste de integração com duas chaves e uma terceira
  execução idêntica).
- Em development e staging o Neo4j só existe na rede interna do Railway. O plano (Cypher
  fixo e parâmetros em JSON) vai pelo stdin para `pipelines/carga_remota.py`, autocontido,
  que roda no container da `api` via `railway ssh`, numa transação só. Production é recusado
  no pipeline e no executor. A única entrada é `pipelines/carga_production.py`, que aplica um
  plano já gerado e conferido (docs/infra.md, "Carga em production"). O pipeline também exige que
  as variáveis carregadas sejam as do destino (`APP_ENV == --env`), para que um plano de staging
  nunca saia com a chave de development.

### 4. Pertencimento ao dossiê e declaração anterior (#18, #83)

- **Status do `Dossie`**: `aberto`, `em_analise`, `concluido` ou `arquivado`. Toda carga de
  `Dossie` grava o status de forma explícita; os sintéticos do #11 usam `aberto`. Rankings,
  contagens e métricas consideram só os dossiês em análise (`aberto` e `em_analise`).
  **Transição:** um `Dossie` sem status conta como `em_analise` (`coalesce`) só até a #87
  fechar. Essa regra está explícita no código, com `TODO(#87)`, e o relatório de qualidade
  aponta todo `Dossie` sem status válido.
- **A declaração do exercício anterior não cria `Dossie`** (ver abaixo).
- **Item do dossiê `d`**: `ItemPatrimonial` com `POSSUI` da titular ou de dependente de `d`
  **e** pelo menos uma das vias abaixo, que se somam sem duplicar o item:
  - (a) `Saldo` com `date(data).year = d.ano_calendario`;
  - (b) `Movimento` com data dentro do ano-calendário de `d`;
  - (c) `Documento` que `INTEGRA` `d` e `REFERE_SE_A` o item.

  A regra está implementada em `irpf_ai/checks/escopo.py` (#83). As métricas de complexidade
  usam o mesmo escopo, inclusive as operações entre familiares (C6): movimento fora do
  ano-calendário do dossiê não conta.
- **Item vendido no ano**: o item que existia em 31/12 do ano anterior e foi alienado no ano
  tem `Movimento {tipo: 'alienacao'}` no ano ou `Saldo` de 31/12 do ano igual a 0. Com
  qualquer um dos dois, entra também pelas vias (a) ou (b).
- **Declaração anterior** (impressão do programa, lida sem LLM pelo parser do #18; ADR 0006):
  - É um `Documento {tipo_codigo: 'TD-DECLARACAO-ANTERIOR', ano_calendario: d.ano_calendario - 1}`
    que `INTEGRA` o dossiê em análise do mesmo titular (exercício seguinte), fica `EM_NOME_DE`
    do titular e `REFERE_SE_A` cada item que declara.
  - Por item, um `Saldo {data: 31/12 de d.ano_calendario - 1, fonte_dado: 'declaracao', base: 'custo'}`
    com `EXTRAIDO_DE {pagina, confianca: 1.0}` para o documento.
  - O item é o da pessoa casado por `identificador` (texto normalizado; ambiguidade aborta).
    Sem par, entra como `ItemPatrimonial` novo da pessoa (`POSSUI` do titular).
  - O saldo de 31/12 do ano anterior **não** conta como saldo no ano. O item que só existe na
    declaração anterior entra no dossiê pela via (c) e é a pendência "item da declaração
    anterior sem documento no ano".
  - Se o saldo já existe (como o 31/12 do ano anterior dos sintéticos do #11), a carga não o
    regrava: confere data, valor, base e fonte (diferença aborta) e só cria o `EXTRAIDO_DE`.
  - A verificação de período (V11), quando for implementada, exclui esse documento: o
    `ano_calendario` dele é o anterior por definição.
- **Marca de carga**: o que a carga da declaração grava, nós e relações, leva
  `carga = 'declaracao'`. O sintético do #11 não tem marca, e a varredura de cada carga toca
  só o que é seu.

## Consequências

- As ferramentas do #13 e as métricas do #19 funcionam sobre os sintéticos já, e sobre as
  16 declarações anonimizadas (#18) quando elas chegarem com o mesmo contrato.
- O mesmo plano de carga serve ao seed do Grafo 1 (#9/#10), com `:Normativo` e status nas
  relações.
- Trocar a `PSEUDONIMO_KEY` de um ambiente muda os pseudônimos. Com a varredura, a recarga
  sintética substitui as pessoas antigas.
