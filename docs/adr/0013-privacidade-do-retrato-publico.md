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
   - **Vocabulário do domínio** (#207): `api/vocabulario_do_dominio.yaml`, versionado, lista EXATA de termos que nunca são nome de pessoa: as siglas do glossário, os órgãos (Receita Federal) e os termos da declaração (Informe de Rendimentos, Carnê-Leão, Bens e Direitos), com os nomes do seed que a pergunta corta em trechos de uma palavra ou antes de número. O **eco de nome sempre vence** (decisão do Maestro no PR #245): na pergunta, o termo não vira eco pela regra de palavra desconhecida nem pelas de maiúscula sem pista, mas o nome reconhecido (depois de pista, como "titular Kenji Doi", ou ao lado de palavra desconhecida) vira eco mesmo com um termo do vocabulário; na resposta, o termo fica fora das regras de forma de nome, nunca do eco (regra 1). A **sigla** só vale na grafia literal em maiúsculas, com o acento que tiver, e no plural com "s" (DOI, DARF, DARFs; Doi, doi e DÓI não são sigla); os órgãos e os termos de várias palavras valem sem diferenciar caixa, sempre abaixo do eco. Nada é liberado por formato nem por ser palavra comum fora da lista. Termo de uma palavra que também seja nome ou sobrenome não entra ("Leão" só dentro de "Carnê-Leão"), e um teste confere que nenhum nome nem código do seed vira eco.
   - **Grafias do eco** (#207): o eco com elisão ou hífen gera também as grafias coladas: a do nome inteiro (`Fúlvia-Marisol` dá `fulviamarisol`; `d'Ávila-Sá` dá `davilasa`) e a da elisão de cada parte do hífen (`d'Ávila-Sá` dá `davila`). A parte de nome de 2 letras (`Sá`, também a de uma composta, menos conectivos e funcionais) sai ao lado de outra parte do nome ou de um `[nome]`, nos dois sentidos: colada, com espaço ou com os delimitadores de nome da regra 1 (hífen, U+2010, U+2011, meia-risca, travessão, crase), também depois de um conectivo (`Fulano de Sá`); e sai depois de pista de pessoa (titular, dependente, contribuinte, cônjuge). Sozinha e sem pista, fica, para "de" e "da" não saírem. O `[nome]` colado a outro `[nome]` vira um só.
   - **Expressões exatas sobrepostas** (#207): conta a união das expressões que começam em cada posição ("Manual da Receita" e "Receita Federal" em "Manual da Receita Federal").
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
     - A vista (b) é lida em TODAS as leituras: o fecho de percent-decoding (octetos em UTF-8, o inválido como U+FFFD, como o `urllib.parse.unquote`), referências de caractere (como o `html.unescape`), remoção de invisíveis, remoção do que não é caractere e NFKC, em qualquer ordem e em cadeia até não haver leitura nova. O sinal que a tela mostra onde não há caractere (U+FFFD, uso privado, código sem uso, metade de par) é lido como sinal e também como nada: o markdown põe U+FFFD no lugar do controle escrito em código, e `c&#1;pf:` chega à tela como `c`, U+FFFD e `pf:` (#207, revisão do #216).
     - As faixas proibidas de CADA leitura, inclusive as intermediárias, são levadas aos deslocamentos do original e unidas; a máscara cobre a união (rodada dirigida do #210). Assim o "%" literal antes do DV, o separador em UTF-8 codificado (`%C2%A0`, `%E2%80%8B`) e o ponto em quatro camadas não salvam o dado.
     - Sem estabilizar dentro dos limites (de leituras ou de voltas da máscara), o trecho sai `[omitido]`.
     - Ela vê o destino de link e de referência, as cercas e o conteúdo de código multilinha.
     - O que o parser descarta ou esconde também é conferido, e sai: a definição de referência (mesmo em várias linhas), a célula excedente de tabela legada e a linha sem bloco.
     - O número do item é o que o navegador escreve (início da lista + posição), no primeiro bloco do item, título inclusive.
   - **Saída GERADA DE NOVO** (princípio do Maestro nos bloqueantes da rodada 2 do #210): quando qualquer vista marca o bloco, a saída dele não é editada, e sim gerada de novo.
     - O bloco vira um parágrafo de texto plano sem sintaxe de markdown: sem marcador de lista nem número escrito, sem link, sem cerca de código, sem tabela (a tabela com célula marcada vira um parágrafo por célula).
     - Toda URL do bloco, como link ou escrita como texto, codificada ou não, vira `[link]` inteira.
     - A URL é delimitada no texto ORIGINAL, antes de decodificar (termina em espaço real, `<`, `>` ou no fim), e aplicada junto com as faixas das leituras: o número que atravessa a URL sai inteiro.
     - O trecho original que gerou a sequência proibida, em qualquer leitura, sai inteiro, inclusive a parte codificada.
     - O número escrito do item de lista e o que o navegador escreve entram no texto como algarismos. Se algum deles completa o número, é mascarado junto e a lista perde a numeração.
   - **Bloco EXCLUSIVAMENTE com nome** (decisão do Maestro no #210, depois da sonda do Farol: 8 das 41 respostas do roteiro perdiam lista e tabela só pelo `[nome]` dos nomes sintéticos do grafo):
     - Quando as faixas do bloco, em TODAS as leituras e vistas, são só `[nome]`, e nenhuma leitura tem URL, rótulo já trocado (`[CPF]`, `[CNPJ]`, `[número]`, o pseudônimo literal trocado antes do markdown) nem apelido de pessoa, a estrutura fica: marcador de lista, número do item, título e tabela, com a célula trocada no lugar.
     - Só o texto do bloco vira plano mascarado e escapado, sem formatação nem link. O nome não compõe número, endereço nem cerca.
     - Nome junto com número, pseudônimo (solto ou literal), URL ou contato: o bloco é gerado de novo, sem sintaxe, como acima.
     - A célula excedente da tabela legada sai sempre: a linha é refeita sem ela.
     - A passada se repete até a saída ficar estável, porque partir uma lista muda o número que o navegador escreve nos itens seguintes.
     - O escape é conferido relendo o resultado.
     - Nenhuma substituição parcial no markdown cru; só a troca atômica dos ids pessoais por apelido vem antes.
   - **Números:** a unidade é a sequência MÁXIMA de algarismos, com até 3 separadores entre um e o seguinte.
     - Separador é qualquer caractere que não seja letra, algarismo nem vírgula; cada sequência de espaços conta como um.
     - A marca de HTML escrita como texto e a entidade são zona: dentro dela nada corta nem conta no limite, mas algarismo é algarismo (ajuste do Vitral); o rótulo usa os algarismos de fora quando eles já são 11.
     - 11 algarismos viram `[CPF]`, 14 `[CNPJ]` e 12 ou mais `[número]`; o dígito verificador não importa.
     - O rótulo já trocado vale por algarismo: ligado a algarismo, vira `[número]`.
   - **Pseudônimo:** `<cpf:...>` com qualquer miolo até o `>`, ou `cpf:` seguido de 4 ou mais hexadecimais. Cada parte (cada letra do prefixo, os dois-pontos, cada hexadecimal) se liga à seguinte por nada ou por até 3 separadores (o que não é a-z, 0-9 nem vírgula), como os algarismos de um número: `C.P.F.: 5a3c...` e `cpf:"5a3c..."` são pseudônimos. No fim, nem letra nem algarismo colado, salvo com 8 hexadecimais seguidos (`CPF: de acordo` não é; o miolo inteiro com `xyz` colado é). A marca escrita como texto (`<i>`, o comentário, a entidade, o `%XX`) é tentada dos dois jeitos, saltada e lida, porque pode estar no meio do pseudônimo (`c<b>pf</b>:`) ou ter uma parte dele dentro; basta um caminho que o complete. É a mesma busca do web (`pseudonimo.ts`, PR #216), passo a passo e com custo linear; as fixtures comuns têm 174 casos (#207).
   - **Fixtures:** as mesmas nos dois lados. A verdade é a do web (`web/src/test/retrato-publico.casos.json`, 174 casos); a cópia da API em `data/seed/privacidade/retrato_publico_casos.json` é idêntica byte a byte, e um teste falha se divergir.

7. **Citação literal de fonte pública: a única exceção à regra de nome** (#267; decisão do Maestro em 26/12/2026).
   - **Por quê:** a rota vetorial (ADR 0002, seção 5a) responde com o texto da Receita, palavra por palavra. A máscara de nomes o mutilava: "O [nome] pago no exterior". De 868 textos citáveis, cada um com o próprio título como pergunta, 24 saíam no link como na conversa; com a exceção, são 853.
   - **O que fica fora da regra de nome:** só o que a citação traz entre aspas, que são os títulos e o texto do dispositivo, com as quebras de linha da fonte. O texto do mesmo dispositivo no painel de fontes entra na mesma regra.
   - **O que não muda:** número, pseudônimo e contato saem também da citação (regra 6). O rótulo antes das aspas ("Manual da Receita Federal (IRPF 2026), pergunta 632") segue a regra de nome, como o resto da resposta. O texto do escritório continua omitido.
   - **Na criação**, entra a afirmação montada pelo código (`origem = codigo`) que cita um dispositivo só e nada além de texto público, sem marca de proposto, numa resposta com `citacao_literal` aprovado. Sem isso, ela é mascarada inteira, mesmo citando só fonte pública. Para cada trecho literal, a mensagem do retrato guarda a ref do dispositivo e o hash (SHA-256) do texto citado. O da resposta guarda também a linha em que o item começa e um selo, que é o hash da ref, da linha e do item como foi gravado. Eles não saem na resposta pública.
   - **A exceção é da fonte, e não do texto.** Dois dispositivos podem ter o mesmo texto, e a aprovação de um não vale para o outro. No painel, cada entrada depende da própria ref; na resposta, cada item depende do dispositivo que ele cita. A linha do item vem de quem monta a resposta (`composicao.prosa_e_itens`) e é seguida a cada volta da máscara, que junta e separa linhas. A ordem das afirmações não basta, porque a que tem linha em branco no meio dá mais de um bloco de markdown. Se a resposta não é a montagem das próprias afirmações, nenhum item dela entra.
   - **Na leitura**, a exceção é conferida de novo. A rota relê no grafo os dispositivos guardados, com a mesma consulta que o agente usa na resposta. O trecho só fica sem a máscara se:
     - o dispositivo continua vigente, e ele, a fonte, os trechos e as relações entre eles continuam aprovados;
     - o dispositivo e a fonte continuam públicos, pela chave e pelo tipo da fonte;
     - a citação refeita com o grafo de agora tem o hash guardado;
     - o item naquela linha é, letra por letra, o que foi gravado (o selo confere). Qualquer diferença nele derruba a exceção do item inteiro, inclusive um `[nome]` a mais no rótulo.
   - **O que sai é a citação confirmada agora**, e não a gravada. No rótulo, a palavra que já tinha saído não volta, e a pergunta feita depois do link ainda pode tirar outra, sem tocar no que está entre aspas.
   - **Na falta de qualquer um deles, sai mascarado como os outros:** registro incompleto, hash adulterado, dispositivo rejeitado, proposto, interno ou apagado, texto que mudou, grafo fora do ar ou que não responde em 2 s. O link abre do mesmo jeito, e os outros trechos continuam valendo. O retrato gravado não vira canal para texto não conferido: mesmo com o selo refeito, entre aspas só sai o texto que o grafo confirma, e o rótulo passa pela regra de nome. O retrato de antes desta regra, que não tem registro, sai como saía.
   - **A abstenção é texto corrido**, e a página lê markdown: na criação, os caracteres de sintaxe dela saem escapados.

## Consequências

- Na dúvida, mascara: o retrato público pode mostrar mais `[nome]` do que o necessário, inclusive em termo fiscal e em link antigo relido.
- Isso vale **só no retrato público**. O chat privado continua mostrando o texto como é.
- Um código novo no seed exige atualizar `codigos_do_dominio`, e o teste de sincronia barra o esquecimento no CI. Um código do seed privado não está na lista e é conferido como palavra.
- A leitura do link faz mais uma consulta (as perguntas da conversa) e aplica a máscara a cada requisição. Medido: de 16 a 55 ms na primeira leitura de 5 a 20 turnos, com cache das máscaras de texto.
- O link com citação literal lê o grafo a cada abertura: uma consulta só de leitura, por id, com p50 de 5,5 ms para 1 citação e de 23 ms para 20 (medido no Neo4j local, com os 896 dispositivos). Não há busca de nome dentro da citação: a primeira leitura de um link com 20 citações caiu da faixa de 0,8 a 0,9 s para a de 0,4 a 0,5 s de processamento.
- O rótulo da citação ainda pode perder uma palavra que a pergunta tornou eco ("Manual da [nome]"): foram 12 dos 868 textos, no pior caso, que é perguntar o próprio título. Com a #272, a palavra do `vocabulario_das_respostas` deixou de virar eco fora da posição de nome; o caso continua só para a palavra que não está nele.
- Falsos positivos aceitos, só no retrato público: telefone com DDD vira `[CPF]`; anos seguidos sem vírgula ("2021 2022 2023") e período com hífen viram `[número]`; o bloco mascarado perde a formatação.

## Lado privado: o CPF na conversa e na auditoria (#254)

Decisão do Maestro na #254. O caminho do chat usa a regra de separador do retrato para reconhecer o CPF: a conversa gravada, a auditoria, a entrada do agente, a memória do Redis (a pergunta e a resposta), o título e o termo da busca. A regra vale **só entre os grupos do CPF**:
- Entre dois grupos cabem até 3 caracteres que não sejam letra, algarismo nem vírgula.
- Os invisíveis são tirados: formatação (Cf), controle (Cc, fora tab e quebra de linha) e marca combinante de qualquer tipo.
- Cada sequência de brancos conta como um.
- Valem dois casos, sempre com DV válido:
  - o 3-3-3-2 com separador nos três intervalos: travessão, meia-risca, hífen não separável, ponto médio, sinal de menos ou brancos;
  - os dois primeiros intervalos na regra de sempre (nada ou um de `. espaço / -`) e qualquer separador no último: o 9-2 (`529982247-25`), os 11 algarismos seguidos e a regra de sempre também através dos invisíveis (`529982` + ZWSP + `24725`).

Fronteira:
- O CPF é reconhecido colado a letra ou a algarismo que não é decimal no texto de entrada (sobrescrito, subscrito, circulado): `m²529.982.247-25`, `52998224725¹`.
- Só emendam dois algarismos decimais: 12 deles seguidos continuam não sendo CPF.
- A classe de cada algarismo é a do texto de entrada, mesmo quando uma troca reescreve a unidade dele.
- As passadas se repetem até nenhuma achar nada, porque a troca de um CPF pode soltar o vizinho.

A forma livre do retrato (qualquer agrupamento, sem DV) não entra no lado privado, porque nada fora do CPF pode mudar no texto gravado. Por isso ficam intactos, mesmo com DV de CPF válido:
- o celular `(DD) 9NNNN-NNNN` e o NIRE `353.0000000-0`;
- o separador incomum no 1º ou no 2º intervalo sem os três: `529982 / 24725`, a tabela `| 529982 | 24725 |`, `529 – 98224725`, `529982 – 247 – 25`.

**Falso positivo aceito:** um número de 11 algarismos com DV de CPF válido no 3-3-3-2 com separadores (a linha de tabela `| 529 | 982 | 247 | 25 |`) ou no 9-2 vira token, como já acontecia com os 11 seguidos.

**Limite conhecido.** O CPF digitado em outro agrupamento com separador incomum (`529982 / 24725`, `52998 224725`, `5 2 9 9 8 ...`) não é pseudonimizado no lado privado; no link público ele continua mascarado pelo tamanho. Se um dia aparecer um caso real, ele vira dado medido e reabre esta decisão.

Outras consequências:
- **Entrada do agente:** fica byte a byte a de antes sempre que as passadas novas não acham nada (provado no golden e nas 174 fixtures). Quando acham, o CPF que antes ia em claro ao LLM e ao Redis sai trocado.
- **Formatação:** a marca dentro do CPF sai com ele: `**529.982.247**-25` vira `**<cpf:…>`.
- **Regra central:** `contem_cpf`, ingestão, Extrator e `mascarar_pii` ficam como estão. O alinhamento é a #285.

## O nome com palavra funcional, e a palavra comum da pergunta (#272)

Decisões do Maestro na #272. O item 2 (parte de um nome em claro) vence o item 1 (palavra comum mascarada): na dúvida, mascara-se.

**O nome com palavra funcional (item 2).**
- **Com maiúscula, depois de pista de pessoa:** toda palavra contígua ao nome faz parte dele e vira eco inteiro, mesmo a funcional ou a pista: "titular Kenji Dois", "titular Yumi Toda", "titular Kenji No". A partícula (de, da, do, dos, das, e) tem a regra dela e não vira eco: "Maria Da Silva" sai "[nome] Da [nome]".
- **A pista atravessa a partícula com o estado dela** (rodadas 1 e 2 do PR #297): depois de uma ou duas partículas seguidas ("de", "e da"), a palavra segue a mesma regra. Com maiúscula, é eco inteiro ("titular Yumi de Toda", "titular Kenji da Costa Dois", "titular Yumi e da Toda"); em minúsculas, eco de nome próprio ("titular kenji de dois").
  - **A guarda depois da partícula:** em minúsculas, o nome não atravessa para termo do domínio ("titular fulana do dossiê"). Com maiúscula, não atravessa para sigla, código ou termo exato de uma palavra ("titular kenji dos DARFs"). O sobrenome comum é sempre atravessado ("titular yumi das fontes toda").
  - **A partícula logo depois da pista** ("a esposa do Kenji", "o filho da yumi"): o nome começa depois dela só com palavra que pode ser nome (nem pista nem funcional: "A mãe do Titular" não é nome), com maiúscula, desconhecida ou sobrenome comum. "o titular do imóvel" não é nome.
  - **Aspas e parênteses:** as aspas entre as partes do nome não cortam o nome ('titular Yumi de "Toda"'). Vale para toda aspa de citação: as retas, as curvas, as angulares (também as simples, ‹ ›), a baixa (‚) e as de largura cheia. O parêntese logo depois da pista abre o nome com a mesma regra da partícula ("dependente (Yumi de Toda)"; "dependente (maior de 21 anos)" não é nome). O parêntese depois do nome abre um aparte e corta ("titular Yumi (dossiê SINT-CT-002)").
  - **Traços colados:** a meia-risca, o travessão e a crase colados, sem espaço, unem as partes antes de palavra com maiúscula ("Kenji–Toda"; "Kenji—imóvel" não). Na resposta, valem como vizinhança do nome, sem juntar a frase ("Janeiro–Dezembro" fica). Com espaço, são separador de frase.
  - **A inicial com ponto não corta o nome** ("titular Maria J. Sá"). Na resposta, a palavra depois da inicial é parte do nome quando não é funcional ("Kenji Y. Nakamura"; "item C. Faltam 2" fica).
  - **A linha nova abre frase:** o nome da pergunta para nela ("Titular: Kenji Silva", quebra, "Quais documentos faltam?"). A funcional no começo de linha da resposta não está colada ao nome ("Não há pendências").
  - **O nome tem até 6 partes**, sem contar as partículas.
- **Sem pista**, a funcional com maiúscula no meio da frase, colada a um nome da pergunta dos dois lados, também do outro lado de partícula, é eco de nome próprio: "de Kenji Toda" faz "Toda entregou" sair, e "de Oi Kenji" e "de Oi da Silva", "Oi entregou". A regra segue pela que entrou, também a partir do eco de nome próprio da pista ("de Kenji Toda Oi", "titular kenji dois Toda"). Ficam de fora:
  - a classe fechada, a pista e o começo de frase ("Kenji (Titular)" deixa o "Titular" das tabelas; "Oi Kenji, quais informes faltam?" deixa a saudação);
  - a sigla: a da lista e a toda em maiúsculas ao lado de nome que não é ("o CPF do Kenji", "a ME do Kenji");
  - do lado esquerdo do nome, a palavra que abre a corrida. A saudação depois de emoji, marcador de lista ou reticências fica ("👋 Oi Kenji", "- Oi Kenji", "Bom dia… Oi Kenji").
- **O nome colado pela formatação**, com todas as partes vindas da pergunta, sai em toda leitura, nova ou de retrato gravado ("**Kenji**Dois" mostra "KenjiDois"; decisão do Maestro na #272, rodada dirigida 3 do PR #297).
  - A palavra colada sai quando se decompõe em 2 a 6 partes do nome da conversa. As partes são as das duas classes do eco (eco inteiro e eco de nome próprio), cada uma com 2 letras ou mais. Vale em qualquer ordem e também com partes de perguntas diferentes, com a parte da composta e com a palavra sem a elisão. Até duas partículas no meio também cabem ("kenjidetoda").
  - Assim, "kenji dois", "kenji oi", "Li Sá" e "Yumi Maria Sá" fazem "KenjiDois", "KenjiOi", "LiSá" e "YumiMariaSá" saírem, e também "KenjiNakamura" (com "Kenji Hiroshi Nakamura"), "TodaKenji", "KenjiSilva" (com "Kenji Silva-Toda") e "YumiÁvila" (com "Yumi d'Ávila").
  - Ficam de fora a sigla solta e a inicial, que não são eco inteiro nem eco de nome próprio: "D. A. Ferreira" não faz de "da" um nome, nem "PA e GO", de "pago". O artigo de 1 letra também fica ("COM O" não dá "como").
  - Custo aceito: a junção de partes curtas pode ser palavra comum ("Li Sá" dá "lisa", "So Ma" dá "soma").
- **A pista no fim da linha não abre nome na linha seguinte**: "Informe do titular", quebra, "No ano de 2025" não faz de "No" e "ano" um nome. A linha nova abre frase.
- **Em minúsculas, depois de pista:** com o nome também em minúsculas, o nome atravessa UMA palavra funcional ou pista contígua ("titular kenji dois") e para nela. Depois de um nome com maiúscula, a palavra em minúsculas não é dele: em "titular Custódia Fontes faltam", o "Faltam" das respostas fica. Essa palavra vira **eco de nome próprio**: sai `[nome]` sempre que estiver com maiúscula, em qualquer posição, também no começo da frase (falso positivo raro, aceito). Em minúsculas, fica: "Dois entregou" sai "[nome] entregou", e "dois informes" fica. Na composta, basta uma parte com a inicial maiúscula para a composta inteira sair ("Dois-confirmado", "Silva-Dois", também com o hífen U+2011); "dois-confirmado" fica. A posição que virou eco de nome próprio não volta como eco inteiro pela regra da palavra desconhecida ("titular kenji filho": "Filho" sai e "o filho" fica). O eco de nome próprio de 3 letras ou mais também sai do título e do resumo da pergunta, em qualquer caixa (também no retrato antigo relido): ali a palavra veio da própria pergunta, onde era parte do nome.
- **A parte de 2 letras do nome**, inteira ou dentro de composta ("Kenji Sá", "Kenji-Oi"), sai ao lado do nome (#207) e, com maiúscula, também sozinha: é eco de nome próprio ("Sozinhos, entram na mesma regra", decisão do Maestro na #272).
  - Vale em qualquer caixa da pergunta ("titular KENJI OI", "KENJI SÁ") e também para a funcional de 2 letras da classe fechada que entrou no nome com maiúscula na grafia original ("titular Kenji No" faz "No entregou" e "KENJI NO entregou" saírem). Em minúsculas, ela nem entra no nome ("titular kenji no dossiê 3" deixa "No dossiê 4, nada."). A partícula nunca é eco (rodada 2 do Lince no PR #297).
  - Custo aceito: na conversa com "titular Kenji No", também "No dossiê 4" sai "[nome] dossiê 4". A funcional com maiúscula colada ao nome é parte dele.
  - **Sigla solta:** a palavra de 2 letras toda em maiúsculas, sem pista e sem outra parte de nome ao lado que não seja também sigla ("imóveis em SP", "em SP e RJ", "da PF do titular"), sai só ao lado de nome, pela regra da parte curta. Sozinha, fica ("São Paulo/SP", "RJ tem 1"). Como no dev, as duas siglas lado a lado saem uma pela outra ("Em [nome] e [nome]").
    - "Ao lado" é a contiguidade do nome: as aspas e o traço colado ligam ('KENJI "SÁ"', "KENJI–SÁ"), também do outro lado de até duas partículas ("Yumi e da SÁ"). A linha nova corta ("em SP", quebra, "Kenji Toda").
    - O eco de nome próprio também liga ("KENJI TODA SÁ").
    - Só a parte de nome de verdade tira a sigla de solta: a da pista, o sobrenome comum, a palavra desconhecida e a de 2 letras que não é toda em maiúsculas. A palavra do vocabulário que entrou no nome só pela caixa não tira: "QUAIS IMÓVEIS EM SP FALTAM?" deixa "SP" solta.
  - A parte curta também sai do apóstrofo ("Yumi D'Sa", "Kenji O'Sá"). A de 2 letras que é eco de nome próprio também é parte curta: com "titular kenji oi", "Kenji oi" sai.
  - Na resposta, a parte curta da classe fechada só sai com maiúscula. Em minúsculas, é a preposição: com "titular Kenji No", "O dependente no exterior" fica.
- **Grafias:**
  - **algarismo de nota** é o número que não é o algarismo comum (categoria No): sobrescrito, subscrito, circulado, entre parênteses, também de 10 em diante ("²", "₂", "❷", "⑵", "⑩", "❿");
  - a pergunta com invisível de formatação ou algarismo de nota é lida com cada classe saindo ou virando espaço, nas quatro combinações. Os ecos das leituras se somam. Assim:
    - "Ken" + hífen suave + "ji" é "Kenji";
    - "yumi" + ZWSP + "nakamura" são duas palavras;
    - "titular Kenji² Toda" é "Kenji Toda";
    - "Ken" + hífen suave + "ji²Toda" também;
  - **o seletor de variação é transparente para o nome**, como a nota (U+FE00 a U+FE0F e U+E0100 a U+E01EF; também o U+034F, o marcador de junção de grafemas). Ele não corta a palavra, e o eco é procurado sem ele, na pergunta e na resposta (decisão do Maestro na #272):
    - na pergunta, ele sai e também vira espaço, com o invisível de formatação ("titular Ken" + U+FE0F + "ji" faz "Kenji" sair; "Kenji" + U+FE0F + "Nakamura" faz também "Nakamura" sair);
    - na resposta, as palavras separadas só por ele são lidas juntas (a parte que ele atravessa) e também separadas. Saem num trecho só ("Ken" + U+FE0F + "ji" sai "[nome]"). O emoji com seletor fica, também colado ao nome ("ℹ️Kenji" sai "ℹ️[nome]");
    - ele não abre outra corrida, o hífen e o apóstrofo o atravessam ("Kenji-" + U+FE0F + "sá"), e ele é transparente ao lado do [nome] gravado, entre a pista e o nome e antes do algarismo do fim ("Kenji2" + U+FE0F);
  - **o algarismo de nota é transparente na resposta:** não emenda nem separa o nome (decisão do Maestro na #272).
    - Sozinho, não é palavra: o [nome] gravado com nota ao lado continua ao lado ("[nome]² Toda" sai "[nome]² [nome]"). Entre a palavra e o [nome] gravado cabem branco e nota, depois no máximo um delimitador colado ao [nome] ("[nome]²-Toda", "Toda-²[nome]"). Com branco dos dois lados, o traço é separador ("[nome] - Toda" fica).
    - Na pista abreviada, antes e depois do ponto e dos dois-pontos, também ("A Sra¹. [nome]", "A Sra.¹ [nome]", "O titular:¹ [nome]").
    - O eco, o eco de nome próprio e a parte curta comparam a palavra e cada parte da composta de dois jeitos: sem a nota e com ela separando. Cada parte também é comparada sem o algarismo colado no fim, comum ou de nota. Assim saem inteiros, também com U+2011:
      - "Kenji¹", "Kenji❷", "Ken²ji" e "Kenji2";
      - "Silva-Kenji²", "Silva-Kenji2", "Silva-Dois²" e "Silva-Do²is";
      - "Silva-Sá²", "Silva-S²á" e "Sá-2".
    - Na composta, a caixa é a da inicial de cada parte na grafia original ("dois-confirmado" fica).
    - Na regra de forma, na pista, na partícula e na expressão exata, a palavra vale sem a nota. Assim saem "[nome] To²da", "[nome] ²Toda", "O titular¹ [nome]" e "[nome] de² [nome]", e "Receita Federal²" continua termo.
    - O algarismo comum no meio da palavra fica, porque "B3SA3", "W-8BEN", "SINT-CT-001", "CT006" e "V03" são código, não nome com nota.
- **No retrato antigo relido**, a funcional ou a pista com maiúscula depois de partícula, ao lado de um [nome] gravado, é parte dele ("[nome] de Toda"). O termo comum ali fica ("Posição de [nome]"), porque a máscara corre até estabilizar e o termo exato já perdeu a outra palavra.
- **A classe fechada em minúsculas** (que é funcional em todo caminho, também "pro", que não estava em `funcionais`: a, o, as, os, um, uma, uns, umas, de, do, da, dos, das, em, no, na, nos, nas, num, numa, ao, aos, à, às, pelo, pela, pelos, pelas, por, com, sem, sob, para, pra, pro, e, ou, que, se) nunca vira eco de nome próprio:
  - as partículas o nome atravessa até a palavra seguinte, que fica em posição de nome, e o eco vence o vocabulário ("titular maria da paz" faz "Maria da Paz" sair "[nome] da [nome]");
  - as outras param o nome ("titular kenji no dossiê 3" deixa "No dossiê 4, nada." como está).
- **Na resposta:** a palavra com maiúscula no meio da frase, colada a um nome, é parte dele, qualquer que seja: funcional, pista ou do vocabulário ("[nome] Dois", "[nome] Pessoa"). Ficam fora a sigla, o código, a expressão exata, a partícula e a palavra toda em maiúsculas, em que a caixa não diz nada ("O TITULAR [nome] DE [nome] TEM 2 INFORMES"). Isso cobre a pergunta sem pista em minúsculas ("de yumi toda") quando a resposta escreve o nome com maiúscula.
- **Limites conhecidos:**
  - a palavra funcional digitada em minúsculas, sem pista, e repetida sozinha e em minúsculas na resposta ("de yumi toda" e depois "toda entregou") não sai. Em minúsculas e sem pista, ela não se distingue da palavra comum;
  - a pista seguida só de uma funcional em minúsculas, sem prenome ("titular toda"), não forma nome: "quais informes do titular faltam?" é a pergunta mais comum, e a regra mascararia todo "Faltam" das respostas (limite aceito pelo Maestro na #272);
  - a pista que não está nas listas conhecidas ("esposa", "filho") continua eco quando aparece na pergunta, como antes;
  - a funcional com maiúscula no começo de linha, depois de um [nome] gravado e sem eco na conversa ("[nome]", quebra, "Toda"), fica: o começo de linha é começo de frase. O sobrenome que não é funcional sai ("[nome]", quebra, "Nakamura"). Limite aceito pelo Maestro na #272;
  - os traços raros (U+2012, U+2212, U+2015, U+2E3A) não unem as partes do nome;
  - o algarismo comum colado à palavra da pergunta ("titular Kenji2") deixa a palavra fora da regra da pista, como antes. Ela continua eco pela regra da palavra desconhecida ("Silva-Kenji2" sai). Na pergunta, só a nota é transparente;
  - as leituras da pergunta são por classe, e não por caractere: dois invisíveis de papéis diferentes na mesma pergunta (o hífen suave que junta e o ZWSP que separa) não se combinam um a um;
  - a funcional no começo da linha depois de pista ("Dependente:", quebra, "Toda Silva") fica fora do nome. O sobrenome que não é funcional sai pelas outras regras;
  - a funcional no começo de frase colada antes de um [nome] gravado e sem eco ("Toda-[nome]" no começo do texto) fica, como no limite da funcional no começo de linha;
  - limites aceitos pelo Maestro na #272: o (2) da nota de rodapé, o (3) do nome colado pela formatação a palavra que não veio da pergunta, o (4) do sobrenome de 2 letras em minúsculas sozinho e o (5) da funcional no começo da linha depois de rótulo de pista, todos abaixo;
  - a nota de rodapé do markdown ("Ken[^1]ji") é texto com o algarismo comum, não nota;
  - o nome colado pela formatação a uma palavra que não veio da pergunta ("**Kenji**Silva") fica, porque o bloco é refeito pelo texto visível;
  - o sobrenome de 2 letras em minúsculas, sozinho e sem pista ("quais informes da sá?"), não forma nome: segue a regra da parte curta;
  - o sobrenome comum dentro de expressão exata de 2 ou mais palavras do domínio ("Porto Alegre", "São Paulo") segue o termo (#245);
  - no markdown, a quebra de linha simples é espaço no texto que a página mostra, e a regra da resposta vale ali: a palavra com maiúscula colada ao nome sai.

**A palavra comum da pergunta (item 1).**
- **`vocabulario_das_respostas`** (`api/nao_nomes.yaml`): as palavras que as respostas usam em minúsculas.
  - Ela é gerada por script (`uv run python -m irpf_ai.api.vocabulario_das_respostas`) a partir do seed público do Grafo 1 e das respostas gravadas do roteiro (`evals/respostas`). Saem as palavras das outras listas, os `sobrenomes_comuns` e os nomes das pessoas sintéticas.
  - A lista é revisada, e toda versão nova sobe `versao`, com o diff legível no PR. Um teste confere que a lista gravada é a que o script gera.
- **Vale só fora da posição de nome:** sozinha na pergunta, a palavra não vira eco ("art", "trata", "limite"). Depois de pista, com maiúscula ou ao lado de um nome, o eco vence ("titular Kenji Limite" faz "o limite anual" sair "o [nome] anual" nessa conversa).
- **`sobrenomes_comuns`:** os nomes e sobrenomes comuns no Brasil (431, com os prenomes que também são palavras, como "clara", "rosa" e "jan") nunca entram no vocabulário e são **sempre eco**:
  - também os que estão no léxico de assunto ou nas listas antigas: parente, banco, fontes, pessoa, salas, casas e seguro (rodada 1 do Lince no PR #297).
  - o sobrenome comum também abre o nome, e a palavra ao lado dele fica em posição de nome ("abril pessoa");
  - ficam de fora a expressão exata de 2 ou mais palavras do domínio ("Fontes Pagadoras", rodada 5 do #125), que nunca entra num nome (#245), e a parte de um termo composto do domínio ("Leão" de "Carnê-Leão"). A pergunta que traz o termo não semeia o eco. O sobrenome sozinho na pergunta sai sempre (decisão do Maestro na #272);
  - custo aceito: numa conversa com "quais fontes faltam?", "fontes pagadoras" das respostas sai "[nome] pagadoras", e "Fontes Pagadoras", com maiúscula, sai "[nome]", porque a palavra com maiúscula colada ao nome é parte dele. Com "quais informes do leão faltam?", "Carnê-Leão" sai "[nome]": a composta com uma parte que é eco sai inteira;
  - os de 2 letras ("sá", "fé") seguem a regra da parte curta, acima.
  - "quais informes do lima?" faz "Lima entregou" sair "[nome] entregou".
  - Na conversa com "titular maria da paz", "a paz do contribuinte" sai "a [nome] do contribuinte".

**Fixture compartilhada.**
- **Grupo `nome`:** as fixtures comuns ao web ganharam o grupo `nome`, com as perguntas da conversa em `perguntas`, e controles em `fica` que também as trazem.
- **No web:** o grupo fica marcado como pendente (`PENDENTES_NO_WEB`), com falha esperada estrita: se passar, o teste falha. Fica também fora do e2e e do link hostil do mock, até o web aplicar a regra.
- **Staging:** nada da #272 vai para staging enquanto houver grupo pendente no web.
