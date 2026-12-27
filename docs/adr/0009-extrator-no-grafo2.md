# ADR 0009: extração da ingestão no Grafo 2

- Status: aceito
- Data: 2026-12-22
- Participantes: Garimpo (Extrator e carga), Sinapse (Verificador, ferramentas do chat e Classificador), Forja (ingestão, #5/#101)
- Base: ADR 0003 (contrato do Grafo 2), ADR 0007 (Extrator), ADR 0008 (Classificador), issue #91

## Contexto

A ingestão (#5) grava o documento no Postgres, com o texto por página já pseudonimizado, e o nó `:Documento` no grafo. Depois disso, coloca o documento na fila (`extracao_status = 'pendente'`). O Extrator (ADR 0007) lê os layouts conhecidos com proveniência por campo. Falta ligar as duas pontas: ler a fila, extrair e gravar os fatos no Grafo 2, onde o Verificador e as ferramentas do chat os consomem.

## Decisão

1. **Execução.** `python -m irpf_ai.pipelines.extrator_processar --env <ambiente>` roda DENTRO do container da `api` (`railway ssh -e <ambiente> -s api -- python -m irpf_ai.pipelines.extrator_processar --env <ambiente>`). Assim, a carga sempre usa o código mesclado da imagem. O ponto de entrada é próprio, e não um subcomando de `irpf_ai.pipelines`, porque a imagem só tem as dependências principais e o CLI de pipelines importa as de desenvolvimento (`bs4`, por exemplo). Ele aceita só development e staging e recusa um `APP_ENV` diferente do `--env`. Para cada documento reservado (`reservar_pendentes`, `FOR UPDATE SKIP LOCKED`):
   1. lê as páginas (`obter`) e os membros do dossiê no grafo;
   2. extrai; o ano esperado é só o informado na ingestão, e o do dossiê é conferido depois (item 11);
   3. confere a pessoa (item 3);
   4. chama o gancho do Classificador (item 6);
   5. grava numa transação e marca `concluida`. Uma falha marca `erro` e o lote continua. Se nem a marcação der certo, o id sai em `a_recuperar` (ficou `em_andamento`), sem interromper o lote. O ponto de entrada inicializa o logging seguro da aplicação, e uma falha registra só o id do documento e o TIPO do erro, sem mensagem, traceback, texto, CPF ou valor.

   Do passo 1 ao 5 o documento fica na posse da tentativa que o reservou. Quem perde a posse não grava nem marca mais nada, e o documento sai em `perdidos`. Se faltar conexão com o Postgres, ele volta à fila (`devolvidos`), sem virar `erro` (ADR 0011, item 3).
2. **Só `status = ok` gera fatos.** Com `revisao`, só o `:Documento` é atualizado, e os fatos de uma extração anterior do mesmo documento são retirados.
3. **Pessoa fora do dossiê.** Cada papel obrigatório (o beneficiário dos informes, o pagador e o beneficiário do recibo, o contribuinte do DARF) precisa trazer um pseudônimo PRESENTE nos membros: o titular ou um dependente do dossiê que o documento `INTEGRA`. CNPJ no contribuinte do DARF, ou papel ausente, não comprova nada e vai para revisão sem fatos ("pessoa fora do dossiê"). O CNPJ continua aceito como prestador e como fonte pagadora. Tudo é conferido em código. Os membros vêm de `graph.membros.membros_do_dossie`, a função única combinada com o Sinapse e usada também pelo papel do titular (#115). Documento sem dossiê, ou com mais de um, também vai para revisão.
4. **Fatos.** `(Dossie)-[:CONTEM]->(FatoFiscal {fonte_dado: 'documento'})-[:EXTRAIDO_DE]->(Documento)`, com o vocabulário de natureza dos dossiês sintéticos. Fato zerado ou ausente não vira nó.

   | Tipo | `natureza` | `valor` / `imposto` | Outras propriedades |
   |---|---|---|---|
   | Informe PJ | `rendimento_tributavel_pj` | rendimentos tributáveis / IRRF | contribuição previdenciária, previdência complementar, pensão |
   | Informe PJ | `lucros_dividendos` | lucros e dividendos | |
   | Informe PJ | `rendimento_exclusivo`, `codigo = '13o'` | 13º / IRRF do 13º | |
   | Informe financeiro | `rendimento_isento` | total dos isentos | |
   | Informe financeiro | `rendimento_exclusivo` | total dos exclusivos / IRRF | |
   | DARF | `imposto_pago_darf`, `codigo` = código da receita | valor total | `periodo` AAAA-MM, `data_pagamento`, principal, multa, juros, vencimento |
   | Recibo | `pagamento_dedutivel`, `especie` saúde ou instrução | valor | `data_pagamento`, pseudônimos do beneficiário e do prestador pessoa física |

   - `contraparte_cnpj` vai como propriedade. Já a relação `CONTRAPARTE` só aponta para uma `PessoaJuridica` que já existe no grafo: a carga não cria entidade de outra carga.
   - No v0, o informe financeiro tem só os totais de isentos e de exclusivos, sem o rendimento por aplicação. Por isso, o `codigo` por produto pedido pelo Sinapse fica para quando o Extrator ler as parcelas.
5. **Proveniência sem texto.** O `EXTRAIDO_DE` cobre TODOS os campos que alimentam o fato: valor, imposto, código, período, datas, espécie, ano, pessoas e contraparte. Ele leva:
   - `campo` e `pagina` do valor principal, que fica na primeira posição das listas;
   - `confianca`, a menor entre todos os campos usados;
   - as listas `campos`, `paginas`, `confiancas` e `trechos_sha256`.

   O trecho em si NÃO vai ao grafo. As linhas de identificação, de recibo e de conta trazem nome de pessoa ou dado bancário, e nome nunca entra no Grafo 2 (ADR 0006). O texto pseudonimizado fica no Postgres (`documento_paginas`), e o hash permite conferir a linha.
6. **Gancho do Classificador (ADR 0008).** No mesmo laço, logo depois da extração, o pipeline chama `classificar(extracao, membros)`. O Classificador grava a proposta dele no `:Documento` (`tipo_codigo`, `secoes`, `pasta`, `classificacao_*`), com `SET +=` e só nos documentos com `recebido_via = 'ingestao'`. Até o PR de gravação do Sinapse entrar, o gancho fica sem chamada.
7. **`:Documento`.** Recebe só `SET +=` de `extracao_status` (`ok` ou `revisao`), `extracao_motivos` (frases fixas), `extracao_metodo`, `extracao_versao` e `extraido_em`, além de `divergencia_periodo` e `ano_calendario` quando dá para saber. O `tipo_codigo` é do Classificador.
   - `tipo_extraido` vai com `tipo_extraido_por`. O par de outra carga especializada fica SEMPRE, antes de o Extrator olhar o próprio tipo. Isso vale para a declaração (#113), que grava `TD-DECLARACAO-ANTERIOR` com `por = 'declaracao'`, e para uma leitura antiga sem autor. Uma declaração que menciona "recibo" no cabeçalho não vira recibo.
   - Só o par do próprio Extrator é trocado pelo tipo novo, ou apagado quando ele não reconhece o layout.
   - Documento já lido por carga especializada não gera fatos do Extrator: vai para revisão ("documento lido por outra carga especializada"), mesmo que o texto dele seja legível como outro tipo.
   - **Campos da ata de lucros (#222).** A ata não é um fato: ela não diz quem recebeu nem quando. O que ela traz fica no próprio `:Documento`: `cnpj_empresa`, `data_ata`, `periodo_apuracao` (o último ano dos lucros), `valor_aprovado` e `forma_pagamento`. A proveniência vai em `extracao_campos`, `extracao_paginas`, `extracao_confiancas` e `extracao_trechos_sha256`, também sem texto.
     - Os campos entram também em `revisao`, mas só os lidos com confiança de 0,90 ou mais: uma ata sem CNPJ legível ainda diz a data. O que falta fica em `extracao_motivos`.
     - Uma leitura nova apaga o que a anterior gravou e ela não lê mais, mesmo que o tipo mude. O documento de outra carga especializada não recebe nada.
     - O CNPJ é só uma leitura. Ele não cria `PessoaJuridica` nem `EMITIDO_POR`, como já acontece com a contraparte dos fatos.
     - A ata é atemporal: não recebe `divergencia_periodo`, e a V11 não confere o ano dela.
8. **Dono e escopo.** Os fatos e as relações levam `carga = 'extrator'`, e os fatos, `escopo_carga = <hash do documento>`. A guarda aborta se faltar o `:Documento` ou se um id de fato já for de outra carga (o fato retirado por esta carga pode voltar). A varredura do fato que saiu segue a ordem da carga da declaração:
   - primeiro saem só as relações do Extrator;
   - um fato que ainda tem vínculo de outra carga fica sem a marca (`retirado_de = 'extrator'`), com o vínculo preservado, e pode ser reincluído;
   - o fato isolado é apagado. A `CargaControle` é `extrator:<hash[:16]>`. Antes da escrita, o plano confere que não sobrou CPF em claro em nenhum valor.
9. **Saldos do informe financeiro (parte 3c).** Foi combinado com o Sinapse um casamento
   estrito, em código (`agents/extrator/saldos.py`). O saldo de um produto liga ao
   `ItemPatrimonial` só quando EXATAMENTE UM item ativo do BENEFICIÁRIO do informe (o membro
   comprovado do dossiê, nunca outro membro: o informe do dependente não atualiza a conta do
   titular) cumpre duas condições:
   - traz no identificador um CNPJ igual ao da instituição do informe, escrito como CNPJ: com
     a pontuação completa, ou depois do rótulo "CNPJ" (14 dígitos soltos não contam);
   - tem produto compatível: o grupo e o código da Receita do bem (conta corrente 06/01;
     poupança 04/01; CDB, RDB e Tesouro 04/02; LCI, LCA, CRI e CRA 04/03; fundos, o grupo 07).
     Sem grupo da Receita, vale o tipo `TI-CONTA-APLICACAO`.
   Dois produtos do mesmo informe no mesmo item também ficam sem casamento, porque o item da
   declaração junta os dois. Produto desconhecido (ex.: previdência) nunca casa.
   O rótulo do produto é texto livre da linha e pode trazer nome. No grafo vai só um código:
   o próprio, se o produto (ou o fundo) tem nome público fixo; senão `fundo-N` ou `outro-N`,
   pela ordem no documento. Isso vale no id, em `produto` e nos campos da proveniência.
   Cada produto gera dois `Saldo` (31/12 anterior e atual), com `fonte_dado = 'documento'`,
   `produto` e `casamento` (`item`, `sem_item`, `ambiguo` ou `produto_desconhecido`), sempre
   separados do saldo da declaração. A `base` depende do produto: conta, poupança e renda fixa
   usam `custo`; fundos usam `mercado`.
   - **Com casamento:** `(ItemPatrimonial)-[:TEM_SALDO]->(Saldo)` e
     `(Documento)-[:REFERE_SE_A]->(ItemPatrimonial)`, que é o que a V02 lê como documento de
     atualização. Um `REFERE_SE_A` de outra carga entre as mesmas pontas fica e não é
     duplicado.
   - **Sem casamento único:** o saldo fica como dado do documento, só com `EXTRAIDO_DE`, sem
     `TEM_SALDO` e sem item novo. Um item novo duplicaria o da declaração e inflaria a contagem
     de ativos; a complexidade só lê o saldo da declaração.
   Na reextração, o casamento acompanha o grafo: o `TEM_SALDO` e o `REFERE_SE_A` desta carga
   que deixaram de valer saem na varredura.
   O `EXTRAIDO_DE` de cada saldo leva o campo do saldo (primeiro), o CNPJ da instituição, o
   ano (que define as datas) e o beneficiário (o dono do bem), com a confiança mínima.
   A autoria é conferida de novo NA transação (sugestão do Lince no #128): a primeira guarda
   trava o `:Documento` (SET/REMOVE) antes de qualquer leitura da autoria. Uma carga
   concorrente que o assumiu ou já está gravada ou faz o plano esperar o commit dela; de um
   jeito ou de outro, a guarda aborta antes de gravar fatos ou saldos.
10. **Métricas e evals.** O Sinapse restringiu a complexidade (C3, C6) aos fatos da declaração (`coalesce(f.fonte_dado, 'declaracao')`, #122), antes da primeira carga. A primeira carga em development roda com evals antes e depois, registrados na #16.
11. **Ano divergente do dossiê (decisão do Maestro).** O ano do documento sai do próprio conteúdo: o ano do informe, o do período de apuração do DARF ou o da data do recibo. Quando ele difere do ano-calendário do dossiê, o `:Documento` entra no grafo com o ano dele e `divergencia_periodo = true`, para a V11 do Marco 2 gerar o apontamento "documento de outro ano", e nenhum `FatoFiscal` ou `Saldo` desse documento é carregado no dossiê. Não há revisão silenciosa nem carga no ano errado; o lote conta o caso em `divergencia_periodo`. Se o ano informado na ingestão diverge do conteúdo, continua indo para revisão: é uma inconsistência do próprio documento (ADR 0007).

## Consequências

- O Verificador consome fatos de documento separados dos da declaração (`fonte_dado`), cada um com a página e a confiança do campo de origem.
- A extração roda em lote, chamada à mão ou por um agendador. A automação, com cron ou uma tarefa na `api`, é decisão do Forja/Maestro, e o comando não muda.
- Reextrair um documento é seguro: ele volta para a fila (`marcar_extracao(..., 'pendente')`) e a nova carga substitui a anterior.
