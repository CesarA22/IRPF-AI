# ADR 0013: Privacidade do retrato público (link compartilhado)

- Status: aceito (rodada dirigida do #194, decisão do Maestro em 23/12/2026).
- Participantes:
  - Forja (implementação em `src/irpf_ai/api/publico.py`);
  - Lince (revisão e reproduções);
  - Vitral (a página pública, #186);
  - Maestro (decisões).
- Contexto:
  - O link público (#59) mostra a conversa a quem tem o token, sem sessão. O retrato é montado e **congelado** na criação.
  - A máscara de nome veio do #107 e do #125, que deixavam a palavra comum em claro fora de posição de nome. A #183 juntou as partes seguidas num `[nome]` só, e a #192 acrescentou as variantes de apóstrofo, hífen e espaço.
  - O #194 mostrou que a exceção de palavra comum virava um jogo de casos. A cada rodada aparecia uma grafia nova que deixava o sobrenome em claro: crase, travessão, U+2011, colado a um `[nome]` já gravado.
  - Além disso, os links criados antes de uma correção continuavam saindo com o vazamento antigo.

## Decisão

1. **Eco de nome sem exceção.**
   - No retrato público, toda palavra igual a uma parte de nome ecoada das perguntas da conversa vira `[nome]`, **mesmo que seja palavra comum**.
   - A comparação é na forma normalizada: NFKC, casefold, sem acento, e as variantes de apóstrofo, hífen e espaço unificadas.
   - Vale com hífen comum, U+2010, U+2011, meia-risca, travessão, crase e colado a um `[nome]` já gravado.
   - A palavra composta por hífen ou apóstrofo com uma parte assim sai inteira (`fulano-salas` vira `[nome]`; a elisão fica, `d'[nome]`).
   - Consequência aceita: numa conversa sobre "Custódia Fontes", "fontes pagadoras" vira `[nome] pagadoras`.
   - O controle "Duas salas e três casas têm seguro" fica em claro só numa conversa em que ninguém se chama Salas nem Casas.
2. **A normalização serve para comparar, não para delimitar a palavra.**
   - Na busca das palavras, só liga letras o apóstrofo (U+0027, U+2019, U+2018, U+02BC) e o hífen (U+002D, U+2010, U+2011) que estão entre letras.
   - A crase e o acento agudo solto delimitam código; a meia-risca e o travessão separam.
3. **Códigos do domínio por lista exata.**
   - Os códigos de TipoDocumento, TipoItem, Verificacao e DARF do seed ficam em `codigos_do_dominio`, em `api/nao_nomes.yaml`. Um teste confere a cópia contra `data/seed`, porque a imagem da api não leva o seed.
   - A lista é comparada contra o token ORIGINAL inteiro, e esses códigos nunca recebem máscara.
   - Nada é liberado pelo formato: maiúscula com hífen fora da lista é conferida como qualquer palavra.
4. **Forma de nome, além dos ecos** (do #125, na resposta e nas citações): sai também o que tem forma de nome, mesmo sem eco:
   - a palavra com maiúscula depois de pista de pessoa;
   - a sequência de 2+ palavras com maiúscula;
   - a palavra com maiúscula ao lado de um token mascarado, e o `[nome]` gravado conta como token.
   A expressão exata ("Imposto de Renda"), as palavras funcionais, as siglas e os códigos ficam fora dessa regra. No título e no resumo da pergunta, só os ecos saem, porque a caixa de título não é nome.
5. **Máscara vigente na leitura.**
   - O `GET /v1/compartilhados/{token}` passa o retrato GRAVADO pela máscara atual (`retrato_vigente`), como a projeção do #177. O gravado não muda.
   - A leitura só **substitui** por marcadores: nunca regenera nem troca conteúdo. O título gravado sai como está, só mascarado.
   - As perguntas da conversa, inclusive as de turnos fora do retrato (em erro, ou feitas depois do link), servem só como **fonte de ecos**, nunca como conteúdo.
   - No retrato que a máscara vigente monta, a leitura não muda nada (os testes do retrato conferem isso em todos os casos).

6. **Número e pseudônimo por BLOCO visível** (#193; decisões do Maestro na rodada dirigida e na rodada 4 do #186, iguais na API e no web).
   - **Onde vale:** só o conteúdo da resposta do assistente é markdown. Título, pergunta, texto, ref e label das citações são texto plano, e o web os mostra como vieram.
   - **Unidade:** o bloco visível (parágrafo, título, item de lista, célula, bloco de código), lido pelo markdown-it-py no servidor.
     - O texto visível atravessa os nós inline (negrito, itálico, riscado, código, link, entidade decodificada, escape resolvido).
     - O item numerado começa pelo número que o navegador escreve ("529. ...").
     - Os atributos (endereço e título de link e de imagem, info do bloco de código) também são conferidos.
   - **Duas vistas** (princípio do Maestro nos bloqueantes do #210): como a API devolve o markdown cru no JSON, cada bloco é conferido pelo texto visível (a) e também pelo TEXTO-FONTE inteiro do bloco (b).
     - A vista (b) tem percent-encoding e entidades decodificados e os invisíveis removidos.
     - Ela vê o destino de link e de referência, as cercas e o conteúdo de código multilinha.
     - O que o parser descarta ou esconde também é conferido, e sai: a definição de referência (mesmo em várias linhas), a célula excedente de tabela legada e a linha sem bloco.
     - O número do item é o que o navegador escreve (início da lista + posição), no primeiro bloco do item, título inclusive.
   - **Saída GERADA DE NOVO** (princípio do Maestro nos bloqueantes da rodada 2 do #210): quando qualquer vista marca o bloco, a saída dele não é editada, e sim gerada de novo.
     - O bloco vira um parágrafo de texto plano sem sintaxe de markdown: sem marcador de lista nem número escrito, sem link, sem cerca de código, sem tabela (a tabela com célula marcada vira um parágrafo por célula).
     - Toda URL do bloco, como link ou escrita como texto, codificada ou não, vira `[link]` inteira.
     - O texto sai decodificado (percent-encoding, entidades) e sem invisíveis, e a máscara é aplicada nele; assim a parte codificada que gerou a sequência proibida sai inteira.
     - O número escrito do item de lista e o que o navegador escreve entram no texto como algarismos. Se algum deles completa o número, é mascarado junto e a lista perde a numeração.
     - A passada se repete até a saída ficar estável, porque partir uma lista muda o número que o navegador escreve nos itens seguintes.
     - O escape é conferido relendo o resultado.
     - O item numerado sai da lista, para o número não voltar.
     - Nenhuma substituição parcial no markdown cru; só a troca atômica dos ids pessoais por apelido vem antes.
   - **Números:** a unidade é a sequência MÁXIMA de algarismos, com até 3 separadores entre um e o seguinte.
     - Separador é qualquer caractere que não seja letra, algarismo nem vírgula; cada sequência de espaços conta como um.
     - A marca de HTML escrita como texto e a entidade são transparentes, e os algarismos de dentro delas não contam.
     - 11 algarismos viram `[CPF]`, 14 `[CNPJ]` e 12 ou mais `[número]`; o dígito verificador não importa.
     - O rótulo já trocado vale por algarismo: ligado a algarismo, vira `[número]`.
   - **Fixtures:** as mesmas nos dois lados, em `data/seed/privacidade/retrato_publico_casos.json`.

## Consequências

- Na dúvida, mascara: o retrato público pode mostrar mais `[nome]` do que o necessário, inclusive em termo fiscal e em link antigo relido.
- Isso vale **só no retrato público**. O chat privado continua mostrando o texto como é.
- Um código novo no seed exige atualizar `codigos_do_dominio`, e o teste de sincronia barra o esquecimento no CI. Um código do seed privado não está na lista e é conferido como palavra.
- A leitura do link faz mais uma consulta (as perguntas da conversa) e aplica a máscara a cada requisição. Medido: de 16 a 55 ms na primeira leitura de 5 a 20 turnos, com cache das máscaras de texto.
- Falsos positivos aceitos, só no retrato público: telefone com DDD vira `[CPF]`; anos seguidos sem vírgula ("2021 2022 2023") e período com hífen viram `[número]`; o bloco mascarado perde a formatação.
