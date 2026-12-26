# ADR 0007: Extrator documental v0 (#91)

- Status: proposto
- Data: 2026-12-22
- Contexto: o Marco 1 (10/01/2027) pede o Extrator sobre o conjunto de teste. A entrada é o registro do `POST /v1/documents` (#5), combinado com o Forja:
  - o texto de cada página chega já pseudonimizado (`<cpf:HEX64>` = `id_pseudonimo`);
  - `confianca_ocr` nulo indica texto nativo;
  - os pendentes são lidos no Postgres (`reservar_pendentes`);
  - no `:Documento`, o Extrator grava só propriedades próprias, com `SET +=`.

## Decisões

1. **Layout conhecido → parser determinístico.** O tipo sai do título, até o Classificador da #92 assumir.
   - **Informe de rendimentos de PJ:** o modelo da RFB tem quadros numerados e linhas `01.` a `0n.`. A posição (quadro e linha) identifica o campo, porque o rótulo varia entre emissores.
   - **DARF pago:** campos numerados 02 a 10, mais a data de arrecadação da autenticação.
   - **Informe de banco/corretora:** quadros 1 (saldos em 31/12 por produto, com a linha `Total`), 2 (isentos) e 3 (tributação exclusiva e IRRF).
     - As colunas do quadro 1 são mapeadas pelas datas do cabeçalho (31/12 do ano anterior e do ano-calendário, em qualquer ordem). Sem cabeçalho, com uma coluna só ou com outro ano, o documento vai para revisão.
     - O total das duas colunas é obrigatório. Em `validar`, que também roda na proposta do fallback, ele confere a soma dos produtos coluna a coluna. Produto repetido (colisão sem representação inequívoca) ou linha depois do total vão para revisão.
     - A chave do produto só tem as palavras do produto, sem acento, sem dígito e sem dado bancário: `CDB Ag 0001 CC 56789-0` vira `saldo:cdb:atual`. Os motivos de saldos usam o rótulo fixo "saldos"; uma chave desconhecida aparece como "campo extra", também em conflito e em baixa confiança.
     - Nos quadros 2 e 3, o campo é o total impresso, conferido com as parcelas e com a menor confiança entre ele e elas, ou, sem total, a única parcela. Várias parcelas sem total vão para revisão, porque o campo só comporta uma linha de evidência.
     - Linha com cara de valor e sem valor legível vai para revisão. O IRRF tem motivo próprio. O `:` fecha o rótulo (`fonte:18 750,00` é 18.750,00).
     - Item numerado (`02. Imposto de renda retido na fonte 750,00`) é lido como item; só um cabeçalho de 4 a 9 sem zero à esquerda, sem valor e sem rótulo de IRRF (`4 - INFORMAÇÕES COMPLEMENTARES`) encerra a leitura, e os valores desse quadro não entram em soma nenhuma.
     - O número da conta não é extraído: não serve ao IRPF e é dado pessoal.
   - **Recibo de saúde ou instrução:** texto livre, lido pela frase (as linhas unidas, com cada posição mapeada de volta à sua linha para a proveniência).
     - Campos: pagador, valor, beneficiário, prestador, data e natureza.
     - Cada papel é lido só na sua cláusula, que termina no ponto final, no ponto e vírgula ou no começo de outro elemento (valor, serviço, data, outro papel, CRM, CNPJ). O pagador é o único CPF da cláusula de "recebi de". O beneficiário é o único CPF da cláusula de "paciente", "aluno" ou "beneficiário": indicado e sem CPF, revisão; sem nenhuma indicação, é o próprio pagador.
     - O prestador é o CNPJ do recibo ou, sem CNPJ, o único CPF que não é do pagador nem do beneficiário. Mais de um candidato vai para revisão.
     - A natureza (`saude` ou `instrucao`) vem só da cláusula do serviço ("referente a ...", até a vírgula ou o fim da frase), nunca do cabeçalho ou da assinatura. Ambígua ou ausente, vai para revisão.
     - Todas as ocorrências de valor, data, papéis e natureza contam (duas vias, valor no título): repetição idêntica passa, divergência vai para revisão.
     - A busca de CPF em dígitos ignora o hexadecimal dos tokens.
   - **Ata de aprovação de lucros (#222):** texto livre, lido pela frase, sem acento e em maiúsculas. A empresa, a data e o período decidem se há retenção a cobrar. Por isso, a precisão vem antes da cobertura. São quatro módulos: `ata_texto` (frases e segmentos), `ata_abertura` (empresa e data), `ata_decisao` (assunto e aprovação) e `ata_lucros` (o resto).
     - **Gramática fechada.** A frase de onde sai um campo é lida em segmentos conhecidos ("por unanimidade", "no valor de R$ X", "a serem pagos em ..."), do começo ao fim. Se sobra uma palavra, a frase não foi entendida: o campo fica de fora, ou a ata vai para revisão. As duas primeiras versões faziam o contrário: aceitavam a frase e procuravam as palavras que a desmentissem. Essa lista não tem fim, e cada rodada de revisão achou uma redação nova que passava ("não está aprovada", "o relatório referente à distribuição foi aprovado").
     - Reconhecimento: o título ("ATA", "TERMO DE DELIBERAÇÃO") está nas primeiras linhas. "Assembleia geral extraordinária" sozinha só vale se o texto diz que a ata foi lavrada, porque o edital tem o mesmo título. A distribuição de lucros é o objeto do título, de um item da pauta ou da decisão, que pode vir bem depois, com muitos sócios qualificados. A ata que só cita os lucros (a eleição da diretoria "que poderá propor a distribuição", o relatório sobre ela, o contrato consolidado) não é deste tipo.
     - Aprovação: sai `ok` só quando toda distribuição decidida na ata foi aprovada, nesta reunião, em frases entendidas por inteiro. Aprovar outro objeto que cita a distribuição ("o relatório de distribuição de lucros") não é aprová-la; aprovar a proposta dela é. O lucro que fica na empresa ("para lucros acumulados", "à reserva de lucros") não é distribuição; a conta de onde ele sai ("à conta de reservas de lucros") não muda nada. A recusa tem um motivo próprio. Condição, limite ("até o limite do saldo disponível"), autorização para distribuir depois, ratificação e palavra desconhecida têm outro.
     - Empresa: o CNPJ do cabeçalho, se nada no caminho o põe no papel de outra parte, ou o que uma frase liga à empresa ("na sede da ...", "os sócios da ..."). O de uma sócia pessoa jurídica e o do contador que redigiu a ata nunca valem, mesmo que sejam o único do documento.
     - Data: só a da reunião, no título, num rótulo logo depois do cabeçalho ou na frase que abre a reunião. Outra data na abertura precisa de explicação (a do balanço, a da convocação); sem ela, a ata vai para revisão.
     - Período: o último ano dos lucros aprovados. Só dá o ano a frase entendida; a outra o confirma ou o põe em dúvida, porque "os lucros de 2022 da controlada" são de outra empresa. Um período posterior à data da ata tira os dois campos, porque não se sabe qual está certo.
     - Valor total e forma de pagamento são informativos: na dúvida (a parte de um sócio, uma parcela, "50% do lucro de R$ X"), ficam de fora sem revisão.
     - Confiança: a menor das linhas da frase de onde o campo saiu. O texto precisa estar legível até o encerramento, porque uma recusa que não se lê muda a decisão.
     - O ano informado na ingestão não se aplica, porque a ata é atemporal.
     - Limites conhecidos. Todos levam para revisão, menos o primeiro:
       - nas **outras** frases, depois da aprovação, a contradição ainda é procurada por palavras ("cancelada", "se o conselho aprovar"). Dita de um modo que a lista não prevê, ela passa;
       - um sócio citado na decisão só pelo nome, sem CPF nem qualificação em nenhum lugar da ata;
       - a data só com o nome da cidade ("Exemplópolis, 12 de dezembro de 2025"), se nada mais no texto diz que é uma cidade;
       - matriz e filial no cabeçalho, e a empresa que é um escritório de contabilidade ou de advocacia, que não se distingue do timbre de quem redigiu a ata.
   - O valor fica no fim da linha. Quando o rótulo quebra em várias linhas, o valor está numa das seguintes, e a leitura para antes do próximo item.
     - O marcador de item vale com ou sem espaço depois do separador (`02.Contribuição`), sem confundir com dinheiro ou data.
     - O valor é lido inteiro (`18000,50` ou `18.000,50`, nunca o sufixo), com o sinal preservado (`-R$ 18.000,50`).
     - Valor com letra em qualquer grupo nunca é número, em nenhum tipo nem campo (`leitura.corrompido`). A leitura consome o MAIOR trecho contíguo de grupos antes da vírgula decimal, separados por ponto ou espaço (espaço fino e NBSP chegam como espaço). Grupo é um pedaço alfanumérico inteiro com dígito, ou uma única letra parecida com dígito. Se qualquer grupo, ou os decimais, tiver letra (`7S0,00`, `1.2O5,25`, `2O 932,93`, `1 2O0 000,00`, `750,0O`), o valor inteiro vai para revisão sem campo, e nunca se devolvem só os grupos finais. Duas ou mais letras sem dígito (`Fundo DI`, `BB`) são palavra do rótulo e encerram o trecho. Uma letra solta antes de um grupo de milhar (`Fundo A 300,00`) é ambígua, porque o `A` pode ser um `4`, e vai para revisão. O valor também nunca começa encostado numa letra.
     - Teste de propriedade: em cada valor do gerador, na linha de onde o campo saiu, trocar cada dígito pela letra que o OCR confunde dá sempre revisão, nunca `ok` com outro valor. São mais de 300 casos por semente.
     - Milhar no padrão brasileiro: ponto (`18.000,50`), espaço, espaço fino ou NBSP (`18 000,50`; a leitura das linhas já transforma os três em espaço) ou sem separador. O agrupamento é o maior número bem formado mais à esquerda. Ele só é aceito se começa solto (início, espaço ou "R$"); grudado num caractere anterior (`ref. 3/69 100 000,00`), é ambíguo: não há valor, e o documento vai para revisão, nunca o sufixo.
     - Trechos numéricos conhecidos do rótulo saem antes da busca do valor (DARF: `DL - 1.025/69`). O trecho da proveniência continua sendo a linha original.
   - Repetições: o mesmo campo repetido com o mesmo valor (outra via) passa; com valor diferente, vai para revisão.
2. **Proveniência por campo:**
   - a página;
   - o trecho, que é a linha de onde o valor saiu, já pseudonimizada;
   - a confiança: 1,0 para texto nativo, senão a do OCR da página.
3. **Conferência em código**, sempre, nesta ordem:
   - **CPF em claro**: antes de montar qualquer campo, o documento inteiro passa por `resta_cpf_em_claro`, do detector CENTRAL de `core/security.py`. O Extrator não tem detector próprio. A regra é a mesma da pseudonimização do chat e da ingestão (`pseudonimizar_texto`), da máscara de logs, de `contem_cpf` e da carga das declarações (ADR 0006): grupos com pontos, espaços, só o hífen ou sem separador, com fronteira alfanumérica e também só numérica (encostados em letras), com DV válido; o formato canônico conta mesmo com DV inválido. Os tokens já gerados e os hashes hexadecimais longos (32 caracteres ou mais, entre não alfanuméricos: md5, sha1, sha256) ficam fora da busca, da pseudonimização e da máscara de logs (#108). CPF colado em hex curto (`DEADBEEF529...`) continua sendo CPF. Se sobrar CPF, o documento vai para revisão sem campos nem trechos e sem fallback. Campo de proposta com CPF no trecho ou no valor sai da extração;
   - **schema Pydantic estrito por tipo** (`Esquema` em cada módulo): Decimal (não int) e não negativo, `date`, pseudônimo de 64 hex, CNPJ com DV e obrigatórios presentes. Campo inválido sai da extração. O motivo cita só nomes do schema; um nome desconhecido aparece como "campo extra". Vale para a saída determinística e para a proposta do LLM;
   - **datas**: data que não existe (31/02) ou campo de data presente e ilegível vira revisão por campo; um erro inesperado num documento vira revisão, e o lote continua;
   - **coerência:** IRRF ≤ rendimento; IRRF do 13º ≤ 13º; nenhum valor negativo. No DARF, cada parcela é conferida contra o total impresso (principal maior que zero, nenhuma parcela acima do total), além de total = principal + multa + juros, para que a soma não "feche" com um valor truncado;
   - **datas:** ano-calendário do documento igual ao informado na ingestão; período de apuração do DARF dentro do ano-calendário; vencimento e arrecadação não anteriores ao período.
4. **Duvidoso vai para revisão, não para carga.** Isso vale para campo obrigatório ausente, conferência que falha ou campo com confiança abaixo de 0,90. Os motivos são frases fixas, sem valor, CPF ou nome.
5. **LLM só como fallback.** Ele só é chamado quando não há layout conhecido e há crédito; hoje fica desligado e o documento vai para revisão. A proposta do LLM passa pelas mesmas conferências do tipo: o modelo nunca decide valor (regra 1 do produto).
6. **Medição com documentos sintéticos.**
   - **Gerador** (`pipelines/documentos_sinteticos.py`):
     - PDFs com variantes de layout: separador `.`, `-` ou `)`, `R$`, rótulo quebrado, quebra de página;
     - armadilhas: DV inválido, soma que não fecha, total ausente, ano ou período fora do ano-calendário, vias divergentes, OCR ruim;
     - nos limpos: colunas de saldo em qualquer ordem, dado bancário no rótulo do produto, duas vias idênticas do recibo;
     - CPF e CNPJ derivados de chaves e mantidos só em memória.
     - gabarito do Classificador (#92, ADR 0008): `secoes`, as seções em que o documento seria usado, pelo CENÁRIO que o gerou e nunca pelas regras do Classificador. A tabela, combinada com o Sinapse e dentro do `SUBSIDIA` do seed, é esta: informe PJ {3, 6, 8} e +5 com lucros; informe financeiro {11}, +5 com isentos, +6 com exclusivos e +8 com IRRF; DARF 0190 {8} e 4600/6015 {13}, com +12 quando o período é dezembro e o pagamento é em janeiro; recibo {9}. O DARF 0211 fica fora (`None`), e a ata de lucros também, porque o Classificador já tem cenários próprios dela.
   - **Avaliador** (`pipelines/avaliacao_extrator.py`, `pipelines extrator-avaliar`): simula a ingestão (pdfplumber e pseudonimização com chave de avaliação) e mede o acerto por campo, contra a meta de 95% ou mais nos grupos numérico e de identificação. Cada armadilha precisa ir para revisão.

## Dados

Com 25 documentos limpos por tipo, nas sementes 7, 11, 23, 31 e 47:

- os 4 tipos tiveram 100% de acerto em todos os campos;
- nenhum documento limpo foi para revisão;
- as 21 armadilhas foram para revisão.

A ata de lucros entrou depois (#222). Nas mesmas sementes, as 125 limpas (29 delas com mais de 25 linhas) tiveram 100% de acerto em todos os campos, sem nenhuma em revisão, e as 30 com armadilha foram para revisão.

O gerador só escreve os modelos que nós conhecemos. Por isso, a leitura da ata foi calibrada também com 70 atas e editais de dezembro de 2025 a janeiro de 2026, publicados na Central de Balanços do Serpro. Eles não entram no repositório, porque trazem nomes de pessoas; os modelos viraram testes com dados sintéticos. O gabarito foi anotado à mão, e 26 documentos ficaram reservados: foram anotados e medidos uma vez, depois de o código estar pronto.

| | 44 de calibração | 26 reservados, na primeira medida | 26 reservados, com a gramática fechada |
|---|---|---|---|
| Tipo certo, das atas de lucros | 35 de 37 | 19 de 23 | 19 de 23 |
| Tipo errado, nos outros documentos | 0 de 5 | 0 de 2 | 0 de 2 |
| `ok` certo / errado | 7 / 0 | 2 / 0 | 5 / 0 |
| CNPJ certo / ausente / errado | 31 / 4 / 0 | 19 / 1 / 0 | 18 / 1 / 0 |
| Data certa / ausente / errada | 32 / 3 / 0 | 16 / 4 / 0 | 18 / 1 / 0 |
| Período certo / ausente / errado | 27 / 5 / 0 | 13 / 3 / 0 | 12 / 4 / 0 |

A gramática fechada lê um pouco menos do que a versão anterior, que reconhecia 37 das 37 atas de calibração e 34 CNPJs. Nenhuma das duas errou um campo nessas atas: os modelos reais são poucos. A diferença aparece nas frases escritas para enganar a leitura. Por isso, a prova dela não é o acerto nos modelos conhecidos, e sim três testes que mudam o texto:

- uma palavra desconhecida em cada posição da frase da decisão, da data e do CNPJ, que nunca pode deixar o campo errado;
- 18 mil atas montadas ao acaso com pedaços certos e errados, sem nenhum campo errado;
- as reproduções de cada revisão, do PDF ao nó do grafo.

A maioria fica em revisão porque os modelos mais usados aprovam com ressalva ("até o limite do saldo disponível", "conforme decisão da administração") ou sobre um resultado ainda por apurar. Isso é para o consultor ver, e os campos das frases entendidas saem do mesmo jeito.

A medição achou dois defeitos antes do commit, e os dois viraram testes:

- a chave de produto com acento (`poupança`) não batia;
- 11 dígitos seguidos dentro do hexadecimal de um token pareciam CPF cru.

Depois, no gerador, o dígito da conta encostado num saldo com milhar por espaço (`CC 49569-4 271 318,06`) foi para revisão por ambiguidade, o que está certo: `4 271 318,06` também é um número bem formado. O gerador passou a pôr os dados bancários entre parênteses, e o caso ambíguo virou teste de revisão.

O número mede o parser contra o layout que ele conhece, não o mundo real. O acerto real sai das declarações e dos documentos anonimizados, e é com eles que se calibra.

## Próximos passos

1. Integração com a ingestão (#5) e carga no Grafo 2: ADR 0009. Os saldos do informe financeiro, com casamento estrito no `ItemPatrimonial`, ficam para o PR seguinte.
2. O fallback LLM real, quando houver crédito.
