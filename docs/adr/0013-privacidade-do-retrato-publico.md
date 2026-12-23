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

## Consequências

- Na dúvida, mascara: o retrato público pode mostrar mais `[nome]` do que o necessário, inclusive em termo fiscal e em link antigo relido.
- Isso vale **só no retrato público**. O chat privado continua mostrando o texto como é.
- Um código novo no seed exige atualizar `codigos_do_dominio`, e o teste de sincronia barra o esquecimento no CI. Um código do seed privado não está na lista e é conferido como palavra.
- A leitura do link faz mais uma consulta (as perguntas da conversa) e aplica a máscara a cada requisição.
