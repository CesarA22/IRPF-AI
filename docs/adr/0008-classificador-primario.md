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
   - Sem ele, valem as regras de título (`regras.yaml`). As regras olham só o cabeçalho, em maiúsculas, sem acento e só com letras, dígitos e espaço: o título vale nas 12 primeiras linhas não vazias, e a exclusão nas 20 (a evidência contra o tipo vai mais longe que a a favor).
   - Padrão de título é título. Frase que o corpo de outro documento costuma citar não entra: a matrícula citada antes do Registro de Imóveis, o saldo devedor em 31/12, o campo de contribuições à previdência complementar do informe de PJ.
   - Uma regra pode excluir um tipo. Exemplo: "Extrato do financiamento" e "Extrato de conta de empréstimo" não são extrato bancário.
   - Termo genérico exige contexto fiscal. "Relação de pagamentos" ou "de arrecadações" só é relação de DARFs com DARF, e-CAC ou Receita Federal por perto; "Relação de pagamentos de mensalidades escolares" não é. O DARF individual usa o mesmo critério na exclusão.
   - Mais de um tipo no título é ambiguidade, e a ambiguidade gera abstenção com os candidatos, nunca uma escolha, nem pela posição do título (o desempate por posição das regras-2 saiu nas regras-3: na dúvida, abstenção). Isso vale também quando o título aponta outro tipo além do extraído.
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
     - Rótulo de terceiro (fiador, avalista, procurador, representante, administradora, imobiliária, corretor, testemunha, interveniente, anuente; #123) conta como rótulo, mas não dá papel. Com um termo de terceiro até quatro palavras antes, o rótulo de papel inteiro é de terceiro ("representante legal da empresa locatária"), também quando ele fica em aberto na linha de cima. Quem vem depois de "representado por" ou "na pessoa de" representa a parte e não tem o papel dela. O membro qualificado como terceiro logo depois do token ("Locatário: T (fiador)", "T, na qualidade de fiador") também fica sem papel, e o rótulo de terceiro inacabado na linha de cima ("Representante do") vale junto com o da linha de baixo. Em "Locatário: T - Fiador: X", o fiador é o X.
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
       - campo que diz que o locatário falta ("não informado") não decide nada;
       - o campo termina no primeiro rótulo de terceiro, mesmo sem dois-pontos ("representada por" inclusive), e o identificador qualificado logo depois como terceiro ("X (fiador)") não conta;
       - campo com rótulo de terceiro ("Representante do locatário:") não é o do locatário, nem quando o rótulo quebra de linha;
       - sem identificação do locatário, ficam a 3, a 4 e a 9: nunca uma só por rótulo de terceiro;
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
   | DARF | 13 se o código é 4600 ou 6015 (V05 do seed); 8 se é 0190 ou 0246 (o restante da V03); 12 se o período é de dezembro e o pagamento é em janeiro do ano seguinte (fevereiro em diante não conta, como no gabarito do #120; no texto sem extração, vale a data de arrecadação explícita e, sem ela, a de pagamento; o rótulo inteiro conta, e prazo, limite, vencimento, previsão e agendamento antes ou logo depois da data não são liquidação, porque o vencimento do carnê-leão de dezembro cai em janeiro; e todas as liquidações precisam ser de janeiro). Outro código (ex.: 0211, quota do exercício anterior) não é evidência |
4. **Pasta.** A pasta vem do `TipoDocumento.pasta` do Grafo 1, que tem origem no seed privado. Ela nunca é gravada no git, no relatório nem no JSON da avaliação.
5. **Proposta.**
   - A proposta sai sempre com `status=proposto`.
   - A justificativa é feita de frases fixas.
   - As fontes são refs `Label:chave` (ADR 0002), por exemplo `TipoDocumento:TD-DARF` e `SecaoDeclaracao:8`.
   - A evidência é o par página e linha da regra que casou.
   - Nenhum trecho do documento entra na proposta: mesmo pseudonimizado, o texto carrega nome, endereço e valores.
   - A confiança é ordinal por camada na v0: 0,95 para Extrator com extração `ok`, 0,90 para título e 0,85 para Extrator em revisão. A calibração virá das confirmações.
   - Seção fora do escopo (14) aparece sinalizada.
6. **Contrato do `:Documento`** (`graph/classificacao.py`, `agents/classificador/gravacao.py`):
   - **Extrator:** grava só `tipo_extraido`, `extracao_*` e `extraido_em` (ADR 0009).
   - **Classificador, na proposta:** grava `tipo_codigo`, `secoes`, `pasta`, `classificacao_status = 'proposto'`, `classificacao_camada`, `classificacao_confianca`, `classificacao_versao`, `classificacao_justificativa` (frases fixas), `classificacao_fontes` (refs do Grafo 1), `classificacao_fora_do_escopo` e `classificado_em`.
   - **Classificador, na abstenção:** `classificacao_status = 'abstencao'`, com `classificacao_motivo` (frase fixa) e `classificacao_candidatos`. `tipo_codigo`, `secoes` e `pasta` vão como nulo e saem do nó, de modo que uma abstenção nunca deixa a proposta anterior de pé. A abstenção fica visível para a tela como "precisa revisão humana".
   - **Decisão do consultor fica:** a proposta só reescreve proposta ou abstenção. Reprocessar um documento `confirmado` ou `corrigido` não desfaz a decisão.
   - **Confirmação:** grava `classificacao_status = 'confirmado'`, `confirmado_por` (o usuário da sessão) e `confirmado_em`. Ela só vale para a proposta que o consultor viu: o corpo traz o tipo e as seções, e se a proposta mudou no meio do caminho nada muda (409). Abstenção não se confirma: corrige-se.
   - **Correção:** grava o tipo e as seções do consultor, a `pasta` do tipo pela taxonomia aprovada, `classificacao_fora_do_escopo` recalculado pela taxonomia (a 14 volta sinalizada), as refs da decisão em `correcao_fontes`, `classificacao_status = 'corrigido'`, `confirmado_por` e `confirmado_em`. A justificativa e as fontes da proposta ficam como estavam, para auditoria e aceite. A primeira decisão guarda `tipo_proposto` e `secoes_propostas` (nulos numa abstenção), e uma correção seguida não apaga a proposta original. `classificacao_camada` e `classificacao_confianca` ficam como estavam, para a métrica por camada.
   - **Escopo:** o Classificador só toca documentos com `recebido_via = 'ingestao'`. A declaração anterior (#80) já nasce tipada pela carga do Garimpo.
   - **Forma de gravação:** sempre `SET +=` ou `SET` de propriedade, nunca a troca do mapa (o nó tem propriedades do Forja, do Garimpo e do Sinapse). Nada do texto do documento vai para o nó.
   - **Concorrência:** cada escrita trava o nó (`SET` e `REMOVE` de uma propriedade reservada) logo depois de achá-lo, e só então lê status, tipo e seções. Escritas no mesmo documento se serializam. Uma confirmação desatualizada dá 409, o reprocessamento não desfaz a decisão, e duas correções seguidas guardam a proposta original. Os testes de integração cobrem as três ordens com duas transações reais e falham sem a trava.
   - **Gancho do pipeline do Extrator** (ADR 0009, `gancho(engine, graph)`): no mesmo laço, depois da extração, relê as páginas da ingestão, classifica com os membros do dossiê (`graph.membros`) e grava por `hash`. A taxonomia aprovada é lida uma vez por lote. Um erro do Classificador fica no gancho (log sem PII) e o documento fica sem proposta: a extração segue.
   - **Rotas** (sessão; mutação com CSRF): `GET /v1/documents/{id}/classificacao`, com o estado atual (tipo, seções, pasta, `fora_do_escopo` e as fontes da decisão) e a `proposta` original separada; `POST .../classificacao/confirmacao` e `POST .../classificacao/correcao` com `{tipo_codigo, secoes}`; `GET /v1/classificacao/aceite`. O tipo corrigido precisa estar na taxonomia aprovada (422), e as seções vão de 1 a 14, sem repetição.
   - **Métrica de aceite** (`aceite.py`), só sobre os decididos e em código: **aceite estrito** (mesmo tipo e mesmas seções), **tipo aceito**, recall e precisão por seção, aceite por camada e **abstenções resolvidas** (sem proposta, fora do aceite). Ela mede concordância com o consultor, não verdade, e é a régua do escritório quando as 16 declarações entrarem.
7. **Medição** (`evals/classificador/`):
   - São três conjuntos sintéticos (seção 8), que cobrem os 31 tipos do seed: o **original do #111**, com 43 cenários (129 docs); o de **desenvolvimento**, com 144 cenários (432 docs: lote 1 com 51 e lote 2 com 93, escrito à parte); e o **holdout**, com 62 cenários (186 docs). Cada cenário gera 3 variantes:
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
   - **O holdout só é medido nos marcos** (ajuste de método do Maestro em 22/12): no fechamento de um PR de regras e antes de uma demo, no máximo uma vez por PR. Medir depois de cada commit de regras vaza o conjunto pela seleção (escolhe-se o que manter pelo resultado, mesmo sem olhar os casos).
     - `python -m evals.classificador` não mede o holdout. O relatório mostra o último marco registrado e quantas vezes o holdout já foi medido.
     - Só `--holdout-marco "<marco>"` mede, e acrescenta a medição ao registro versionado `conjuntos/holdout_medicoes.yaml`, só com números agregados.
     - O CLI impõe uma medição por marco: antes de ler o conjunto, consulta o registro e, se o marco já foi medido, recusa com saída diferente de zero sem ler o holdout. Repetir só com `--forcar` e `--justificativa`, que vai ao registro com a contagem de leituras do marco.
     - Até a regra, o holdout foi medido 11 vezes (reconstituídas no registro). A calibração real vem do gabarito das 16 declarações.
   - Comando: `uv run python -m evals.classificador`. Com `--grafo`, a avaliação usa a taxonomia do ambiente, com as pastas.

## Dados (seed versionado, sem seed privado)

**Rodada 3 (regras-3, conservadora).** Princípio do Maestro: na dúvida, abstenção; proposta errada custa mais que abstenção. As mudanças saíram só do desenvolvimento e do princípio, sem olhar o holdout, e o holdout foi medido UMA vez, depois do commit:

| Conjunto | Docs | Estrito | Cobertura | Tipo correto | Propostas erradas | Abstenções |
|---|---:|---:|---:|---:|---:|---:|
| Original do #111 (congelado) | 129 | 88,4% | 95,3% | 95,3% | 0 | 6 |
| Desenvolvimento (lotes 1 e 2) | 432 | 80,1% | 90,5% | 98,1% | 0 | 8 |
| **Holdout (congelado)** | 186 | **61,8%** | 72,6% | 80,1% | 11 | 26 |

**A meta não foi atingida, e as 11 propostas erradas do holdout continuaram 11.**

- O que mudou: fim do desempate por posição; título só nas 12 primeiras linhas; saída dos padrões que nunca decidiram um documento do próprio tipo e casavam no corpo de outros; DARF de dezembro na 12 só pago em janeiro; rótulos de terceiros no papel (#123).
- Na rodada 1 do Coruja (#129), os padrões genéricos de uma frase passaram a exigir contexto: comprovantes de pagamento (fiscal), plano familiar (saúde), extrato mensal (conta), instituição de pagamento (extrato), plano de benefícios (previdência), confirmação de dados (IR ou cadastro) e CCB (crédito). Isso não custou nada no desenvolvimento e custou duas propostas certas no holdout (62,9% → 61,8%, 24 → 26 abstenções). É a troca que o princípio pede: um PIX, um plano de telefonia ou um extrato do INSS deixam de receber tipo com confiança 0,9.
- Contrafactual no desenvolvimento (o tipo verdadeiro sem regra, como um layout desconhecido): os chutes caíram de 9 para 3 em 432. Os 3 que sobram são a escritura de doação (#112).
- PDFs sintéticos do Extrator (#120), sementes 7, 11 e 31: 100% exatos. Antes, os informes de PJ abstinham pelo campo de previdência e 4 DARFs de dezembro pagos em fevereiro ou março recebiam a 12 (Lince).
- No holdout, as abstenções foram de 22 para 24 e o estrito ficou igual. Os erros que restam ali não vêm dos mecanismos que o desenvolvimento mostra, e só um conjunto novo, olhável caso a caso, ou o gabarito real das 16 declarações mostra de onde vêm.

**Rodada 2 (regras-2).** As regras foram desenvolvidas no lote 2, escrito à parte, e o holdout foi medido UMA vez, depois do commit das regras:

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
