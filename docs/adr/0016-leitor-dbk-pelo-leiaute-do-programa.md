# ADR 0016: leitor do arquivo da declaração (.DBK) pelo leiaute do programa IRPF

- Status: aceito (#18). Calibrado com DBK fictício gravado pelo próprio programa (seção Calibração).

## Contexto

O arquivo que o programa IRPF grava (.DBK, .DEC, .BAK) é texto ASCII de largura fixa. Cada linha é um registro, e o código dele está nos 2 primeiros caracteres: `IR` header, `16` identificação, `20` resumo, `21` rendimentos de PJ, `25` dependentes, `26` pagamentos, `27` bens, `28` dívidas, `T9` trailer. Lido por código, ele dá bens, rendimentos e pagamentos sem LLM (regra 1) e serve de gabarito para o Extrator.

## Decisão

- Posições tiradas do próprio programa público: IRPF 2026 v1.5 (`IRPF2026-1.5.zip`, sha256 `ae1512c2…0057f1`), `irpf.jar` → `mapeamentoTxt.xml`, bloco `DeclaracaoTXT TipoArquivo="ARQ_IRPF"`. O bloco `ARQ_IRPFANOANTERIOR` tem larguras diferentes (16, 25, 27, 37, IR): um DBK de outro exercício precisa do leiaute daquele ano.
- No repositório fica só a tabela derivada (`dbk.py`): a largura de todos os registros e as posições dos campos lidos. O XML do programa não entra.
- O leitor devolve a mesma `DeclaracaoExtraida` do leitor de PDF, então a carga do Grafo 2 serve aos dois. `pagina` passa a ser o número da linha no arquivo.
- A validação usa o que o arquivo declara: largura de cada registro, CPF do header repetido em todo registro, quantidade por registro no `T9` e totais de bens e dívidas do registro `20`. Qualquer falha leva a `revisao`, e as divergências não citam CPF, nome nem valor.
- Estrutura: um só header `IR`, sempre no início; exatamente um `16`; no máximo um `20`, obrigatório quando há bens ou dívidas; um só `T9`, sempre no fim. Duplicata é divergência e nunca sobrescreve o primeiro registro. Exercício e ano-base têm de ser os do leiaute (2026/2025).
- Campos: números só com dígitos ASCII e na largura exata; valor vazio é divergência, zero gravado é válido. CPF e CNPJ (numérico ou alfanumérico) passam pelo dígito verificador antes de ser formatados. Documento ambíguo, inválido ou incompleto vira `""`, com divergência.
- `pagina` é a linha física (1-based, CRLF ou LF), contando as linhas vazias.
- Os testes usam só DBK sintético, gerado com a mesma tabela (`DeclaracaoSintetica.dbk()`). A mesma declaração sintética dá os mesmos itens pelo PDF e pelo DBK.

## Calibração com DBK gravado pelo próprio programa

Um harness Java (fora do repositório) monta uma declaração **100% fictícia** com as classes do programa IRPF 2026 v1.5 (`DeclaracaoIRPF`, cálculo do programa ligado) e a grava como o programa grava (`ConversorObjetosIRPF2Registros` → `DocumentoAjusteTXT`). Não há tela nem controle do computador. O arquivo virou a fixture `tests/fixtures/declaracao/ficticio_irpf2026.dbk`. Os campos de máquina do header foram apagados (SO, versão do SO, JVM, endereço MAC), e o `.gitattributes` trata `*.dbk` como binário para manter o CRLF. O leitor lê esse arquivo com zero divergências. As quatro hipóteses:

1. `NR_BENEF` (26): o CPF fica alinhado à esquerda, com espaços. `IN_TIPO_CPF_CNPJ` vale 1 para CPF e 2 para CNPJ. O leitor passou a exigir que número e tipo confiram; tipo desconhecido ou número que não confere dá revisão.
2. Os totais do `20` (`VR_BENSANT/ATUAL`, `VR_DIVIDAANT/ATUAL`) são a soma de todos os registros 27 e 28. **Confirmado.**
3. `QT_TOTAL` do `T9` conta todos os registros menos o próprio trailer, header incluído. O leitor passou a conferir.
4. O programa grava em maiúsculas, ASCII, sem acentos. O leitor aceita também latin-1 (o gerador sintético grava com acentos).

## Próximos passos

Na ligação com a carga, `carga.pais_iso` exige também `pais_nome`, que o DBK não tem (só `CD_PAIS`). O primeiro bem de `completa()` resolve BR pelo PDF e daria "bem sem país" pelo DBK. Resolver pelo código e conferir com `IN_EXTERIOR`, mantendo a validação do nome impresso no PDF.

Formato de importação do Carnê-Leão (`ARQ_IMPORTACAO_CARNELEAO`, registros 01–05) e GCAP (XML `mapeamentoXmlGCAP.xml`), registros ainda não lidos (22–24, 40/41, 84/88...) e ligação ao `plano_declaracao` da carga.
