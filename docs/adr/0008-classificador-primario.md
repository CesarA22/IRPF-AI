# ADR 0008: Classificador primário v0 (#92), camada 1 determinística

- Status: proposto
- Data: 2026-12-22
- Participantes: Sinapse. Contrato do `:Documento` combinado com o Garimpo (#91) e coerente com o #101 do Forja.
- Contexto: o Marco 1 (10/01/2027) pede o Classificador primário sobre o conjunto de teste. O Classificador atribui cada documento a:
  - um `TipoDocumento`;
  - uma ou mais `SecaoDeclaracao`, via `SUBSIDIA`;
  - uma pasta 5.x.

  Ele propõe, e o consultor confirma. A meta da proposta é ≥ 90% de classificação primária correta, com relatório por seção.

## Decisões

1. **Camadas.** Esta é a camada 1, só com código determinístico. As camadas 2 e 3 entram em PR próprio e só atuam onde a camada 1 se abstém:
   - camada 2: busca vetorial nas descrições de `TipoDocumento`, quando houver embeddings;
   - camada 3: LLM com structured outputs, entre candidatos fechados, pelo disjuntor do provedor e com `CLASSIFICADOR_LLM=on|off`.
2. **Tipo** (`agents/classificador/classificador.py`):
   - Vale o layout que o Extrator reconheceu (`Extracao.tipo_codigo`), se o tipo existe na taxonomia aprovada.
   - Sem ele, valem as regras de título (`regras.yaml`). As regras olham só o cabeçalho: as 20 primeiras linhas não vazias, em maiúsculas, sem acento e só com letras, dígitos e espaço.
   - Uma regra pode excluir um tipo. Exemplo: "Extrato do financiamento" e "Extrato de conta de empréstimo" não são extrato bancário.
   - Termo genérico exige contexto fiscal. "Relação de pagamentos" ou "de arrecadações" só é relação de DARFs com DARF, e-CAC ou Receita Federal por perto; "Relação de pagamentos de mensalidades escolares" não é. O DARF individual usa o mesmo critério na exclusão.
   - Mais de um tipo no título é ambiguidade, e a ambiguidade gera abstenção com os candidatos, nunca uma escolha. Isso vale também quando o título aponta outro tipo além do extraído.
   - Os padrões usam só termos genéricos e públicos: modelos da RFB, de bancos e de cartórios.
3. **Seções** (`secoes.py`):
   - A base é o `SUBSIDIA` aprovado do tipo.
   - O título pode restringir as seções. Exemplo: a certidão de nascimento fica só na seção 2, e o acordo de alimentos fica na 2 e na 9.
   - **Papel do titular** (`papel.py`, decisão do Maestro em 22/12: antes das camadas 2 e 3). O Classificador recebe os `id_pseudonimo` dos membros do dossiê (titular e dependentes) e procura o token `<cpf:HEX64>` de cada um no texto, que a ingestão já pseudonimizou com o mesmo HMAC.
     - O rótulo do papel é procurado nesta ordem:
       1. antes do token, na linha, desde o token anterior;
       2. depois do token, só se ele qualifica o membro ("doravante denominado MUTUÁRIO", "na qualidade de DOADOR");
       3. no fim da linha anterior, depois do último token dela, se o token abre a linha e o rótulo ficou em aberto ("DOADOR:").
     - Rótulo solto depois do token apresenta a parte seguinte e não conta. Rótulo já ligado a outra pessoa na linha de cima não desce.
     - Papéis v0 (`regras.yaml`, seções dentro do `SUBSIDIA`):

       | Tipo | Papel | Seções |
       |---|---|---|
       | Escritura | vendedor; comprador | 11, 13; 11 |
       | Contrato de mútuo | mutuante; mutuário | 11; 12 |
       | Instrumento de doação | doador; donatário | 10; 5 |
       | Informe de aluguéis | locador; locatário | 3, 4 e 9; 9 |

     - No informe de aluguéis, o **campo** do locatário decide a seção do locador:
       - o campo vai do rótulo ao próximo rótulo de campo, e a linha seguinte o continua quando não abre outro campo;
       - pseudônimo de CPF de fora do dossiê leva à seção 4, e CNPJ com dígito verificador válido, à 3;
       - identificador da administradora ou do fiador não conta;
       - a 9 (taxa de administração, conforme a tabela de seções da proposta) fica, e a dúvida está registrada na #112.
     - Dois membros em papéis diferentes somam as seções: numa doação do titular ao dependente, a proposta vai para a 5 e a 10.
     - A evidência é o papel, a página e a linha; o token e o texto não saem.
     - Tudo é comparação em código, sem LLM.
   - A ordem é: `SUBSIDIA`, título, papel, campos.
   - Com a extração `ok`, os campos refinam as seções. Uma seção com regra de campo fica se há evidência e sai se não há. Se nenhuma seção sobra, volta o `SUBSIDIA` inteiro.
   - Restrição e refino nunca acrescentam seção fora do `SUBSIDIA`.
   - Toda proposta tem ao menos uma seção. Um tipo cujo `SUBSIDIA` está só proposto ou rejeitado (ou cuja seção foi rejeitada) gera abstenção, com o tipo como candidato.
   - As regras v0 seguem a tabela de seções da proposta: a seção 8 inclui os informes com imposto retido, e a 12 inclui os DARFs e o carnê-leão de dezembro pagos em janeiro. Elas são hipóteses a validar com o ponto focal:

   | Tipo | Regra |
   |---|---|
   | Informe de PJ | 3 se rendimentos tributáveis > 0; 5 se lucros e dividendos > 0; 6 se 13º > 0; 8 se IRRF > 0 (inclusive o do 13º) |
   | Informe financeiro | 5 se isentos > 0; 6 se exclusivos > 0; 8 se IRRF > 0; 11 se algum saldo > 0 |
   | DARF | 13 se o código é 4600 ou 6015 (V05 do seed); 8 se é 0190 ou 0246 (o restante da V03); 12 se o período é de dezembro e o pagamento é do ano imediatamente seguinte (dois anos depois não conta). Outro código (ex.: 0211, quota do exercício anterior) não é evidência |
4. **Pasta.** A pasta vem do `TipoDocumento.pasta` do Grafo 1, que tem origem no seed privado. Ela nunca é gravada no git, no relatório nem no JSON da avaliação.
5. **Proposta.**
   - A proposta sai sempre com `status=proposto`.
   - A justificativa é feita de frases fixas.
   - As fontes são refs `Label:chave` (ADR 0002), por exemplo `TipoDocumento:TD-DARF` e `SecaoDeclaracao:8`.
   - A evidência é o par página e linha da regra que casou.
   - Nenhum trecho do documento entra na proposta: mesmo pseudonimizado, o texto carrega nome, endereço e valores.
   - A confiança é ordinal por camada na v0: 0,95 para Extrator com extração `ok`, 0,90 para título e 0,85 para Extrator em revisão. A calibração virá das confirmações.
   - Seção fora do escopo (14) aparece sinalizada.
6. **Contrato do `:Documento`** (gravação no próximo PR, junto do endpoint de confirmação):
   - **Extrator:** grava só `tipo_extraido`, `extracao_status` e `extraido_em`.
   - **Classificador, na proposta:** grava `tipo_codigo`, `secoes`, `pasta`, `classificacao_status` (`proposto`, `confirmado` ou `corrigido`), `classificacao_camada`, `classificacao_confianca` e `classificado_em`.
   - **Classificador, na confirmação:** grava `confirmado_por` e `confirmado_em`. Numa correção, preserva `tipo_proposto` e `secoes_propostas`, para a métrica de aceite.
   - **Escopo:** o Classificador só toca documentos com `recebido_via = 'ingestao'`. A declaração anterior (#80) já nasce tipada pela carga do Garimpo.
   - **Forma de gravação:** sempre `SET +=` (o nó tem propriedades do Forja, do Garimpo e do Sinapse).
7. **Medição** (`evals/classificador/`):
   - São três conjuntos sintéticos (seção 8), que cobrem os 31 tipos do seed: o **original do #111**, com 43 cenários (129 docs); o de **desenvolvimento**, com 51 cenários (153 docs); e o **holdout**, com 62 cenários (186 docs). Cada cenário gera 3 variantes:
     - limpo;
     - minúsculas e sem acento;
     - capa, com título quebrado na segunda página.
   - O gabarito vem do cenário, nunca das regras, para a avaliação não ficar circular. Ele traz as seções em que o documento seria usado e a pasta do tipo.
   - Cada documento cai numa destas situações:
     - **exato:** tipo, pasta e seções iguais ao gabarito;
     - **cobre:** todas as seções do gabarito estão na proposta, com alguma a mais;
     - **seção faltando**;
     - **errado**;
     - **abstenção**.
   - Contam dois acertos:
     - o **estrito** conta só os exatos;
     - o **por cobertura** conta os exatos e os que cobrem: o consultor só desmarca seção.
   - **A meta de 90% vale pelo acerto estrito** (decisão do Maestro em 22/12: a proposta fala nas "seções em que o documento foi usado na declaração entregue"). O relatório mostra os dois.
   - A precisão por seção conta no denominador toda proposta que traz a seção, inclusive as de tipo errado.
   - O relatório diz em quantos casos a pasta foi conferida (cobertura parcial do seed privado aparece como tal).
8. **Integridade da métrica** (regras do Maestro em 22/12, `conjuntos.py`):
   - **Toda mudança de gabarito** vai em commit próprio, com a justificativa caso a caso (por que o anterior estava errado), e é revisada à parte. Regerar um conjunto congelado conta como mudança de gabarito.
   - **Três conjuntos, sempre no relatório:**
     - **original do #111** (`conjuntos/original_pr111.json`, congelado): gerador, cenários e gabarito do squash `b735838`, só com os membros do dossiê acrescentados;
     - **desenvolvimento** (`cenarios.yaml`): cresce com o trabalho e pode ser olhado caso a caso;
     - **holdout** (`conjuntos/holdout.json`, congelado).
   - **O holdout:**
     - os cenários (`conjuntos/holdout_cenarios.yaml`, 62, dois por tipo) foram escritos por um agente separado, sem acesso às regras, aos cenários de desenvolvimento nem aos testes, só com a taxonomia pública do seed;
     - o gabarito traz a justificativa de cada caso;
     - as variantes saíram da semente própria 20270110.
   - **A meta só é declarada atingida com ≥ 90% de acerto estrito no holdout.**
   - O holdout aparece só agregado (resumo e tabela por seção). Ajustar regra por causa de um caso dele o invalida, e aí é preciso escrever outro, à parte.
   - Comando: `uv run python -m evals.classificador`. Com `--grafo`, a avaliação usa a taxonomia do ambiente, com as pastas.

## Dados (seed versionado, sem seed privado)

**Rodada 2 (regras-2, `b4a194a`).** As regras foram desenvolvidas no lote 2, escrito à parte, e o holdout foi medido UMA vez, depois do commit das regras:

| Conjunto | Docs | Estrito | Cobertura | Tipo correto | Propostas erradas | Abstenções |
|---|---:|---:|---:|---:|---:|---:|
| Original do #111 (congelado) | 129 | 88,4% | 95,3% | 95,3% | 0 | 6 |
| Desenvolvimento (lotes 1 e 2) | 432 | 79,4% | 89,8% | 97,2% | 0 | 12 |
| **Holdout (congelado)** | 186 | **62,9%** | 74,2% | 82,3% | 11 | 22 |

**A meta não foi atingida.**

- O holdout foi de 45,2% para 62,9%, o tipo correto de 58,1% para 82,3% e as abstenções de 66 para 22.
- As propostas erradas ficaram em 11 (eram 12), e são o ponto a atacar: o produto prefere a abstenção.
- O lote 2 foi medido antes de qualquer ajuste (40,5%), o que confirmou a estimativa do holdout.
- O que sobra no desenvolvimento é sobretudo seção fora do `SUBSIDIA` e convenção, assuntos que dependem do escritório (#112).

**Rodada 1 (papel do titular, sem regras-2):**

| Conjunto | Docs | Estrito | Cobertura | Tipo correto | Propostas erradas | Abstenções |
|---|---:|---:|---:|---:|---:|---:|
| Original do #111 (congelado) | 129 | 88,4% | 95,3% | 95,3% | 0 | 6 |
| Desenvolvimento (lote 1) | 153 | 92,2% | 96,1% | 96,1% | 0 | 6 |
| Holdout (congelado) | 186 | 45,2% | 53,2% | 58,1% | 12 | 66 |

**A meta não foi atingida.** No #111, a camada 1 tinha 81,4% de acerto estrito; com o papel do titular, o mesmo conjunto (congelado) chega a 88,4%.

O holdout mostra o que os outros dois escondiam: as regras de título foram escritas junto com os cenários de desenvolvimento e acompanham o vocabulário deles. Com um texto escrito por outro autor:

- 35% dos documentos ficam sem regra ou ambíguos (abstenção);
- 6,5% saem com tipo errado.

Parte da diferença vem do próprio gabarito do holdout, e não do Classificador. O autor marcou o que observou ao escrevê-lo, e isso é registrado aqui sem olhar o resultado caso a caso:

- 5 cenários (15 documentos) têm seção fora do `SUBSIDIA` do tipo, e nenhuma regra os alcança;
- o autor seguiu convenções que divergem da tabela de seções da proposta:
  - o IRRF de tributação exclusiva fica fora da 8;
  - o DARF de renda variável fica só na 13;
  - nenhum DARF vai para a 12.

  Essas convenções vão para o escritório (#112), e uma eventual mudança no gabarito do holdout segue a regra do commit próprio.

O que vem do mundo real (as 16 declarações) continua sendo a medida final.

## Próximos passos

1. Gravar a proposta no `:Documento` e criar o endpoint de confirmação ou correção (`confirmado_por`), com a métrica de aceite por seção.
2. Melhorar a camada 1 sem olhar o holdout: um novo lote de cenários de desenvolvimento escrito à parte (outro autor, sem acesso às regras) entra em `cenarios.yaml`, e o holdout congelado mede o resultado.
3. Implementar as camadas 2 e 3 para a abstenção.
4. Levar ao escritório (#112):
   - a sobreposição da escritura de doação (relações ambíguas viram uma só, decisão de 21/12);
   - a confirmação das seções por papel e das regras por campo.
