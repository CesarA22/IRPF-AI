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
     - A soma das linhas confere com o total impresso.
     - A chave do produto é sem acento (`saldo:poupanca:atual`).
     - O número da conta não é extraído: não serve ao IRPF e é dado pessoal.
   - **Recibo de saúde ou instrução:** texto livre, lido pela frase (as linhas unidas, com cada posição mapeada de volta à sua linha para a proveniência).
     - Campos: pagador, valor, beneficiário (paciente ou aluno; ausente, é o próprio pagador), prestador, data e natureza.
     - O prestador é o CNPJ do recibo ou, sem CNPJ, o CPF que não é o do pagador nem o do beneficiário.
     - A natureza (`saude` ou `instrucao`) vem do texto depois de "referente". Ambígua ou ausente, vai para revisão.
     - A busca de CPF em dígitos ignora o hexadecimal dos tokens.
   - O valor fica no fim da linha. Quando o rótulo quebra em várias linhas, o valor está numa das seguintes, e a leitura para antes do próximo item.
     - O marcador de item vale com ou sem espaço depois do separador (`02.Contribuição`), sem confundir com dinheiro ou data.
     - O valor é lido inteiro (`18000,50` ou `18.000,50`, nunca o sufixo), com o sinal preservado (`-R$ 18.000,50`).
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
     - armadilhas: DV inválido, soma que não fecha, ano ou período fora do ano-calendário, OCR ruim;
     - CPF e CNPJ derivados de chaves e mantidos só em memória.
   - **Avaliador** (`pipelines/avaliacao_extrator.py`, `pipelines extrator-avaliar`): simula a ingestão (pdfplumber e pseudonimização com chave de avaliação) e mede o acerto por campo, contra a meta de 95% ou mais nos grupos numérico e de identificação. Cada armadilha precisa ir para revisão.

## Dados

Com 30 documentos limpos por tipo, nas sementes 7, 11 e 23:

- os 4 tipos tiveram 100% de acerto nos grupos numérico e de identificação;
- nenhum documento limpo foi para revisão;
- as 19 armadilhas foram para revisão.

A medição achou dois defeitos antes do commit, e os dois viraram testes:

- a chave de produto com acento (`poupança`) não batia;
- 11 dígitos seguidos dentro do hexadecimal de um token pareciam CPF cru.

O número mede o parser contra o layout que ele conhece, não o mundo real. O acerto real sai das declarações e dos documentos anonimizados, e é com eles que se calibra.

## Próximos passos

1. Integração com o `db.documentos` do #5, quando ele entrar no `dev`. A carga no Grafo 2 grava `FatoFiscal` e `Saldo` (`fonte_dado = documento`) com `EXTRAIDO_DE {pagina, trecho, confianca}`, e no `:Documento` grava `tipo_codigo`, `extracao_status` e `extraido_em`.
2. O fallback LLM real, quando houver crédito.
