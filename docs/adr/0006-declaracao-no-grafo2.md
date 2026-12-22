# ADR 0006: Declaração de Ajuste Anual no Grafo 2 (#18, parte 2)

- Status: proposto
- Data: 2026-12-22
- Contexto: issue #18. O parser determinístico (#72) já lê a impressão da declaração e a valida pelos totais. Esta parte leva ao Grafo 2 as declarações com status `ok`. A declaração do exercício anterior passa a servir de referência para o Verificador conferir saldos de abertura (V09).

## Decisões

1. **Só `ok` carrega.** `revisao` e `sem_texto` levantam `NaoCarregavelError` antes de qualquer plano. A CLI responde, por arquivo, `carregado: false` e o motivo, sem CPF, nome nem valor.
2. **Um `Dossie` por titular e exercício**, com id `DEC-<exercício>-<pessoa>`, `status = referencia` e `origem = declaracao`. A pessoa é o id sintético do #11 ou os 16 primeiros caracteres do pseudônimo. Uma retificadora do mesmo titular e exercício substitui a anterior: o último PDF carregado vence. O arquivo vira um `Documento` (`TD-DECLARACAO-ANTERIOR`, chave = sha256 do PDF) que `INTEGRA` o dossiê e fica `EM_NOME_DE` do titular.
3. **Pessoas:**
   - A pessoa física entra pelo HMAC do CPF (`id_pseudonimo`).
   - No modo sintético (`--sinteticas`), a chave é o id estável do #11 (`SINT-PF-<chave>`). Todo CPF precisa ser de uma pessoa de `dossies.yaml`, senão a declaração é recusada: assim, dado real nunca entra marcado como sintético.
   - O nome de pessoa física nunca entra; o beneficiário PF de um pagamento entra só pelo pseudônimo.
   - Do dependente fica só o código da relação, em `DEPENDENTE_EM {codigo}`. A data de nascimento fica de fora.
4. **Guarda de PII antes do plano:**
   - Nenhum texto que iria para o grafo pode conter CPF, nem formatado nem em 11 dígitos com DV válido.
   - Nenhum texto pode conter o nome do titular, completo ou primeiro mais último nome. O nome é lido pelo parser só em memória (fora do `repr`).
   - Sem nome lido, a declaração é recusada, porque não há como provar a ausência.
5. **Vocabulário por tabela versionada** (`data/seed/declaracao/mapeamento.yaml`, conteúdo público):
   - O grupo e o código da ficha de bens viram `TipoItem` pela regra mais específica (exterior > código > grupo).
   - Bem sem tipo no núcleo entra com `tipo_codigo` nulo e é contado como candidato a tipo novo. Não se inventa tipo.
   - Toda dívida é `TI-DIVIDA-FINANCIAMENTO` (passivo).
   - País: o código e o nome impressos precisam concordar com a tabela. Desacordo ou código ausente recusa a declaração.
6. **Saldos dos dois anos** (31/12 do ano-calendário anterior e do atual), com `base = custo` e `fonte_dado = declaracao`, iguais aos do #11 e aos que `checks/complexidade` filtra. O "base=declarado" do pedido é este `fonte_dado`. `EXTRAIDO_DE {pagina, confianca: 1.0}` liga cada saldo e cada fato ao documento; a confiança é 1,0 porque o texto vem do programa, não de OCR.
7. **Fatos fiscais:**
   - `rendimento_tributavel_pj`: valor, imposto retido, previdência e 13º, com `CONTRAPARTE` para a PJ.
   - `pagamento_dedutivel`: código da Receita e parcela não dedutível, com `CONTRAPARTE` para a PJ ou para a PF por pseudônimo.
   - `pagamento_divida`: valor pago no ano, quando maior que zero.
   - A dívida também é `ItemPatrimonial` passivo com os dois saldos, como no #11, para entrar nas métricas de complexidade.
8. **Chaves por conteúdo, não por ordem:**
   - O item usa grupo, código e o hash da discriminação.
   - O rendimento usa o CNPJ da fonte.
   - O pagamento usa o código mais a chave do grafo da contraparte (CNPJ ou pseudônimo, nunca o CPF).
   - Repetição ganha sufixo.
   - Retirar um bem não renumera os outros, e um vínculo externo nunca passa a apontar para outro item.
9. **Dono explícito `carga = declaracao`**, com guardas e varredura só dentro do dossiê:
   - Aborta se um nó desta carga já existe com outra origem: marca de outra carga, ou sem marca e nunca retirado por esta. É o caso, por exemplo, do mesmo PDF já ingerido por outra via.
   - Aborta se a mesma chave existe no outro escopo (real ou sintético).
   - Pessoas e empresas são compartilhadas: `MERGE ... ON CREATE` e nunca são regravadas. Se outra carga (o #11) assumir uma delas, a marca sai.
   - Nó que saiu da declaração perde as relações desta carga. Se ainda tem vínculo de outra carga, fica sem a marca (`retirado_de`); senão, é apagado. Na reinclusão, o `SET =` limpa as marcas de retirada.
10. **Convivência com o #11:**
    - As varreduras do sintético passam a apagar só nós e relações sem marca `carga` (o #11 não tem marca).
    - `comandos_merge` com `dono` regrava `r.carga` depois do `SET`, que com `substituir` a apagava.

## Dados

As 8 declarações sintéticas de exercício anterior geradas a partir dos dossiês do #11 (`declaracoes --sinteticas --gerar`) saem todas com status `ok`. Elas resultam em:

- nós: 8 `Dossie`, 8 `Documento`, 27 `ItemPatrimonial`, 54 `Saldo` e 6 `FatoFiscal`;
- relações: 60 `EXTRAIDO_DE`, 54 `TEM_SALDO`, 27 `POSSUI` e 27 `REFERE_SE_A`, além das demais.

Dois itens ficam sem `TipoItem`: são participações no exterior (grupo 03), em que não dá para inferir controle pelo código.

## Consequências

- O Verificador encontra a declaração anterior pelo titular: o `TITULAR_DE` da mesma pessoa leva ao dossiê do exercício e ao `DEC-` do exercício anterior.
- No modo real, o id do dossiê depende do pseudônimo, portanto da chave do ambiente. Por isso cada ambiente monta o seu plano.
- Pessoa ou empresa criada só por uma declaração que depois é retirada pode ficar órfã. O relatório de qualidade aponta órfãos.
- A tabela de países e as regras de bens são uma proposta: elas se calibram com as 16 declarações anonimizadas e com o escritório.
