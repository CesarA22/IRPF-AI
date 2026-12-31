# ADR 0017: Declaração entregue do próprio ano no Grafo 2 (#343)

- Status: proposto
- Data: 2026-12-30
- Contexto: issue #343. O leitor do arquivo do programa (DBK, #336, ADR 0016) e a pseudonimização local com a chave do destino (#340) já existem. Falta levar ao Grafo 2 a declaração **entregue do mesmo ano-calendário** do dossiê. Ela serve de referência do que foi declarado, enquanto os documentos de comprovação ainda não entraram. Este ADR estende o ADR 0006, que trata só da declaração do exercício **anterior**, e mantém o contrato do ADR 0003.

## Decisões

1. **Um `Dossie` por titular e exercício.**
   - O id `CT-1NN` vem de um manifesto local. O mapa entre esse id e a origem do material nunca entra no repositório nem no grafo.
   - Atributos: `exercicio` e `ano_calendario` da declaração, `status = aberto` e `documentos_carregados = false`, porque os documentos de comprovação ainda não foram carregados.
   - `status` e `documentos_carregados` só são gravados quando o dossiê não os tem. Depois disso, o status é de quem conduz o dossiê e a marca é da carga dos documentos. O dossiê é gravado com `SET +=` e uma recarga não apaga o que outras etapas gravaram nele.
   - Com o Sinapse ficou combinado: marca ausente vale `true`. Com `false`, pendências, completude e verificações dizem "os documentos do dossiê CT-1NN ainda não foram carregados" e citam o `Dossie`, em vez de listar cada item sem documento.
2. **O DBK vira um `Documento` com `tipo_codigo = TD-DECLARACAO-ENTREGUE`.**
   - A chave é o sha256 do JSON pseudonimizado (`serializar`, #340), por isso muda com a chave do ambiente. O original nunca é chave nem sai da máquina.
   - O documento `INTEGRA` o dossiê, fica `EM_NOME_DE` o titular, `REFERE_SE_A` cada item que declara e é a origem (`EXTRAIDO_DE`, confiança 1,0) dos saldos e dos fatos.
   - O tipo entra no seed com `classificavel: false`. Só esta carga determinística o produz, e ele não é classe do Classificador (`taxonomia.de_seed` e a consulta da taxonomia o deixam de fora). A cobertura de cenários dos evals passa a exigir só os tipos classificáveis.
3. **Pessoas e isolamento.**
   - Titular e dependentes são `PessoaFisica {id_pseudonimo, rotulo}`. O `id_pseudonimo` é o HMAC com a chave do destino, já calculado pelo #340. Nome nunca entra.
   - A pessoa é a única coisa compartilhada entre dossiês: quem é titular num dossiê e dependente noutro é um nó só, com o rótulo de titular. Pessoas não levam escopo de dossiê e são gravadas com `SET +=`. O rótulo só entra na criação: a carga de um subconjunto não o rebaixa.
   - **Toda chave própria leva o dossiê e a versão** (`<CT>/<versão>/...`; a versão vem do hash do documento, escrita sem algarismos). Nenhum item, fonte ou pagamento de um titular se funde com o de outro, nem uma versão com outra. É a regra do Maestro na rodada 1 do #346.
   - A fonte pagadora e o beneficiário não viram nó compartilhado. O CNPJ (só letras e algarismos) e o nome da empresa vão no próprio fato, em `contraparte_cnpj` e `contraparte_nome`, o mesmo campo que o Extrator usa. O beneficiário PF vai em `contraparte_pseudonimo`.
     - Em `contraparte_cnpj` só entra o CNPJ cujo tipo veio da origem (#354), que é o CNPJ pontuado do #340. Ele vem de duas fontes: o registro 21, que só admite PJ, e o registro 26 com o indicador `IN_TIPO_CPF_CNPJ = 2`. Com o indicador 1, o CPF sai em HMAC; tipo ambíguo ou inválido sai vazio, fica em revisão e o dossiê não carrega. Valor sem esse formato é recusado. O DV de CNPJ sozinho não basta, porque um CPF com zeros à esquerda tem cerca de 1% de chance de também passar nele. Só a pessoa que também é titular ou dependente na carga ganha a relação `CONTRAPARTE`, para as operações entre familiares (C6).
4. **Bens e dívidas.**
   - Cada um vira `ItemPatrimonial` do titular (`POSSUI {percentual: 100}`), com `tipo_codigo` pela tabela versionada grupo/código → `TipoItem` (`data/seed/declaracao/mapeamento.yaml`), por correspondência exata.
   - Sem tipo no núcleo, `tipo_codigo` fica nulo: é candidato para a evolução da ontologia, contado no relatório.
   - O país vem só pelo código do programa e precisa estar na tabela; senão, a carga recusa. O código 077 (Bahamas) entrou pela tabela pública de países do programa.
   - Cada item tem os saldos de 31/12 dos dois anos da ficha, com `fonte_dado = declaracao`, `base = custo` e `moeda = BRL`. O saldo do ano-calendário põe o item no escopo do dossiê (ADR 0003).
   - Os ids dos itens e dos fatos usam sufixo sem algarismos, para nunca formar um CPF com o vizinho.
5. **Fatos.**
   - Rendimentos de PJ e pagamentos viram `FatoFiscal`: `natureza` `rendimento_tributavel_pj` ou `pagamento_dedutivel`, `fonte_dado = declaracao`, o `ano_calendario`, o código exato da Receita no pagamento e a `secao`: o número da `SecaoDeclaracao`, 3 para rendimentos de PJ e 9 para pagamentos.
   - As relações seguem o #11: `CONTEM` do dossiê e `BENEFICIARIO` para o titular. A contraparte segue o item 3.
   - Nesta versão, o pagamento feito por dependente ou alimentando também aponta o titular como `BENEFICIARIO`, porque o campo do DBK que diz quem pagou ainda não é lido.
6. **Grafo 1 por código exato.** O plano cita o Grafo 1 só por código: o `TipoDocumento`, os `TipoItem` e as `SecaoDeclaracao` dos fatos. Uma guarda de existência aborta a transação se algum deles faltar no destino. Por isso o seed com `TD-DECLARACAO-ENTREGUE` precisa estar carregado antes, também em production.
7. **Uma versão por titular e exercício.**
   - Na ordem: a versão confirmada pelo escritório (`confirmado`, o sha256 do DBK no manifesto); depois a retificadora; depois a data do arquivo mais recente.
   - Cópias idênticas contam como uma versão, com a data da cópia mais recente, para a escolha não depender da ordem dos arquivos. Empate recusa. Versões de titulares diferentes no mesmo dossiê recusam.
   - O relatório registra o motivo ("versão única", "retificadora", "escolhido pela data do arquivo", "versão confirmada pelo escritório") e as versões descartadas, só pelo prefixo do hash e pela data.
   - **Em production**, dossiê com mais de uma versão e sem confirmação fica fora da carga ("versão a confirmar"). Como a carga é só aditiva (item 9), a versão que entra num dossiê não troca depois.
8. **Só `ok` e sem pendência carregam.** Declaração com `status` diferente de `ok`, ou saída do #340 com pendência de revisão, recusa antes de qualquer plano. Antes de mapear, os bytes do JSON passam de novo pela mesma conferência do #340.
9. **Carga.**
   - Um plano só para todos os dossiês do manifesto, `carga = declaracao_entregue`, `versao_carga` pelo hash do conteúdo, `MERGE` pelas chaves do ADR 0001 e relações marcadas com o dono.
   - Os nós próprios do dossiê levam `escopo_carga = <id do dossiê>`.
   - **A carga é só aditiva, em todo ambiente** (decisão do Maestro na rodada 3 do #346). Não há varredura nem retirada. O dossiê fora do manifesto fica intocado. O dossiê ligado a um titular e exercício nunca troca de dono nem de versão. Remoção, só depois, como remoção declarada e autorizada. É o que a entrada oficial do #303 já impõe em production.
   - **Trava.** O primeiro comando da transação toma a trava exclusiva do `TipoDocumento TD-DECLARACAO-ENTREGUE`, com `SET` e `REMOVE` da mesma propriedade, que não deixam nada no Grafo 1. Isso acontece antes de qualquer leitura das guardas, então duas cargas simultâneas se serializam e a segunda lê o que a primeira gravou. O nó existe antes da primeira carga e é único por restrição, então a trava vale também na primeira. Um `MERGE` de nó de trava novo, sem restrição de unicidade, não garantiria isso.
   - Depois da trava, guardas abortam a transação antes de qualquer `MERGE` nestes casos:
     - um nó do plano já existe com outro dono;
     - um nó próprio existe sem dono;
     - o nó é sintético (#11);
     - contra o que já está no grafo, o dossiê já tem outro titular ou outro exercício, ou o titular já tem outro dossiê no exercício (ser dependente em outro dossiê continua valendo);
     - o dossiê já tem declaração entregue de outro hash.
   - O plano de production passa pela entrada oficial do #303, que desfaz a transação se algo for apagado ou perder propriedade. O teste de integração aplica o plano de production por essa entrada.
10. **Privacidade.**
    - A chave vem das variáveis do ambiente de destino (`railway run -e <env>`), fica só em memória e é recusada se `APP_ENV` não for o destino.
    - O texto livre de cada dossiê é limpo também com os identificadores de toda outra versão lida no manifesto, inclusive a pendente de confirmação e a descartada. São duas passadas: a conta de um parente citada numa discriminação vira `<CONTA>`. Quem vira nó é uma escolha; o que precisa sair do texto é outra, e os fatos dessas versões não entram. Por isso confirmar uma versão depois não muda o documento dos outros dossiês.
    - O nome de outro dossiê vira o rótulo único `PESSOA-DE-OUTRO-DOSSIE`. O resultado não depende da ordem e o homônimo não é atribuído a ninguém. Os dossiês seguem a ordem do id, então a ordem do manifesto não muda o plano.
    - Agência e conta em texto livre entram na limpeza e no detector, com ou sem a outra palavra (agência e conta, C/P, poupança). O par sai inteiro com barra, vírgula, ponto e vírgula, hífen ou espaço entre os dois. O valor em reais (`1.234,56`) fica. Algarismos logo depois de `<CONTA>` contam como resíduo.
    - **Sequência solta e logradouro no texto livre (#357).** O texto livre que vai ao grafo é a discriminação de bens e dívidas e os nomes de fonte e beneficiário que não viram rótulo. Ali, toda sequência de 5 ou mais algarismos vira rótulo neutro. A sequência são algarismos seguidos ou ligados por um ponto, hífen ou barra; vírgula não liga. Pode estar em qualquer posição, inclusive no fim de um chassi.
      - **Rótulo:** `<CONTA>` nos grupos de conta e aplicação (04, 06 e 07) e `<NUMERO>` nos demais. Isso pega a conta citada sem a palavra-chave logo antes (`CONTA <produto> 123456789`) com o campo estruturado vazio, que passava pela limpeza e pela conferência na primeira carga em development. Pega também RENAVAM, matrícula, inscrição de IPTU, apólice, contrato, processo e nota fiscal.
      - **O que fica:**
        - a data com dia e mês válidos: dd/mm/aaaa, dd/mm/aa, dd.mm.aaaa, dd-mm-aaaa, mm/aaaa e aaaa-mm-dd;
        - o CNPJ pontuado válido;
        - os tokens, que são só letras entre `<` e `>` ou o `<cpf:...>`; `<123456789>` não é token;
        - e, só se a sequência tiver forma de número (só algarismos, ou milhar com ponto): o valor, que é a sequência seguida de vírgula e exatamente 2 algarismos, sem algarismo nem `.,-/` com algarismo depois (`12345,67-89` não é valor); e a sequência com moeda logo antes ou unidade logo depois (cotas, quotas, ações, títulos, m², hectares...).
      - **Cadeia com vírgula:** quando um pedaço vira rótulo, a cadeia ligada por vírgula sem espaço vai junto, para os dois lados. `12.345,67890123 COTAS` vira `<CONTA> COTAS`, e `12345,45678-9` e `1234,56789-0` saem inteiros. Sem a parte inteira as casas não são valor, e deixá-las seria resto de conta.
      - **Logradouro:** o tipo, até 8 palavras e o número vira `<ENDERECO>`, além do endereço do campo estruturado, que já sai pelo dicionário. Nos dois padrões, o número aceita vírgula ou hífen antes, os prefixos N, NO, NR, NRO, NUM e NUMERO, o milhar com ponto, a faixa (`123 A 125`) e o segundo número depois da vírgula (`PROJETADA 2, 177`). Número seguido de `.,-/` com algarismo não é de logradouro: `RUA ... ADQUIRIDA EM 31/12/2025` fica, porque é data.
      - **Unidade do imóvel:** o número de 1 a 4 algarismos, com letra opcional, logo depois da palavra de unidade (AP, APTO, APARTAMENTO, LOTE, LT, QUADRA, QD, CASA, SALA, BLOCO, BL, UNIDADE, BOX, VAGA, e os plurais) vira `<NUMERO>`. Vão junto a lista ou faixa que segue (`APTOS 101 E 102`, `51/52`) e o número entre parênteses logo depois (`LOTE 12 (12A)`). Junto com o nome do edifício ou do condomínio, o apartamento leva à pessoa pelo registro de imóveis; sem o número, não. O nome do edifício fica. Valor, data e quantidade sem a palavra ficam iguais.
      - **Conferência:** conta os mesmos padrões (sequência solta, logradouro e unidade do imóvel) como resíduo nos campos de texto livre do JSON (`discriminacao`, `beneficiario`, `fonte`, `relacao` na saída do #340; `identificador` e `contraparte_nome` no plano). Os outros campos (valores em texto, datas, hashes) e o relatório não são texto livre.
      - É a mesma definição da varredura de sequências longas que o Farol roda no grafo depois da carga. A conta com espaço no meio (`8765 4321`) são duas sequências de 4 algarismos: só sai pelo dicionário, inclusive o dos outros dossiês da carga.
    - O plano e o relatório só são gravados fora de repositório git, por troca atômica, e só se a conferência do #340 der zero nos bytes, antes e depois do disco, com o dicionário de toda versão lida.
    - No plano, o JSON é lido e só os tokens que o código gera viram marcador: números e textos que são exatamente um hash de 64 hex. Todo outro texto passa inteiro.
      - Exceção de proveniência (#354): o valor de `contraparte_cnpj` vira marcador só se estiver no conjunto de CNPJs que o mapeador aceitou na mesma execução (`Mapeado.cnpjs`). Isso vale nesse campo e só nele. Sem isso, o CNPJ cujos 11 últimos algarismos formam um CPF válido seria contado como `cpf_com_zeros`, e o dossiê não publicaria. O mesmo valor em outro campo ou em texto livre continua sendo resíduo, e o conjunto vazio recusa como antes. O relatório é conferido como texto, e nele só os hashes de 64 hex viram marcador.
    - A saída do comando traz só ids de dossiê, motivos, contagens, hashes e o caminho do plano. Erro inesperado sai só com o tipo.
    - Production nunca é carregado pelo comando: o plano, com o SHA-256, vai para o roteiro da entrega e o Farol o aplica (#301).

## Consequências

- Os dossiês reais pseudonimizados entram no Grafo 2 sem documentos de comprovação. Enquanto `documentos_carregados = false`, o Verificador não pode apontar falta de documento item a item. Isso é tratado no motor do Verificador, num PR próprio, antes de qualquer carga em production.
- Bens sem `TipoItem` no núcleo ficam com tipo nulo. Eles alimentam o relatório de evolução da ontologia, e um tipo novo só entra com aprovação.
- Uma nova versão para um dossiê já carregado, em qualquer ambiente, é recusada pela guarda. Trocar exige uma remoção declarada e autorizada, que ainda não existe e precisa de decisão do Maestro e do Cesar.
- O manifesto mantém todas as versões de cada dossiê: tirar uma versão descartada muda a limpeza dos outros e, com ela, o hash do documento deles.
