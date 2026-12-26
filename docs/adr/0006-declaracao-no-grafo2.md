# ADR 0006: Declaração do exercício anterior no Grafo 2 (#18, parte 2)

- Status: proposto
- Data: 2026-12-22
- Contexto: issue #18. O parser determinístico (#72) lê a impressão da declaração e valida pelos totais. Esta parte leva ao Grafo 2 as declarações com status `ok`, como **referência de saldos de abertura** (V09) do dossiê em análise. A regra de pertencimento ao dossiê está no ADR 0003, seção 4, combinada com o Sinapse (#83).

## Histórico

A primeira versão do PR #80 criava um `Dossie` próprio para cada declaração. Esse dossiê foi carregado em development antes do merge. Como cada pessoa sintética passou a ter dois dossiês, as ferramentas do agente somaram os dois e os evals do chat caíram de 37/41 para 22/41. A carga foi retirada de development, que voltou a 2.663 nós e 6.782 relações, e o Maestro decidiu o modelo abaixo. Regra que vale daqui em diante: carga em development só a partir de código já mesclado em `dev`.

## Decisões

1. **Só `ok` carrega.** `revisao` e `sem_texto` levantam `NaoCarregavelError` antes de qualquer leitura ou plano. A CLI responde, por arquivo, `carregado: false` e o motivo, sem CPF, nome nem valor.
2. **A declaração não cria `Dossie`.** Ela é um `Documento` com `tipo_codigo = TD-DECLARACAO-ANTERIOR`, chave igual ao sha256 do PDF e `ano_calendario` igual ao da declaração (o anterior ao do dossiê). O documento `INTEGRA` o **dossiê em análise** do mesmo titular, fica `EM_NOME_DE` dele e `REFERE_SE_A` cada item que declara.
   - O dossiê é lido do grafo antes do plano, numa consulta só de leitura: o titular é `TITULAR_DE`, com `ano_calendario` igual ao da declaração + 1.
   - Nenhum dossiê, ou mais de um, recusa a declaração.
   - O status do dossiê precisa ser `aberto` ou `em_analise`, nos valores do ADR 0003. Na transição, um dossiê sem status conta como `em_analise` (`coalesce`, `TODO(#87)`). Uma guarda no plano confere de novo na hora da escrita.
3. **Itens.**
   - Cada bem e cada dívida casa com um `ItemPatrimonial` da titular ou de dependente do dossiê pelo `identificador` normalizado: letras e dígitos, sem acento, em maiúsculas.
   - Ambiguidade aborta, e também natureza diferente (bem com passivo, ou o contrário) e dois itens da declaração no mesmo item.
   - Sem par, o item vira `ItemPatrimonial` novo da pessoa (`POSSUI` do titular), com tipo pela tabela versionada.
   - Pela regra (c) do ADR 0003, esse item entra no dossiê pelo documento. É a pendência "item da declaração anterior sem documento no ano".
   - Os itens da própria carga nunca entram no casamento, para que uma recarga não case um item consigo mesmo.
4. **Saldo de 31/12 do ano da declaração**, com `fonte_dado = declaracao` e `base = custo`. Cada saldo tem um `EXTRAIDO_DE {pagina, confianca: 1.0}`; a confiança é 1,0 porque o texto vem do programa. O saldo de 31/12 do ano anterior a esse (a primeira coluna da ficha) não entra, porque não tem uso na verificação. O id do saldo segue o do #11 (`<item>/saldo/<data>/declaracao`). Há três casos:
   - **o saldo não existe:** é criado com a marca desta carga;
   - **é desta carga:** é regravado;
   - **é de outra carga** (o 31/12/2025 dos sintéticos do #11): não é regravado. Uma guarda confere data, valor, base e fonte, e qualquer diferença aborta. O saldo só ganha o `EXTRAIDO_DE`.
5. **Fora do modelo por ora:** os fatos fiscais (rendimentos, pagamentos) e os dependentes da declaração anterior. Eles não são do ano do dossiê. Fontes pagadoras do ano anterior podem servir ao V01/V08 depois, com modelagem própria.
6. **Pessoas.**
   - A pessoa é encontrada pelo HMAC do CPF (`id_pseudonimo`).
   - No modo sintético (`--sinteticas`), ela é encontrada pelo id estável do #11 (`SINT-PF-<chave>`). Um CPF fora de `dossies.yaml` recusa a declaração, para que dado real nunca entre como sintético.
   - Nome de pessoa nunca entra.
7. **Guarda de PII antes do plano:**
   - nenhum texto que iria para o grafo pode conter CPF, pela regra do detector central (`core.security.resta_cpf_em_claro`), a mesma do Extrator, do chat e da ingestão: formato canônico com qualquer DV, e com DV válido as demais variantes, inclusive encostadas em letras;
   - nenhum texto pode conter o nome do titular, completo ou primeiro mais último nome. O nome é lido pelo parser só em memória, fora do `repr`;
   - sem nome lido, ou com nome sem palavras utilizáveis (como um nome coberto por asteriscos), a declaração é recusada, porque não há como provar a ausência.
8. **Vocabulário em tabela versionada** (`data/seed/declaracao/mapeamento.yaml`, conteúdo público):
   - grupo e código viram `TipoItem` pela regra mais específica: exterior pesa mais que código, que pesa mais que grupo;
   - item sem tipo no núcleo fica com `tipo_codigo` nulo e é candidato a tipo novo;
   - toda dívida é `TI-DIVIDA-FINANCIAMENTO`;
   - país: o código e o nome impressos precisam concordar com a tabela, senão a declaração é recusada.
9. **Chaves por conteúdo** para os itens novos: dossiê, grupo, código e o hash da discriminação, com sufixo em caso de repetição. Retirar um bem não renumera os outros.
10. **Dono explícito.** Tudo o que a carga grava leva `carga = declaracao`, e todo nó leva `escopo_carga = <dossiê>`.
    - **Guardas:**
      - o titular precisa ser `TITULAR_DE` de um dossiê em análise;
      - os itens casados precisam existir;
      - um nó desta carga não pode existir com outra origem, isto é, com marca alheia ou sem marca e nunca retirado por esta. A exceção é o `Documento` que a ingestão (#5) gravou antes, sem marca, com `recebido_via = 'ingestao'` (ver o item 13);
      - o `Documento` não pode estar ligado (`INTEGRA` sem a marca desta carga) a outro dossiê;
      - a chave não pode existir no outro escopo (real ou sintético). A pessoa sintética do #11 também tem `id_pseudonimo`: por isso a consulta do dossiê e a guarda exigem o mesmo escopo na pessoa, no dossiê, nos dependentes, nos itens casados e nos saldos reutilizados;
      - um saldo de outra carga não pode ter outro valor.
    - **Varredura**, só nesse escopo:
      - o nó que saiu perde as relações desta carga, inclusive o `Documento` de um PDF trocado (o predicado é booleano por label, porque `Documento` não tem `id`);
      - se ainda tem vínculo de outra carga, fica sem a marca (`retirado_de`); senão, é apagado;
      - na reinclusão, as marcas de retirada somem.
    - `CargaControle` `declaracao:<dossiê>`.
11. **Convivência com o #11** (mudança mínima em `pipelines/carga.py`):
    - as varreduras do sintético apagam só nós e relações sem marca `carga` e sem `retirado_de`. Um item retirado por esta carga, que ficou por vínculo alheio, sobrevive à recarga do #11;
    - `comandos_merge` com `dono` regrava `r.carga` depois do `SET`, porque com `substituir` a marca se perdia.
12. **Relatório de qualidade** aponta todo `Dossie` sem status, ou com status fora de `aberto`, `em_analise`, `concluido` e `arquivado` (decisão do #83).
13. **O mesmo PDF que veio pela ingestão (#5/#101, #91).** A ingestão grava o `:Documento` pelo hash, sem marca, com `recebido_via = 'ingestao'`, e o liga ao dossiê. Se a declaração for carregada depois, a carga aceita esse nó, desde que ele esteja no mesmo dossiê:
    - o nó continua sendo da ingestão. Ele ganha só `tipo_extraido = TD-DECLARACAO-ANTERIOR` e `escopo_carga`, para a varredura achar os vínculos desta carga. O `tipo_codigo` fica para o Classificador (#92, contrato no ADR 0008);
    - os vínculos desta carga (`EM_NOME_DE`, `REFERE_SE_A` e o `EXTRAIDO_DE` dos saldos) levam a marca. O `INTEGRA` da ingestão vale, e não se cria um segundo;
    - num PDF trocado, o nó da ingestão fica no dossiê, sem os vínculos desta carga.
    - No caminho inverso, quando a carga veio primeiro e a ingestão recebeu o mesmo PDF depois, a ingestão só preenche o que falta e reaproveita o `INTEGRA` desta carga. Daí três regras:
      - antes da varredura, o `INTEGRA` desta carga num documento já recebido pela ingestão neste dossiê (o atual ou o de um PDF anterior) perde a marca e a versão e passa a ser da ingestão. Assim, carga A, ingestão A e carga B tira de A só os vínculos desta carga, e A fica no dossiê com os metadados da ingestão. Voltar a A o retoma;
      - o `Documento` desta carga é gravado com `SET +=` (e não `SET =`): id, mime e `recebido_em` da ingestão ficam na recarga. `tipo_extraido` sempre é gravado. `tipo_codigo` só é gravado se o documento não veio também pela ingestão, porque aí o tipo é do Classificador, que pode tê-lo corrigido;
      - um documento recebido pela ingestão não muda de dossiê: qualquer `INTEGRA` para outro dossiê, mesmo o que esta carga criou, aborta ("Documento ligado a outro dossiê"). O nó da ingestão sem `INTEGRA` para o dossiê alvo também aborta ("Documento da ingestão fora do dossiê").

## Dados

As 8 declarações sintéticas de exercício anterior geradas a partir dos dossiês do #11 (`declaracoes --sinteticas --gerar`) saem todas com status `ok`. Elas casam os 27 itens que tinham saldo em 31/12/2025, sem nenhum item novo, e geram:

- nós: 8 `Documento`; os 27 saldos já existiam no #11 e só ganham a origem;
- relações: 8 `INTEGRA`, 8 `EM_NOME_DE`, 27 `REFERE_SE_A`, 27 `EXTRAIDO_DE` e 27 `TEM_SALDO`. O `TEM_SALDO` não é recriado quando o #11 já o tem.

Num Neo4j 5 de teste, depois do #11, duas declarações acrescentam exatamente 2 nós (os documentos) e nenhum `Dossie`. A recarga da declaração ou do #11 não muda nada.

## Consequências

- O Verificador encontra a declaração anterior no próprio dossiê em análise, pelo `INTEGRA`, e o saldo de abertura pelo item. Não existe segundo dossiê por pessoa.
- A verificação de período (V11) não deve apontar o documento por ter `ano_calendario` = AC − 1: é o anterior por definição. A combinação foi feita com o Sinapse.
- A carga depende do dossiê em análise já existir. Sem ele, a declaração é recusada com motivo, sem chute.
- A tabela de países e as regras de bens são uma proposta: elas se calibram com as 16 declarações anonimizadas e com o escritório. O casamento por identificador exato também é calibrado; por ora, item sem par entra como item novo, de forma auditável.
