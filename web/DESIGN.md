# Design system do IRPF AI (web)

Interface de chat para consultores e advogados tributaristas. É uma ferramenta de trabalho: quem usa
passa horas nela, lê respostas longas, confere números e precisa saber de onde cada afirmação saiu.

Este documento é a regra. Os valores vivem em um lugar só, `src/styles/theme.css`, e o teste
`src/styles/theme.test.ts` falha se a paleta perder contraste ou se o movimento sair do padrão.

## 1. Princípios

1. **O conteúdo manda.** A resposta e as fontes são o produto. A moldura (barras, painéis, botões) fica
   quieta: cinza sobre cinza, sem disputar atenção.
2. **Azul tem função.** O azul de marca marca a ação principal da tela. O azul de destaque marca o que leva
   à fonte de uma afirmação. Fora disso, só o símbolo do produto é azul (seção 7).
3. **Hierarquia por tipografia e espaço, não por caixa.** Separar com espaço em branco e uma linha fina.
   Borda com sombra em volta de tudo é proibido.
4. **Densidade de ferramenta.** Texto de interface em 13 e 14 px, linhas de lista com 32 px, alinhamento
   na grade de 4.
5. **A confiança aparece, sem alarde.** Verificação, confiança e status de aprovação ficam sempre
   visíveis, em texto pequeno. "Proposto" é sempre sinalizado. Abstenção é dita com clareza.
6. **A cor nunca fala sozinha.** Todo estado tem texto ou ícone além da cor.

## 2. Cor

Tema escuro, único. Todas as cores são declaradas em OKLCH, o que mantém a luminosidade percebida
previsível ao mudar o matiz. Os cinzas são levemente azulados: matiz 258, croma entre 0,004 e 0,022.

### Superfícies (do fundo para a frente)

| Token     | OKLCH                    | sRGB      | Uso                                                |
| --------- | ------------------------ | --------- | -------------------------------------------------- |
| `sunken`  | `oklch(0.155 0.012 258)` | `#090c11` | Barra lateral, fundo de campo de formulário        |
| `canvas`  | `oklch(0.185 0.013 258)` | `#0f1319` | Fundo da conversa e do painel de fontes            |
| `raised`  | `oklch(0.22 0.015 258)`  | `#161b22` | Composer, pergunta do usuário, cabeçalho de tabela |
| `overlay` | `oklch(0.235 0.016 258)` | `#191e26` | Dicas, menus, diálogos                             |
| `hover`   | `oklch(0.25 0.017 258)`  | `#1d222a` | Linha ou botão sob o ponteiro, selo neutro         |
| `active`  | `oklch(0.29 0.02 258)`   | `#252c35` | Item selecionado ou pressionado                    |

A profundidade vem da luminosidade: quanto mais à frente, mais claro. Não há sombra entre superfícies
vizinhas.

### Linhas

| Token         | OKLCH                   | Uso                                                          |
| ------------- | ----------------------- | ------------------------------------------------------------ |
| `line-subtle` | `oklch(0.27 0.016 258)` | Divisórias: entre painéis, entre linhas de tabela e de lista |
| `line`        | `oklch(0.33 0.018 258)` | Borda de superfície e de tecla                               |
| `line-strong` | `oklch(0.53 0.022 258)` | Limite de controle de entrada (campo, composer): 3:1         |

### Texto

| Token         | OKLCH                    | Contraste sobre `canvas` | Uso                                   |
| ------------- | ------------------------ | ------------------------ | ------------------------------------- |
| `fg-strong`   | `oklch(0.975 0.004 258)` | 17,3:1                   | Títulos                               |
| `fg`          | `oklch(0.925 0.008 258)` | 14,9:1                   | Texto corrido, respostas              |
| `fg-muted`    | `oklch(0.76 0.018 258)`  | 8,7:1                    | Texto secundário, itens de lista      |
| `fg-subtle`   | `oklch(0.67 0.02 258)`   | 6,2:1                    | Legendas, rótulos de grupo, metadados |
| `fg-disabled` | `oklch(0.5 0.018 258)`   | 3,1:1                    | Só controle desabilitado e ornamento  |

`fg-disabled` fica abaixo de AA de propósito e nunca carrega informação.

### Azul de marca

| Token          | OKLCH                    | Uso                                               |
| -------------- | ------------------------ | ------------------------------------------------- |
| `brand`        | `oklch(0.53 0.19 259)`   | Fundo da ação primária (enviar, entrar) e a marca |
| `brand-hover`  | `oklch(0.56 0.19 259)`   | Sob o ponteiro                                    |
| `brand-active` | `oklch(0.49 0.18 259)`   | Pressionado                                       |
| `on-brand`     | `oklch(0.985 0.004 258)` | Texto e ícone sobre o azul de marca (5,2:1)       |

Uma ação primária por tela. O azul de marca não é usado em texto: sobre o fundo escuro ele não alcança
4,5:1.

### Azul de destaque

| Token           | OKLCH                   | Uso                                                |
| --------------- | ----------------------- | -------------------------------------------------- |
| `accent`        | `oklch(0.78 0.105 250)` | Links e marcadores de fonte (9,4:1 sobre `canvas`) |
| `accent-strong` | `oklch(0.87 0.065 248)` | O mesmo, sob o ponteiro                            |
| `accent-bg`     | `oklch(0.27 0.06 258)`  | Fundo do marcador de fonte e da fonte em foco      |
| `accent-line`   | `oklch(0.42 0.11 258)`  | Fundo do marcador sob o ponteiro                   |
| `focus`         | `oklch(0.72 0.14 255)`  | Anel de foco (7,5:1 sobre `canvas`)                |

### Estados

| Token          | OKLCH                  | Uso                                                     |
| -------------- | ---------------------- | ------------------------------------------------------- |
| `success`      | `oklch(0.78 0.13 155)` | "Verificada"                                            |
| `warning`      | `oklch(0.82 0.12 82)`  | "Proposto": conteúdo ainda não aprovado pelo escritório |
| `danger`       | `oklch(0.73 0.15 25)`  | Erro, pergunta sem resposta                             |
| `danger-solid` | `oklch(0.55 0.2 27)`   | Botão que confirma o que não tem volta (revogar)        |

Cada estado tem o fundo correspondente (`success-bg`, `warning-bg`, `danger-bg`) para selos. `scrim` é o
véu atrás de gaveta e diálogo.

### Contraste

Os pares abaixo são os que o app usa. Todos estão no teste, com o mínimo de 4,5:1 para texto e de 3:1
para limite de controle e anel de foco (WCAG 2.1 AA).

| Par                            | Razão  |     | Par                             | Razão |
| ------------------------------ | ------ | --- | ------------------------------- | ----- |
| `fg` / `sunken`                | 15,7:1 |     | `on-brand` / `brand-hover`      | 4,6:1 |
| `fg-muted` / `raised`          | 8,1:1  |     | `on-brand` / `brand-active`     | 6,2:1 |
| `fg-subtle` / `raised`         | 5,8:1  |     | `accent` / `accent-bg`          | 7,6:1 |
| `fg-subtle` / `overlay`        | 5,6:1  |     | `accent-strong` / `accent-line` | 5,8:1 |
| `fg-muted` / `hover`           | 7,5:1  |     | `canvas` / `accent`             | 9,4:1 |
| `fg-strong` / `active`         | 13,1:1 |     | `warning` / `warning-bg`        | 8,6:1 |
| `success` / `canvas`           | 9,8:1  |     | `danger` / `canvas`             | 7,3:1 |
| `line-strong` / `raised` (3:1) | 3,3:1  |     | `focus` / `raised` (3:1)        | 7,0:1 |

## 3. Tipografia

- **Texto:** IBM Plex Sans (400, 500, 600). Desenhada para interface e leitura longa, com algarismos
  claros e acentuação completa do português.
- **Números e códigos:** IBM Plex Mono (400, 500), sempre com algarismos tabulares. Usada em valores de
  tabela, códigos do grafo (`TI-IMOVEL`, `CT-001`), chaves de fonte e teclas de atalho.

As duas vêm por `next/font`, servidas pelo próprio domínio, sem requisição a terceiros.

| Token  | Tamanho / linha | Uso                                           |
| ------ | --------------- | --------------------------------------------- |
| `2xs`  | 11 / 16         | Selos, marcadores de fonte, teclas            |
| `xs`   | 12 / 16         | Legendas, rótulos de grupo, metadados         |
| `sm`   | 13 / 20         | Barra lateral, tabelas, painel de fontes      |
| `base` | 14 / 20         | Interface: botões, campos, título da conversa |
| `md`   | 15 / 24         | Texto da conversa: pergunta e resposta        |
| `lg`   | 16 / 24         | Campos em tela de toque (evita o zoom do iOS) |
| `xl`   | 20 / 28         | Reservado para títulos de seção               |
| `2xl`  | 24 / 32         | Título de página (login, nova conversa)       |

Regras:

- Três pesos: 400 no texto, 500 em rótulos e itens ativos, 600 em títulos. Nada de 700.
- Toda altura de linha é múltipla de 4, para o ritmo vertical fechar na grade.
- `tracking-tight` só em `2xl`. Sem caixa alta para rótulos.
- Código do grafo no meio de uma frase vai em mono e não quebra no hífen (`TextoComCodigos`).
- Número em coluna de tabela alinha à direita.

## 4. Espaço e layout

- **Escala de 4:** todo espaçamento é múltiplo de 4 px (`--spacing: 0.25rem`). Meio passo (2 px) só para
  ajuste óptico dentro de um componente.
- **Alturas de controle:** 28 (botão pequeno), 32 (padrão: botão, linha de lista, campo de busca), 40
  (campo de formulário e todo alvo em tela de toque).
- **Medidas:** barra lateral 280 px, painel de fontes 360 px, coluna de leitura até 800 px
  (`max-w-reading`), formulário até 360 px (`max-w-form`), diálogo até 480 px (`max-w-dialogo`).
- **Breakpoints:** `sm` 640, `md` 768, `lg` 1024, `xl` 1280.

| Largura     | Barra lateral            | Fontes                                   |
| ----------- | ------------------------ | ---------------------------------------- |
| ≥ 1280      | Fixa, recolhível         | Painel fixo ao lado da conversa          |
| 1024 a 1279 | Fixa, recolhível         | Folha sobre a conversa, vinda da direita |
| < 1024      | Gaveta, aberta pelo menu | Folha sobre a conversa                   |

- Só a área de conteúdo rola. O documento tem sempre o tamanho exato da tela.
- Tabela que não cabe rola de lado, com a borda esmaecendo do lado em que há mais colunas. Em coluna com
  menos de 560 px (`@tabela`), cada linha vira um bloco de rótulo e valor: nada fica cortado no celular.
- Todo contêiner que corta ou rola é `relative`. Sem isso, um filho `absolute` (o `sr-only`, por exemplo)
  escapa do corte e estica o documento.

## 5. Forma e elevação

| Raio | Valor | Uso                                |
| ---- | ----- | ---------------------------------- |
| `xs` | 4 px  | Selos, marcadores de fonte, teclas |
| `sm` | 6 px  | Botões, linhas de lista            |
| `md` | 8 px  | Campos, tabelas                    |
| `lg` | 12 px | Composer, pergunta do usuário      |

Círculo só em avatar e em marcador de lista.

**Elevação:** existe uma sombra, `shadow-overlay`, e ela só entra no que flutua sobre a tela ou passa por
ela: dica, menu, gaveta, folha, diálogo e o aviso que some sozinho. Painéis vizinhos se separam por uma
linha `line-subtle` e pela diferença de luminosidade. Nenhum cartão tem sombra.

## 6. Movimento

O movimento explica uma mudança de estado. Se não explica nada, não existe.

| Duração | Uso                                                                     |
| ------- | ----------------------------------------------------------------------- |
| 150 ms  | Cor sob o ponteiro, dica, saída de gaveta e de folha                    |
| 200 ms  | Entrada de mensagem, troca de título (crossfade), véu                   |
| 250 ms  | Mudança de layout: recolher a barra, abrir o painel, lista que reordena |

- **Curvas:** `cubic-bezier(0.2, 0, 0, 1)` para entrada e movimento (desacelera ao chegar);
  `cubic-bezier(0.4, 0, 1, 1)` para saída. Nada de mola com rebote.
- **Só `opacity` e `transform`** em animação de entrada e saída. A exceção é a largura dos painéis fixos,
  que precisa empurrar o conteúdo.
- **Carregamento:** esqueleto com pulso de opacidade, na forma do conteúdo que vai chegar. Sem brilho
  correndo e sem spinner de página.
- **Lista de conversas:** inserir, remover e reordenar usam animação de layout do Motion. O grupo de data
  entra e sai do mesmo jeito que as conversas dele, e o espaço até o grupo seguinte vai junto. A lista das
  arquivadas entra da direita, com 8 px de deslocamento, e a principal volta da esquerda.
- **Motion sob demanda:** use os componentes `m` (`import * as m from "motion/react-m"`), nunca
  `motion.*`. O motor de animação é baixado depois da primeira pintura (`LazyMotion` em modo estrito,
  em `src/app/provedores.tsx`), e `motion.*` o traria de volta para o JavaScript inicial.
- **Títulos automáticos:** o provisório aparece em `fg-subtle` e troca pelo definitivo com crossfade.
- **`prefers-reduced-motion`:** o CSS zera durações de transição e animação, e o Motion roda com
  `reducedMotion="user"` (sobra só a opacidade). Nenhuma informação depende de animação.

Os valores existem em dois lugares que o teste mantém iguais: `theme.css` (CSS) e `src/lib/motion.ts`
(Motion, em segundos). Use `transicao.rapida`, `transicao.base`, `transicao.layout` e `transicao.saida`;
não escreva duração solta.

## 7. Ícones

- Um conjunto só: Lucide, traço de 1,75 px, em 16 px (14 em linha de tabela, 20 em destaque de estado).
- Ícone só entra por `src/components/ui/icones.tsx`, que é uma lista fechada com nome em português.
  Precisa de um novo? Acrescente lá, com o significado. Não importe `lucide-react` direto na tela.
- Ícone acompanha um rótulo ou tem nome acessível e dica (`BotaoIcone` exige `rotulo`). O botão de opções
  da lista não tem dica: o menu que ele abre já diz o que faz.
- Bloco recolhido (as fontes do link público) usa `IconeExpandir`: aponta para a direita e gira ao abrir.
- Nenhum emoji na interface.

### O símbolo do produto

Meia rosácea: a bandeira de vitral em leque sobre a porta, que também é um sol nascendo. Cinco vidros em
três tons do azul (`brand-hover`, `accent` e `accent-strong`), o meio disco e a base. É desenho próprio
(`src/components/ui/marca.tsx`), e não um ícone do conjunto.

- Três lugares, e nenhum outro: o fim da saudação, como o ponto da frase; o favicon; e o lado do nome
  "IRPF AI" (barra lateral, login, link público e o alto de cada resposta).
- Assenta na linha do texto, com a altura perto da das maiúsculas: 17 px na saudação, 12 px com o nome do
  produto e 9 px na resposta.
- Não gira, não pulsa e não indica carregamento. O leitor de tela não o lê: quem fala é o texto ao lado.
- No favicon, uma cor só: `on-brand` sobre `brand`. O teste confere que o desenho é o mesmo.

## 8. Componentes

| Componente      | Regra                                                                                  |
| --------------- | -------------------------------------------------------------------------------------- |
| `Botao`         | `primario` (um por tela), `secundario` (padrão) e `quieto` (barras e listas)           |
|                 | `perigo` só confirma o que tira algo da pessoa ou do ar. Nunca é a primeira ação       |
| `BotaoIcone`    | Sempre com `rotulo`; 32 px no mouse, 40 px no toque                                    |
| `Campo`         | Rótulo sempre visível, acima do campo. Placeholder não substitui rótulo                |
| `Dialogo`       | Modal no centro, com título e descrição. Um passo por vez: confirmar troca o conteúdo  |
|                 | O foco inicial cai na ação do passo. O botão de fechar é o último no teclado           |
| Confirmação     | Diálogo que espera resposta (`AlertDialog`). O foco começa em "Voltar", clicar fora    |
|                 | não fecha, e ele só sai com a resposta da API                                          |
|                 | Ele abre onde a pessoa está mexendo. Do ponteiro, só vale o gesto que começa e termina |
|                 | no mesmo botão (`useSoGestoInteiro`). O teclado e o leitor de tela valem sempre        |
| Senha própria   | Quem entra com a temporária cria a sua num diálogo sobre o app, que ainda não pede     |
|                 | nada à API. Esc e o clique fora não o fecham: ou a pessoa cria a senha, ou sai         |
|                 | "Trocar senha", no menu da conta, usa o mesmo formulário com a senha atual             |
| Usuários        | Tabela simples, só para o admin. Tirar o acesso de alguém pede confirmação; a senha    |
|                 | temporária aparece uma vez, no diálogo, e só "Concluir" o fecha                        |
| Aviso           | O que acabou de acontecer, ou não foi confirmado, com uma ação ("Desfazer", "Tentar de |
|                 | novo"). Some em 5 s, e espera enquanto o ponteiro ou o foco estão nele. Um por         |
|                 | conversa, com o nome dela embaixo, em até duas linhas; com a pessoa em um, nenhum      |
|                 | some. Nenhum muda de lugar nem de altura enquanto está na tela: o texto cabe em uma    |
|                 | linha, e o lugar de quem sai fica vazio até outro entrar. Juntos, ocupam até metade do |
|                 | espaço da lista; daí em diante, rolam, com a barra na margem deles. Se outro ficar     |
|                 | debaixo do mouse parado, o clique nele só vale depois que o mouse se mover             |
|                 | O botão muda de ação sem sair do lugar ("Tentar de novo" vira "Desfazer"). O segundo   |
|                 | clique de um duplo não vale, nem o de quem apertou antes de ele mudar                  |
| `Menu`          | Ações de um item, com ícone e rótulo. Abre junto do botão, sem escurecer a tela        |
|                 | Ele some no primeiro clique. O gesto que começa ali nos 500 ms seguintes não vale,     |
|                 | nem solto depois: o segundo de um duplo cairia no que está debaixo (`guardarOLugar`)   |
|                 | Na lista, o botão aparece sob o ponteiro, com o foco, na conversa aberta e no toque    |
|                 | A ação que tira algo da pessoa é a última, em `danger`                                 |
| `Selo`          | Estado curto em texto: `aprovado` (neutro), `proposto` (aviso), "Arquivada" (neutro,   |
|                 | ao lado do título da conversa). A cor só reforça                                       |
| `Teclas`        | Atalho de teclado; some em tela de toque                                               |
| `Esqueleto`     | Carregamento, na forma do conteúdo                                                     |
| `Estado`        | Página inteira de erro ou vazio: título, explicação e uma saída                        |
| `Marcadores`    | Fontes de uma afirmação, numeradas pela ordem na lista de fontes. Até 3, depois "+N"   |
|                 | 18 px no mouse, com 6 px entre eles; 24 px no toque                                    |
| `TabelaDeDados` | Tabela do agente: número à direita em mono, status em selo, fontes por linha           |
| `PainelFontes`  | Lista plana de fontes, com divisórias. A fonte em foco ganha fundo e barra de destaque |
|                 | O título é o nome da fonte; a chave vem embaixo, em mono. Acima de 400 caracteres, o   |
|                 | texto abre em 6 linhas, com "Ver o texto inteiro"                                      |
| `Composer`      | Enter envia, Shift+Enter quebra a linha. Cresce até 200 px e passa a rolar             |
|                 | Durante a resposta, o botão de enviar vira o de parar: neutro, sem a cor de marca      |
|                 | Acima de 2.000 caracteres (teto da API) não envia, e o motivo aparece sob o campo      |

Sobre a lista de conversas:

- Renomear acontece na própria linha: o campo entra no lugar do nome, com ele selecionado, sem mover nada.
  Enter e sair do campo gravam, `Esc` desiste. A lista só muda com a resposta da API.
- A falha aparece sob o campo, que continua com o texto, com "Tentar de novo" e "Desistir". Nada é
  reenviado sem a pessoa pedir.
- O nome sem confirmação espera a pessoa: fica à vista em qualquer busca e continua lá quando o menu
  reabre. Com a lista fora da tela, um ponto em `danger` marca o botão que a abre, e o nome do botão diz
  o motivo.
- Acima de 120 caracteres (teto da API) não grava, e o motivo aparece sob o campo. O texto não é cortado.
  O nome que já era assim e não foi mexido encerra a edição, sem aviso.
- A conversa que muda de grupo leva junto quem está nela: o foco continua no mesmo controle, e o nome em
  edição, com a mesma seleção. O menu de opções aberto fecha.
- Excluir pede confirmação. A conversa sai da lista com a resposta da API, e o aviso com "Desfazer" fica
  no pé da lista, onde a pessoa acabou de agir. No celular, ele está na gaveta: fechada antes dos 5 s, ela
  o mostra ao reabrir. Desfeita, a conversa volta ao lugar dela.
- Quem está com a conversa excluída aberta vê "Conversa excluída" no lugar dela, sem ser levado a outra
  tela. Se desfizer, ela reaparece ali.
- A janela pode mudar de largura no meio, e a barra dá lugar à gaveta. A confirmação aberta continua, com o
  desfecho nela, e o foco vai para a lista que a pessoa vê ou, com o menu fechado, para o botão que o abre.
- Arquivar não pede confirmação: nada se perde, e o aviso com "Desfazer" é o mesmo. Até a resposta da API,
  a linha fica no lugar, com metade da opacidade.
- "Arquivadas" é a última linha da barra, longe do que se usa o dia todo. O mesmo botão, no mesmo lugar, abre
  a outra lista no lugar da principal e volta: o rodapé não muda de altura. Ela tem o nome e a seta de voltar
  em cima, os mesmos grupos de data e o mesmo menu. Começar uma conversa nova volta para a principal, onde ela
  nasce. A barra e a gaveta mostram a mesma lista.
- O canto da conta tem o nome da pessoa e a inicial dele, sem contar o tratamento ("H" para "Dra. Helena").
  Se a sessão não puder ser lida, ele diz "Sua conta", e ainda dá para sair.
- Em janela baixa (`short`, menos de 480 px de altura: o celular deitado ou o zoom alto), "Arquivadas" e a
  conta dividem uma linha do rodapé, para a lista não perder altura.
- A falha ao sair entra em cima do rodapé: "Arquivadas" e "Sair" não saem do lugar.
- A lista nunca fica com menos de uma linha (40 px), nem com um aviso e a falha ao sair na tela. Quando não
  cabe tudo, a barra inteira rola, a partir de baixo: o aviso e o rodapé ficam no lugar, e o que está em cima
  volta com a rolagem ou com o foco.

Sobre a tela inicial:

- A saudação é pela hora de quem lê, com o primeiro nome de quem entrou. Ela já vem no HTML, e o nome entra
  com a sessão, sem mover nada. Se a sessão não responde, a frase termina sem ele. Ela tem sempre uma linha:
  o nome que não cabe termina em reticências, e o símbolo fica inteiro.

Sobre a resposta do assistente:

- Não tem balão nem avatar: é texto na coluna de leitura, com o símbolo e o nome "IRPF AI" em cima, em
  `xs`, aqui e no link público. Só a pergunta do usuário tem fundo.
- O rodapé diz "Verificada", o nível de confiança com o número e o total de fontes, em `xs`.
- Abstenção é o único bloco com borda na conversa: "Não sei responder com segurança", o texto do agente
  e o motivo.
- O texto que chega da API é renderizado como texto. Nada de HTML vindo do modelo.
- O texto citado de uma fonte aparece inteiro, com as linhas e o recuo dela. Ele não é recolhido: a
  exceção da regra pode estar no fim. Quando ele tem várias linhas, o selo `proposto` vem antes.
- O pseudônimo que a API põe no lugar de um CPF aparece como `[CPF]`, igual ao link público, na
  pergunta, na resposta, nas fontes e no título. Ele é uma chave técnica de 70 caracteres.

## 9. Acessibilidade

- Contraste AA em todo texto, conferido pelo teste da paleta e pelo axe no e2e.
- Tudo funciona pelo teclado. O foco é sempre visível: anel de 2 px em `focus`, igual no app inteiro.
  Quem usa o ponteiro não vê o anel, nem quando é a tela que move o foco depois do clique (`focar`, em
  `src/lib/foco.ts`).
- Atalhos: `Ctrl+K` busca, `Ctrl+Shift+O` nova conversa, `Esc` fecha busca, gaveta, folha, diálogo e
  o aviso que está com o foco. No campo da pergunta, `Esc` interrompe a resposta em andamento. No de
  renomear, desiste do nome. Atrás de uma confirmação aberta, os atalhos do app não agem.
- Estrutura semântica: `nav` para as conversas, `main` para a conversa, `aside` para as fontes, um `h1`
  por tela, link "Pular para o conteúdo".
- O app não tira o foco de quem está usando outro lugar. A tela que abre leva o foco ao campo da
  pergunta, a não ser que a pessoa já esteja escrevendo em outro campo, em um menu ou diálogo, ou no
  aviso com o "Desfazer".
- Painel que não aparece (recolhido, ou trocado pela gaveta na tela estreita) fica `inert`: não recebe
  foco nem é lido. A gaveta inteira fica assim já quando ela começa a fechar, e o que acontece daí em
  diante é dito uma vez, pela região de avisos.
- Região que rola e não tem controle dentro é focável, para rolar pelo teclado.
- Gaveta e folha são diálogos modais, com foco preso e devolvido a quem abriu. Cada uma só existe na
  sua faixa de largura: ao sair dela (a janela alargou), o diálogo fecha de verdade. Escondido só por
  CSS, ele deixaria a página bloqueada sem nada visível para fechar.
- Diálogo: foco preso e devolvido a quem abriu. Quando um passo troca os controles (criar, copiar,
  confirmar), o foco vai para o controle que entrou, e nunca fica em um botão que saiu da tela.
  Depois de tirar algo do ar, vai para o próprio diálogo, para um Enter a mais não refazer a ação.
  Depois de excluir ou arquivar pelo teclado, vai para o aviso, e não para o "Desfazer" dele, pelo mesmo
  motivo. Se a pessoa já foi para outro lugar quando a resposta chega, o foco não se move.
  A confirmação aceita uma resposta: enquanto ela sai da tela, outra tecla ou outro toque não conta.
- Trocar de lista na barra lateral leva o foco para a lista que entrou. Voltar o devolve a "Arquivadas".
- O que muda na tela sem o foco ir junto é anunciado: a etapa e a chegada da resposta, o motivo da
  falha, o resultado de uma ação ("Link copiado."). O texto entra em um `role="status"` que já estava
  na página, vazio, porque a região que nasce com o texto nem sempre é anunciada. Vazia, ela sai da
  vista com `sr-only`, nunca com `hidden`, que a tira da árvore de acessibilidade.
  - O que pode acontecer enquanto a tela troca usa a região única do app (`useAnunciar`), que fica
    acima das telas: a resposta pode terminar antes de a conversa montar.
  - Só o que acabou de acontecer é anunciado. O que já estava na conversa é lido com ela.
  - Um acontecimento, um aviso. Na barra lateral, o que a pessoa pediu e não deu certo é dito pelo código
    que recebeu a resposta, uma vez por tentativa. O texto na tela só descreve o controle
    (`aria-describedby`): um `role="alert"` ali fala outra vez quando a linha volta à página (a conversa
    mudou de grupo, o menu reabriu) e fica calado quando a segunda tentativa falha igual à primeira. Vale
    o desfecho da tentativa, e não o estado da lista: uma releitura logo em seguida já o teria apagado.
    E o que a barra fixa sabe de uma lista, a gaveta também sabe: são duas vistas da mesma, e o que
    falhou numa e deu certo na outra não falhou.
  - O que impede o que a pessoa acabou de pedir (entrar, enviar) é `role="alert"`.
- Alvo de toque de 40 px ou mais. A exceção é o marcador de fonte, que fica no meio do texto: 24 px no
  toque, o mínimo da WCAG 2.2 (2.5.8).

## 10. Texto da interface

- Português claro e sóbrio, na segunda pessoa ("Entre para continuar"). Sem exclamação, sem gíria, sem
  humor.
- Botão diz a ação: "Entrar", "Tentar de novo", "Nova conversa". Nunca "OK" ou "Clique aqui".
- O que não tem volta diz a consequência antes de pedir a confirmação: "Quem tiver o link deixa de
  ver a conversa na hora." O botão que confirma repete a ação ("Revogar link"); o outro é "Voltar".
- A tela só diz que algo aconteceu depois que a API confirmou. Se a ação falha, diz o que pode ter
  ficado como estava: "Não foi possível revogar. O link pode continuar no ar."
- Resposta que não veio é dúvida, e não falha. O texto diz o que pode ter acontecido e o que fazer se
  aconteceu ("O link pode estar no ar: se ele aparecer aqui, revogue."). A tela não afirma o que não dá
  para saber, e a certeza só volta com o que a API mostrar depois.
- Ação em curso não some com o diálogo: ao reabrir, é ela que aparece ("Cancelando…"), e nenhuma
  outra começa antes. Se ela falha, ou fica em dúvida, com o diálogo fechado, um aviso curto fica ao
  lado do botão que o abre, até a pessoa ver o motivo e a dúvida acabar.
- Erro diz o que houve e o que fazer: "Não foi possível carregar a conversa. Confira a conexão e tente de
  novo."
- Não mostre código de erro, rastro de pilha nem termo interno (Cypher, custo, nome de modelo).
- Sentença com inicial maiúscula só na primeira palavra, inclusive em títulos e botões.
- Número no formato brasileiro: `0,90`, `1.234,56`.

## 11. O que NÃO fazer

- Gradiente decorativo, principalmente roxo. O único gradiente permitido é o esmaecer funcional de uma
  borda de rolagem, de uma cor de superfície para ela mesma transparente.
- Blob, brilho (glow), vidro fosco, fundo com ruído ou ilustração genérica de IA.
- Emoji na interface, em qualquer lugar.
- Cartão com borda e sombra para agrupar tudo. Agrupe com espaço e uma linha.
- Tema padrão de biblioteca (shadcn cru, cores padrão do Tailwind). O tema padrão do Tailwind nem é
  importado: `bg-blue-500` não existe aqui.
- Cor fora dos tokens, em `style` ou em valor arbitrário (`bg-[#123456]`).
- Ícone de outro conjunto, ícone sem função ou ícone no lugar de um rótulo claro.
- Duração ou curva de animação fora das três durações e das duas curvas. Mola com rebote. Animação em
  laço que não seja o esqueleto.
- Texto em azul de marca, cinza abaixo de 4,5:1 ou estado comunicado só por cor.
- Caixa alta, texto centralizado em bloco longo, mais de um botão primário na mesma tela.
- Spinner de tela inteira. Use o esqueleto.

## 12. Como mudar um token

1. Mude o valor em `src/styles/theme.css`. Se for duração ou curva, mude também em `src/lib/motion.ts`.
2. Rode `pnpm test`: o teste da paleta confere OKLCH, gama sRGB, contraste dos pares e as durações.
3. Se criar um par novo de texto e fundo, acrescente-o em `PARES_DE_TEXTO` no teste.
4. Atualize a tabela deste documento.
5. Rode `pnpm capturas` e olhe o resultado antes de abrir o PR.
