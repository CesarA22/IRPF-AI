# ADR 0016: leitor do arquivo da declaração (.DBK) pelo leiaute do programa IRPF

- Status: aceito (#18). Leitor e testes sobre DBK sintético. A conferência com declaração digitada no programa ainda está pendente.

## Contexto

O arquivo que o programa IRPF grava (.DBK, .DEC, .BAK) é texto ASCII de largura fixa. Cada linha é um registro, e o código dele está nos 2 primeiros caracteres: `IR` header, `16` identificação, `20` resumo, `21` rendimentos de PJ, `25` dependentes, `26` pagamentos, `27` bens, `28` dívidas, `T9` trailer. Lido por código, ele dá bens, rendimentos e pagamentos sem LLM (regra 1) e serve de gabarito para o Extrator.

## Decisão

- Posições tiradas do próprio programa público: IRPF 2026 v1.5 (`IRPF2026-1.5.zip`, sha256 `ae1512c2…0057f1`), `irpf.jar` → `mapeamentoTxt.xml`, bloco `DeclaracaoTXT TipoArquivo="ARQ_IRPF"`. O bloco `ARQ_IRPFANOANTERIOR` tem larguras diferentes (16, 25, 27, 37, IR): um DBK de outro exercício precisa do leiaute daquele ano.
- No repositório fica só a tabela derivada (`dbk.py`): a largura de todos os registros e as posições dos campos lidos. O XML do programa não entra.
- O leitor devolve a mesma `DeclaracaoExtraida` do leitor de PDF, então a carga do Grafo 2 serve aos dois. `pagina` passa a ser o número da linha no arquivo.
- A validação usa o que o arquivo declara: largura de cada registro, CPF do header repetido em todo registro, quantidade por registro no `T9` e totais de bens e dívidas do registro `20`. Qualquer falha leva a `revisao`, e as divergências não citam CPF, nome nem valor.
- Os testes usam só DBK sintético, gerado com a mesma tabela (`DeclaracaoSintetica.dbk()`). A mesma declaração sintética dá os mesmos itens pelo PDF e pelo DBK.

## Hipóteses a confirmar com declaração sintética digitada no programa

1. `NR_BENEF` (26): CPF alinhado à esquerda em 14 posições ou com zeros; hoje o leitor aceita 11 ou 14 dígitos depois de `strip`.
2. `VR_BENSANT/ATUAL` e `VR_DIVIDAANT/ATUAL` (20) somam todos os registros 27 e 28.
3. `QT_TOTAL` do `T9` não é conferido até se saber se conta header e trailer.
4. Acentos: o programa grava em ASCII? O leitor decodifica latin-1 e aceita os dois.

## Próximos passos

Formato de importação do Carnê-Leão (`ARQ_IMPORTACAO_CARNELEAO`, registros 01–05) e GCAP (XML `mapeamentoXmlGCAP.xml`), registros ainda não lidos (22–24, 40/41, 84/88...) e ligação ao `plano_declaracao` da carga.
