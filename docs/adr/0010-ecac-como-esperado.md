# ADR 0010: consultas do e-CAC como "esperado" do Verificador

- Status: aceito
- Data: 2026-12-22
- Participantes: Garimpo (parser, mapeamento e gerador), Forja (motor e persistência do Verificador, #132), Sinapse (regras V01, V03, V08)
- Base: ADR 0007 (Extrator), ADR 0009 (extração no Grafo 2), issue #132

## Contexto

Várias verificações do Marco 2 confrontam o que o contribuinte entregou com as consultas do e-CAC:
- V01, fontes pagadoras sem informe: relatório de fontes pagadoras × informes;
- V03, DARF sem comprovante: relação de DARFs × comprovantes;
- V08, informes × fontes pagadoras.

Para isso, o Grafo 2 precisa do que a Receita "espera" ver, separado do que foi recebido.

## Decisão

1. **Tipos.** Reaproveitamos os que já estão no seed e no `CONFRONTA` das verificações: `TD-RELATORIO-FONTES-PAGADORAS` (V01, V08) e `TD-RELACAO-DARFS` (V03). Não há tipo novo nem vínculo quebrado no Grafo 1.
2. **Entrada.** Elas entram como qualquer documento: ingestão (#5), fila e Extrator (ADR 0009), com dois layouts novos de parser determinístico (`agents/extrator/ecac_fontes.py` e `ecac_darfs.py`). No `ORDEM` do Extrator, os dois vêm antes do DARF, porque o cabeçalho da relação também diz "DARF".
   - Fontes: uma linha por fonte, com CNPJ, rendimento tributável, IRRF, 13º e IRRF sobre o 13º, e a linha `Total`.
   - DARFs: uma linha por DARF, com número do documento, código, período de apuração, arrecadação e VALOR TOTAL, e a linha `Total`. A relação mostra o total pago, sem separar principal e encargos.
   - Os campos são por linha, com chave prefixada (`rendimento:01`, `codigo_receita:01`); o Classificador também os usa. Os motivos usam o rótulo fixo "linhas".
   - Vão para revisão:
     - linha repetida ou sem as colunas;
     - CNPJ com DV inválido;
     - valor com letra nos dígitos;
     - total ausente ou que não fecha (também na proposta do fallback);
     - IRRF maior que o rendimento;
     - arrecadação fora do período da relação;
     - período de apuração posterior à arrecadação;
     - linha numerada da tabela fora do formato, mesmo sem valor nenhum (uma linha truncada nunca some do esperado);
     - o mesmo número de documento em duas linhas (não é outro DARF);
     - período de arrecadação que cruza o ano: o contrato admite um ano por documento, e a apuração de dezembro paga em janeiro entra na relação do ano do pagamento;
     - na proposta do fallback, linha sem todos os campos e tipos, com a mesma unicidade e coerência.
   - DARFs iguais com números diferentes ficam como duas linhas: duplicidade é assunto da V03.
3. **Esperado no Grafo 2.** Cada linha vira `(Dossie)-[:CONTEM]->(FatoFiscal {fonte_dado: 'ecac'})-[:EXTRAIDO_DE]->(Documento)`, no mesmo formato, dono e escopo do ADR 0009 (proveniência sem texto, pessoa do dossiê, ano divergente). O id é `<dossie>/documento/<hash16>/linha-NN`.
   - Fontes: `rendimento_tributavel_pj`, com o rendimento e o IRRF, mais `rendimento_exclusivo_pj` com `codigo = '13o'` para o 13º. Ambos levam `contraparte_cnpj` e `ano_calendario`.
   - DARFs: `imposto_pago_darf`, com `codigo`, `periodo` AAAA-MM, `valor` = total, `data_pagamento` e `numero_documento`.
   - O 13º do informe PJ também passa a ser `rendimento_exclusivo_pj` com `codigo = '13o'`, para a V08 comparar o que é comparável. O informe financeiro continua com `rendimento_exclusivo`.
4. **Recebido × esperado (regras do Sinapse).**
   - Recebido é o `FatoFiscal` ligado a um `Documento` do tipo confrontado, com `coalesce(fonte_dado, 'declaracao') <> 'ecac'`. Isso cobre o sintético do #11, que não tem `fonte_dado`, e a ingestão, com `'documento'`.
   - A V03 compara pela chave código + período + valor total, em Decimal com tolerância de 0,01, e desempata pela data de pagamento. Se o empate continuar, a situação é inconclusiva.
   - A V01 e a V08 comparam pela chave CNPJ + ano, somando antes os fatos da mesma fonte.
   - A complexidade (C3/C6) e as ferramentas do chat não somam `ecac` com `declaracao`.
5. **Sintéticos.** O gerador (`pipelines/documentos_sinteticos`) traz os dois relatórios com gabarito por linha e armadilhas, medidos pelo `extrator-avaliar`. Por enquanto, eles ficam fora do conjunto do Classificador (`secoes = None`).
   - A carga sintética (`pipelines ecac-sinteticos`, `pipelines/ecac_sinteticos.py`) gera o relatório de fontes e a relação de DARFs de cada SINT-CT a partir dos fatos de `dossies.yaml` e dos casos de `ecac.yaml`. O caminho é o da ingestão: PDF determinístico, texto pseudonimizado com a chave do ambiente, `extrair` e `plano_extracao`. O Grafo 2 fica igual ao que o worker gravaria, e a medição do Verificador roda offline, no CI.
   - Os `:Documento` levam `carga = 'ecac-sintetico'`, para a recarga do #11 não os apagar. Os fatos são do Extrator.
   - `gabarito_ecac.yaml` é gerado e não depende da chave. Cada caso traz o alvo (o fato esperado), a situação e, quando há, o recebido (o fato do #11). Quando a fonte não aparece no relatório, não há esperado, e o alvo é o próprio fato recebido. São 13 casos (`versao_ecac: 3`):
     - V01: 2 pendentes, um deles o mesmo caso da supressão freela-vertice do `gabarito.yaml` (marcado em `mesmo_caso_de`), e 1 inconclusivo, o informe da fonte em revisão por OCR;
     - V08: 2 divergentes, o IRRF do CT-003 e o informe do CT-005 (`salario-vertice`) de uma fonte que o relatório não traz (`fontes.omitidas`; combinado com o Forja, a regra só vale quando o dossiê tem relatório ok do ano);
     - V03: 2 pendentes (DARF sem comprovante e a segunda guia de um DARF duplicado) e 2 inconclusivos (duas linhas iguais e um só comprovante).
     - V10: 4 divergentes. A duplicidade é a guia COM comprovante do duplicado do CT-008; a sem comprovante continua da V03, e nenhum alvo cai nas duas. Atraso no CT-002 (pago depois do vencimento). Código e período divergentes no CT-003 (REDARF: o mesmo pagamento com outro código ou período na relação). Há também um controle que NÃO vira apontamento: o CT-002 pago no próprio dia do vencimento.
     - Os casos da V10 entram por `darfs.v10` no `ecac.yaml`. Cada um é uma linha da relação e o comprovante dela, um DARF em PDF lido pelo Extrator (`documentos_sinteticos.darf_fixo`). Os códigos são 0190/0246, fora da V05, e os períodos são de 2026, o ano do dossiê, fora da V11. As relações e os casos dos outros dossiês não mudam.
   - Para a V03 casar pelo período, o fato `carne-leao` do CT-004 ganhou `periodo: "2026-11"` em `dossies.yaml`, e a versão da carga do #11 muda.

## Consequências

- O Verificador compara esperado × recebido com fatos do mesmo formato, cada um com proveniência.
- O formato real do e-CAC ainda não foi visto. O parser segue o layout público, que não foi conferido com relatórios reais, e o PDF real vai calibrá-lo (como o Treinamento indica, os exemplos são prints). Layout diferente vai para revisão; nada é chutado.
