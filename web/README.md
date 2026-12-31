# IRPF AI: web

Interface de chat do assistente de IRPF. Next.js (App Router), React, TypeScript estrito, Tailwind com
tokens próprios, Radix, Motion e TanStack Query.

O visual segue [`DESIGN.md`](./DESIGN.md). Leia antes de criar ou mudar uma tela.

> A versão do Next deste projeto tem mudanças em relação às anteriores (`proxy.ts` no lugar de
> `middleware.ts`, Cache Components). Antes de mexer em rota, layout ou configuração, leia o guia
> correspondente em `node_modules/next/dist/docs/`. Veja também `AGENTS.md`.

## Rodar

Requisitos: pnpm 11. O Node (24.15 ou mais novo) é baixado pelo próprio pnpm, por causa do
`devEngines` do `package.json`.

```bash
pnpm install
```

O navegador só fala com o domínio do web. O Next repassa `/api/*` para a API pela variável
`API_INTERNAL_URL`, lida em tempo de execução. Sem ela, `/api` responde 502.

**Com a API de mock** (dados sintéticos, sem backend), em dois terminais:

```bash
pnpm mock:api                                        # API de mock em http://127.0.0.1:8787
API_INTERNAL_URL=http://127.0.0.1:8787 pnpm dev      # app em http://localhost:3000
```

Login do mock: usuário `consultor`, senha `irpf-demo`. Essas credenciais só existem no mock
(`mocks/handlers.ts`).

**Com uma API de verdade**, aponte `API_INTERNAL_URL` para ela. A URL vem sempre do ambiente: nunca
escreva endereço de deploy em arquivo versionado.

## Scripts

| Comando                | O que faz                                                                         |
| ---------------------- | --------------------------------------------------------------------------------- |
| `pnpm dev`             | Servidor de desenvolvimento                                                       |
| `pnpm build`           | Build de produção                                                                 |
| `pnpm start`           | Serve o build                                                                     |
| `pnpm lint`            | ESLint e conferência de formatação (Prettier)                                     |
| `pnpm format`          | Formata o código                                                                  |
| `pnpm typecheck`       | Gera os tipos das rotas e roda o `tsc`                                            |
| `pnpm test`            | Testes de unidade e de componente (Vitest, Testing Library, MSW)                  |
| `pnpm e2e`             | Fluxos principais no navegador, com checagem de acessibilidade (Playwright e axe) |
| `pnpm e2e:development` | A pergunta e a resposta no ambiente de development, só a pedido                   |
| `pnpm capturas`        | Gera as capturas de tela para aprovação visual                                    |
| `pnpm mock:api`        | Sobe a API de mock                                                                |

O `e2e` e as `capturas` usam o build de produção: rode `pnpm build` antes. Na primeira vez, instale o
navegador com `pnpm exec playwright install chromium`. As capturas saem em `.capturas/`, ou na pasta
indicada em `CAPTURAS_DIR`.

O `e2e` sobe a API de mock e o app em portas livres, escolhidas a cada execução, e nunca reaproveita
um servidor que já estava no ar: duas execuções na mesma máquina (em worktrees diferentes) não se
cruzam, e um serviço de outro projeto numa porta comum não atrapalha. Para fixar as portas, use
`E2E_PORTA_WEB` e `E2E_PORTA_MOCK`; se a porta fixada estiver ocupada, a execução falha logo.
Os testes rodam juntos contra a mesma API de mock, e cada um entra com um usuário só dele: as
conversas que um cria não aparecem na lista do outro. A data do navegador é fixa (`fixarRelogio`), mas
o resto do relógio é o real: com `page.clock`, cada animação começaria até dois segundos atrasada.

Antes de abrir PR: `pnpm lint`, `pnpm typecheck`, `pnpm test` e `pnpm build` verdes.

O `e2e:development` faz uma pergunta ao app de development, no navegador, com a API e o grafo do
ambiente. Fica fora do CI, porque precisa de credencial:

```bash
railway run -e development -s api -- pnpm e2e:development
```

O endereço e as credenciais vêm das variáveis da `api`. É um roteiro próprio (`e2e/development.ts`), e não
um teste do Playwright, porque o executor de testes grava a mensagem de cada erro, com endereço, cookie e
token. O roteiro escreve só o nome de cada etapa e, na que falhou, o código HTTP. No fim apaga a conversa
que criou e encerra a sessão, também quando algo falha. Se a API não confirmou o envio, procura a conversa
por 30 segundos e, se ela não aparece, avisa que ainda pode surgir. Interrompido com Ctrl+C, ele não limpa
nada: a conversa fica em development, e a sessão vence sozinha. Sem as variáveis, ou com as de outro
ambiente, ele não faz nenhum pedido. Os testes dele, contra a API de mock, rodam no `pnpm e2e`.

## Deploy

O serviço sobe com `pnpm build` e `pnpm start`. O `next start` escuta na porta da variável `PORT`.

- **Node:** 24. O `devEngines` do `package.json` fixa a versão que o pnpm baixa, e o `engines`
  repete o major para a ferramenta que só lê esse campo. O CI roda na mesma versão.
- **Variável:** só `API_INTERNAL_URL`, o endereço da API na rede privada, sem barra no fim.
- **Verificação de saúde:** `GET /healthz` responde 200 com `{"status":"ok"}`, sem sessão e sem
  chamar a API. É o caminho para o healthcheck da hospedagem. Ele diz que o web está de pé, e não
  que a API responde: uma queda da API não pode fazer a hospedagem reiniciar o web.
- **Antes de liberar o acesso** em um ambiente novo, faça as duas conferências de "IP do cliente",
  em "Como o web fala com a API".

## Estrutura

```
src/
  app/                 rotas (App Router)
    (app)/             telas com o shell: nova conversa e /conversas/[id]
    login/             login
    c/[token]/         página pública de uma conversa compartilhada, sem o shell
    api/[...path]/     repasse do navegador para a API
    healthz/           verificação de saúde para a hospedagem
  components/
    ui/                primitivos do design system (botão, campo, selo, ícones)
    shell/             barra lateral, barra superior, lista de conversas
    conversa/          pergunta, resposta, tabela, painel de fontes, composer
    compartilhada/     a conversa do link público: markdown, fontes e os estados do link
    login/
  lib/
    api/               cliente HTTP, tipos do contrato, hooks de dados
    chat/              o chat: leitor do stream, eventos, estado do turno, cache, Conversador
    hooks/
  server/              o que roda só no servidor: repasse para a API, sessão, leituras para as páginas
  styles/theme.css     tokens do design system (fonte única)
  proxy.ts             sem cookie de sessão, leva ao login
mocks/                 dados sintéticos, handlers MSW e a API de mock
e2e/                   Playwright: fluxos e capturas
```

## Como o web fala com a API

- **Sessão:** cookie `irpf_sessao`, httpOnly, emitido pela API. O JavaScript da página nunca o lê.
- **CSRF:** o token vem de `POST` ou `GET /v1/sessao`, fica só na memória da aba e vai no header
  `X-CSRF-Token` de toda mutação. Se a API responder `csrf_invalido`, o cliente renova o token e repete
  uma vez.
- **Repasse (`/api/[...path]`):** só os prefixos `v1/sessao`, `v1/conversas`, `v1/chat` e
  `v1/compartilhados` saem pelo domínio do web, e só os headers de uma lista fechada atravessam. O corpo
  é repassado em stream, para o SSE do `/v1/chat` chegar evento a evento. É um route handler, e não um
  `rewrites()`, porque a compressão do Next segura a resposta repassada por rewrite (medido).
- **Cookies:** de cookie, o repasse leva à API só o `irpf_sessao`, e devolve ao navegador só o
  `Set-Cookie` dele.
- **Cache:** toda resposta produzida pelo repasse sai com `Cache-Control`. Vale o da API; se ela não
  mandar, o repasse responde `no-store`. A exceção é o método que a rota não exporta (PUT, por
  exemplo): o Next responde um 405 vazio antes de chamar o repasse.
- **IP do cliente:** a API limita tentativas de login por IP e lê o `X-Real-IP`. O repasse pega o
  IP no `X-Real-IP` que a borda da hospedagem informa (no Railway, é o header que a documentação
  garante), confere que é um endereço IP e manda à API, sobrescrito, em `X-Real-IP` e
  `X-Forwarded-For`. O que o navegador escrever nesses headers não passa. Sem `X-Real-IP` válido (uso
  local, por exemplo) não vai IP nenhum, e a API fica com o endereço de quem conectou.
  **No primeiro deploy de cada ambiente (#64), confirme duas coisas antes de liberar o acesso:**
  1. _A borda sobrescreve o `X-Real-IP` do cliente._ De uma mesma máquina, erre a senha em
     `/api/v1/sessao` até o limite, mandando um `X-Real-IP` diferente em cada tentativa. A API tem
     de responder 429 no mesmo ponto em que responderia sem o header. Se o 429 não vier, o valor do
     cliente está passando: não libere. (O teste bloqueia o login do seu IP pelo tempo do limite.)
  2. _O IP chega à API._ De duas redes diferentes, o bloqueio de uma não pode atingir a outra. Se
     atingir, o IP não está chegando e todos os usuários parecem um só.
- **Chat (`src/lib/chat`):** o `POST /v1/chat` responde em Server-Sent Events. A leitura é feita com
  `fetch`, e não com `EventSource`, que só faz GET e não manda o token de CSRF.
  - `abrirTurno` manda a pergunta e entrega os eventos `status`, `citations`, `verification`, `token`,
    `title` e, por fim, um único `done` ou `error`. Evento de tipo desconhecido é ignorado.
  - Todo turno leva um `turno_id` gerado no navegador. A API reconhece o turno pelo par
    `conversation_id` e `turno_id`: reenviar a mesma pergunta com os dois nunca cria um segundo
    turno (ela reemite a resposta gravada ou responde de novo no lugar). O cliente confere no
    `X-Turno-ID` e no `X-Conversation-ID` que o stream é do turno pedido.
  - Na primeira pergunta, o `conversation_id` também é gerado no navegador (#141) e vai com
    `nova_conversa: true`. A API cria a conversa com esse id; se ela já existe com este turno
    como o inicial, é o reenvio da primeira pergunta, e nada é duplicado. Assim, se a rede cair
    antes dos cabeçalhos, o reenvio cai na mesma conversa. Com outro turno inicial, a API
    responde 409 `conversa_existente`. Nas perguntas seguintes vai só o id, sem `nova_conversa`.
  - Abortar o pedido (o botão parar) encerra a leitura na hora: nenhum evento sai depois, nem os que
    já tinham chegado pela rede.
  - O `done` chega no perfil público da API (#137): texto, afirmações, citações, tabelas,
    verificação, confiança e abstenção, sem as consultas com o Cypher, o custo ou as versões de
    prompt. Mesmo assim o cliente copia campo a campo só o que a tela usa: um `done` que traga
    mais do que isso não põe nada no estado da tela nem no cache.
  - **Estado do turno (`turno.ts`).** Uma função pura leva o turno de uma fase à outra:

    | Fase           | O que está acontecendo                                          |
    | -------------- | --------------------------------------------------------------- |
    | `pendente`     | A pergunta saiu e a API ainda não disse nada                    |
    | `verificando`  | A API trabalha (eventos `status`). Não há texto: só a etapa     |
    | `recebendo`    | A verificação passou: chegam as citações, a confiança e o texto |
    | `respondida`   | Chegou o `done`. O resultado dele é a resposta inteira          |
    | `erro`         | A API recusou o pedido, ou o turno terminou em `error`          |
    | `interrompida` | A pessoa parou, ou a conexão caiu antes do final                |

    Enquanto a API verifica, o estado nem tem onde guardar texto (ADR 0002). Depois de um final,
    nenhum evento muda o turno; só uma nova tentativa o leva de volta a `pendente`, com o mesmo
    `turno_id`. `mensagensVisiveis` junta as mensagens da conversa com as do turno local sem
    repetir o turno que a API também já guardou.

    A pergunta tem duas versões. A original só serve para enviar e reenviar: fica no registro
    interno do Conversador e nunca vai para o turno que as telas recebem, para o cache, para log
    ou para URL. A que vai para o histórico (`pergunta`, a única que o turno guarda) tem cada CPF
    trocado por `<cpf:oculto>`, pela mesma busca que a API faz antes de guardar a pergunta
    (`cpf.ts`). Quando a conversa já tem a pergunta do turno como a API a
    guardou, é essa que aparece e que fica no cache; o turno local só lhe dá o estado. Na tela, os
    dois tokens aparecem como `[CPF]` (`textoLegivel`), e por isso nada muda quando a versão da API
    chega. A troca é só para mostrar: o cache guarda o texto como veio.

    O nome da conversa tem uma barreira a mais (`tituloLegivel`): a API o guarda sem CPF, e, se um chegar em
    claro, ele também aparece como `[CPF]`, na lista, no cabeçalho, na confirmação, no aviso e no que o
    leitor de tela ouve. A busca lê o nome como a API lê: normalizado inteiro, em que a letra e o acento
    solto viram um caractere só, e com os mesmos separadores. Só o CPF muda: "1º" e "m²" ficam como vieram.
    A exceção é o nome com um CPF em que a normalização junta letras, como a sílaba coreana escrita em
    partes: ele sai normalizado inteiro, com "1o" e "m2".

  - **Erros (`erros.ts`).** Cada erro tem uma saída: `reenviar` (todo erro que chega pelo stream,
    falha do servidor, 409 e 429), `entrar` (sessão expirada) ou `nenhuma` (conversa que não existe
    mais, pedido inválido). O `turno_divergente` pede um `turno_id` novo; o `turno_em_andamento`
    manda esperar.
  - **Cache (`cache.ts`).** O que um turno muda no cache do TanStack Query sem esperar a API: a
    conversa sobe ao topo da lista ao enviar, a conversa nova entra na lista, o título do evento
    `title` vale na lista e na conversa aberta, e o turno respondido entra na conversa no lugar do
    que ela já tinha do mesmo `turno_id`.
    - Se a API recusar o pedido, a subida é desfeita na lista que ainda começa pelas páginas que a
      subida deixou: a ordem de antes volta na hora, e as páginas carregadas depois ficam. A lista
      que mudou de outro jeito (foi relida, recebeu outra conversa) fica como está e é relida.
    - Se a lista está no meio de uma leitura, o acerto se repete quando ela termina. A leitura da
      página seguinte grava de novo a ordem com que começou, com a página nova no fim; reler antes
      disso cancelaria a leitura, e a página se perderia.
    - O título que a pessoa deu nunca é trocado, e o definitivo só dá lugar a outro definitivo.
  - **Conversador (`conversador.ts`).** Guarda os turnos que a aba abriu, fala com a API e mantém o
    cache em dia. Fica acima das telas (`ProvedorDoChat`): trocar de conversa não interrompe um
    turno. Cada conversa tem um turno em andamento por vez.
    - As ações são `enviar`, `parar` (o turno fica na tela como interrompido), `tentarDeNovo` e
      `descartar`. As telas leem com `useTurnoDaConversa(id)` e `useTurno(turnoId)`.
    - **O que vai para a API** é a pergunta como a pessoa escreveu. Na tela e no cache fica a versão
      sem CPF, até a da API chegar.
    - **Retomada sem duplicar.** Toda nova tentativa manda a mesma conversa e o mesmo `turno_id`.
      Enquanto a API responde 409 `turno_em_andamento`, o Conversador espera e pede de novo (seis
      esperas, 20 s ao todo). Se a conexão cai no meio, ele tenta de novo sozinho uma vez. Depois
      disso o turno fica interrompido, e a decisão é da pessoa.
    - **Primeira pergunta.** O id da conversa nova nasce com o turno (`novoConversaId`) e vai em
      todo pedido até a API confirmar a conversa, quando os cabeçalhos chegam. Só então ele passa
      a ser a conversa do turno, e a tela inicial navega: ninguém é levado a uma conversa que
      pode não existir. Se o pedido caiu antes dos cabeçalhos, a conversa pode ter sido criada
      sem o navegador saber; o reenvio leva os mesmos ids e cai nela. Quem a abre pela lista
      nesse meio-tempo encontra a primeira pergunta como ela está nesta aba (em andamento, ou
      parada com a nova tentativa), e vale a regra de um turno por conversa. Com 409
      `conversa_existente`, ou quando a nova tentativa troca o `turno_id`, o id da conversa
      também é trocado. O id recusado deixa de valer na hora: ele é de outra conversa, e a
      pergunta recusada não aparece nela nem entra no cache dela; fica na tela inicial, com a
      nova tentativa.
    - **Cada turno no seu lugar.** A API lê a conversa por turno, na ordem das perguntas (#182). O turno
      retomado é respondido onde está, mesmo que outra aba tenha perguntado depois. Só o que a conversa
      ainda não tem vai no fim (`mensagensVisiveis`, em `turno.ts`).
    - **Turno parado que dá lugar a outra pergunta.** A pergunta dele passa para a conversa do
      cache, com o estado em que parou, e continua na tela enquanto a seguinte é respondida.
    - **A resposta que a API guardou vale mais que o turno parado.** Se a conversa relida já traz a
      resposta de um turno que a aba deu por interrompido ou com erro (a resposta se perdeu só no
      caminho de volta), é a resposta que aparece, e o turno parado não a apaga do cache.
    - **Cada tentativa responde por si.** O que uma tentativa desfaz ou relê depende do desfecho
      dela, mesmo que outra já tenha começado no mesmo turno. Quem escuta os avisos pode parar,
      descartar ou tentar de novo dentro do próprio aviso, e um ouvinte que lança não prende o
      turno.
    - Ao terminar, a lista e a conversa são relidas: a API é a verdade sobre o que o turno deixou.
      A releitura espera a leitura que estiver em curso, para não cancelar a página que ela traz.
      A API grava o título definitivo sem avisar quando ele não fica pronto até o final. Por isso
      a lista é relida mais uma vez depois de 5 s quando o turno termina com o título ainda
      provisório, ou sem título novo num turno em que a API o reavalia (o 1º e o 3º). Título que a
      pessoa escreveu nunca pede essa releitura.
    - **Encerrar** (a aba sai da sessão) vale também para a tentativa que estava terminando: ela
      não grava mais nada no cache e não marca releitura. Vale ainda para o que esperava uma
      leitura da lista terminar (a releitura e o desfazer da subida): a leitura segue e a página
      chega, mas nada mais é gravado nem relido por conta do turno.
    - Sessão expirada leva ao login. Conversa excluída e pedido inválido não têm nova tentativa.
  - **Nas telas.** O campo da pergunta envia com Enter e pelo botão.
    - **Conversa nova** (`tela-nova-conversa.tsx`): a pergunta fica no campo até a API devolver a
      conversa, e aí a tela vai para a página dela, onde o turno segue. Se o envio falha antes
      disso, o motivo aparece sob o campo; enviar o mesmo texto de novo repete o mesmo turno.
      Quem escolhe outro lugar no menu depois de enviar não é levado à conversa nova: o Shell
      avisa a tela por `useChegada`, e por isso todo link do menu usa `aoNavegar`. A gaveta segura o
      foco até sair da tela: quem precisa movê-lo depois da escolha usa `depoisDoMenu`. "Nova conversa"
      recomeça a tela em branco, e a pergunta enviada segue na conversa dela, na lista. Antes de a
      API criar a conversa o envio ainda pode falhar: a pergunta só sai do campo depois.
    - **Conversa** (`tela-conversa.tsx`): a pergunta entra na hora, e a tela rola até ela. Enquanto
      a API trabalha, o lugar da resposta mostra só a etapa (`andamento.tsx`), nunca o texto. Quando a
      resposta chega, a pergunta vai para o alto da área de leitura, e a resposta é lida do começo. Dá para
      escrever a pergunta seguinte, que só sai quando a resposta chega. A que parou e deu lugar a
      outra continua no lugar dela, com o mesmo aviso, enquanto a pessoa está na conversa, mesmo
      que não tenha chegado à API (`comDeixadas`, em `turno.ts`). O leitor de tela ouve cada
      etapa e, no fim, "Resposta recebida." ou o motivo da falha. O desfecho sai pela região única
      do app (`src/components/shell/anuncios.tsx`), que já está na página quando a conversa monta.
    - **Parar.** Com uma resposta em andamento, o botão de enviar vira o de parar, e `Esc` no campo
      faz o mesmo. Na conversa, a pergunta fica com o aviso "Você interrompeu esta resposta." (sem
      cor de erro: foi uma escolha) e com **Tentar de novo**, que repete o mesmo turno no mesmo
      lugar e leva o foco ao campo. Na conversa nova, a pergunta continua no campo, e enviar de novo repete o turno.
      O botão é um só e troca de papel no próprio clique. Por isso o clique em parar cancela a
      ação padrão, e o segundo clique de um clique duplo e a repetição da tecla presa não contam
      em nenhum dos dois papéis: nem param o que acabou de sair, nem enviam o rascunho.
    - **Tentar de novo** aparece só quando a repetição pode resolver (`reenviavel`, em `turno.ts`):
      interrupção, queda de conexão e erro que a API aceita reenviar.
    - **Foco.** Quem chega à conversa pelo envio da primeira pergunta continua com o foco no campo,
      mesmo que a resposta tenha terminado antes de a página montar: a tela inicial avisa a da
      conversa por `useChegada`. O aviso diz também qual turno a tela acompanha, para anunciar o
      desfecho, e vale só para a próxima tela que abrir, seja ela qual for. Quem desiste da ida e
      abre a conversa depois, pela lista, não ouve um desfecho antigo nem perde o foco. A página pode
      demorar: quem já escreve em outro campo quando ela abre, ou está em um menu, em um diálogo ou no
      aviso com o "Desfazer", continua lá (`focoEmUso`).
    - **Fontes** (`painel-fontes.tsx`): cada uma tem o nome do nó como título e a chave estável
      embaixo. Saldo, movimento e fato fiscal não têm nome: vale o que registram ("R$ 915.400,00",
      "Doação efetuada"). As propriedades saem sempre na mesma ordem, e nada se repete.
      `vocabulario.ts` tem os nomes em português e o que cada propriedade guarda (ADRs 0001 e
      0003): só a de vocabulário é traduzida e só a de data muda de formato. O texto livre, como a
      discriminação de um bem, sai como veio, com `[CPF]` no lugar do pseudônimo. Propriedade ou
      termo que ele não conhece só perde os sublinhados: o que for novo na API pede uma entrada lá
      quando isso não bastar.
    - **Renomear** (`renomear.tsx`, na lista). O nome em edição vive em `Edicoes`
      (`src/lib/chat/edicoes.ts`), acima da lista, por conversa: a gaveta fecha, a releitura falha, e
      o pedido em curso e o texto sem confirmação continuam lá. Um pedido de cada vez por conversa,
      e nada é reenviado sem a pessoa pedir. O texto como foi escrito pode ter um CPF: fica só no
      campo e no pedido, e por isso a gravação não é uma mutação do TanStack Query, que o guardaria.
      Quem desiste de um nome sem confirmação vê a lista relida: o pedido pode ter valido. A falha é dita
      uma vez por tentativa, pela região de avisos, esteja o campo onde estiver. O texto sob ele só o
      descreve: a linha entra na página outra vez quando a conversa muda de grupo ou a gaveta reabre.
    - **A conversa que muda de grupo** é outra linha na página, porque cada data é uma lista. A de antes
      sai com animação e já não responde (`inert`): não grava o nome que estava sendo escrito. Quem estava
      nela continua na nova, no mesmo controle e com a mesma seleção (`acompanharOFoco`, em `linhas.ts`). A
      que volta ao grupo com a animação no meio retoma a linha que estava saindo, e a lista confere isso a
      cada desenho. Acontece, por exemplo, quando a API recusa a pergunta de uma conversa antiga, e ela
      volta de "Hoje" para a data que tinha.
    - **O nome confirmado e as leituras em curso.** Ele vale na hora, na lista e na conversa aberta. Uma
      leitura que começou antes pode trazer um anterior: quando ela termina, o último confirmado de cada
      conversa volta ao lugar, e só depois vem a releitura (`noFimDaLeitura`, em `cache.ts`). A espera é
      uma por leitura, e não uma por pedido: gravar no cache avisa quem espera no meio da gravação, e
      um pedido velho terminaria depois do novo.
    - **A página e a lista podem discordar** do título, ou de a conversa estar arquivada, quando a página
      foi lida antes da mudança e chegou depois. Do título, vale o da pessoa sobre o automático, e este
      sobre o provisório; no empate, o da lista (`conferirComALista`, em `cache.ts`). Se ela está
      arquivada, quem diz é a lista. As mensagens são as da página, e as duas são relidas. Também pedem a
      releitura a página que diz que a conversa é de uma lista em que ela não está, e a que concorda com
      uma lista que ainda vai ser relida: as duas podem ter o de antes.
    - **Excluir e desfazer** (`excluir.tsx`, um diálogo só para a página, e `aviso-de-saida.tsx`, no pé da
      lista). As excluídas vivem em `Saidas` (`src/lib/chat/saidas.ts`), acima da lista: ela as esconde e
      a tela da conversa diz "Conversa excluída", venha o dado de onde vier. Uma leitura antiga ou uma
      página a caminho não as traz de volta. O aviso fica 5 s na tela; a API desfaz por 30 s, e é o menor
      dos dois que vale. Os 30 s correm em `Saidas`, com ou sem o aviso à vista.
      Ao desfazer, a conversa reaparece na hora no lugar que a data dela pede (`aplicarLugar`, em
      `cache.ts`), mesmo com a lista sendo lida sem ela.
    - **Arquivar e desarquivar** (`useArquivar`, em `saida-da-lista.ts`) também são de `Saidas`, com o mesmo
      aviso, e desfazer é o pedido contrário. Não há confirmação antes, porque nada se perde. A linha espera
      a resposta no lugar (`aria-busy`); com ela, `aplicarLugar` passa a conversa de uma lista para a outra.
      Sem ela, o aviso diz que não foi possível confirmar e oferece tentar de novo, e as listas são relidas.
      Pedidos diferentes para a mesma conversa saem um depois do outro: dois no ar podem valer na ordem
      trocada. Repetir o que está no ar não é outra tentativa.
    - **A resposta que saiu antes de uma mudança confirmada nunca a desfaz.** A leitura que estava no ar
      quando a API confirmou saiu antes: o que ela diz daquilo é descartado quando ela chega
      (`noFimDaLeitura`, em `cache.ts`), e ela é refeita. Vale para as listas e para a primeira leitura da
      página da conversa, que o TanStack não refaz a pedido: dela ficam as mensagens e o nome, e a marca de
      arquivada é a da última mudança. A leitura que falha não é refeita sozinha.
      Sem confirmação da API, não há o que descartar, mas a releitura pedida vale do mesmo jeito (`reler`):
      a primeira leitura da página chega como a API a viu, e outra sai em seguida.
    - **Fora das listas, o nome é o que a lista dizia** quando a conversa saiu, e é o que o aviso guarda. A
      página dela só o troca se está aberta e diz um nome que chegou depois (`conversaNaTela`, em
      `cache.ts`): o título automático, ou o que a releitura trouxe de outra aba. A página que a pessoa
      visitou e deixou fica no cache com o nome de quando foi lida, e não diz nada; nem a aberta, enquanto
      repete o que já dizia. Na volta, sem nada mais novo na tela, a linha entra com o que a API confirma.
      O pedido feito pela linha guarda, ao sair, o que a tela dizia e o nome que a página tinha
      (`nomeDeAntesDoPedido`): a releitura que outro pedido provocou pode tirar a linha da lista antes de
      a resposta chegar. O desfazer não mexe nisso, e o aviso segue com o nome que já mostrava.
    - **Quem volta com o foco termina inteiro à vista** (`mostrarOFoco`, em `linhas.ts`). A linha cresce do
      zero, e no fim a lista rola até onde o link dela vai ficar, e não até onde ele está: o grupo pode ainda
      estar deslizando, e com ele parado o link passaria da borda. A conta usa `offsetTop`, que o deslize
      não muda.
    - **Cada conversa que sai tem o seu aviso**, com o nome dela. O que acontece com uma não mexe no aviso
      das outras, nem em quem está nele. Com a pessoa em um deles, nenhum some. A conversa que sai de novo
      troca o que o aviso dela diz, no mesmo lugar. Com um pedido dela no ar, ele espera a resposta.
    - **Nenhum aviso muda de lugar enquanto está na tela** (`lugaresDe`, em `aviso-de-saida.tsx`). Se os de
      cima descessem quando um de baixo sai, o clique de quem ia desfazer uma conversa cairia em outra. O
      lugar de quem sai fica vazio, e quem entra depois o ocupa; com a pessoa ali, quem entra vai para
      cima. A altura do aviso também é a mesma em todas as fases dele.
    - **Os avisos juntos ocupam no máximo metade do espaço que dividem com a lista**, e daí em diante rolam,
      até o que acabou de entrar. Na tela mais baixa cabe sempre um inteiro. Sem a pessoa ali e sem nenhum
      inteiro à vista, a pilha rola até o mais perto.
    - **O clique vale no aviso em que a pessoa deixou o mouse** (`useMira`, em `mira.ts`). Ao excluir pelo
      teclado, o foco vai para o aviso novo e a pilha rola até ele: outro aviso pode ficar debaixo do mouse
      parado, e o clique ali não faz nada até o mouse se mover. O teclado e o toque valem sempre, e a roda
      escolhe o que ela traz.
    - **A lista das arquivadas** ocupa o lugar da principal na barra lateral (`ListaConversas` com
      `arquivadas`). Qual das duas está à vista é estado do Shell, e a barra e a gaveta mostram a mesma. Ela
      só é lida quando é aberta. Uma pergunta nova não desarquiva a conversa: é a regra da API, e a tela diz
      "Arquivada" ao lado do título.
    - **Excluir sem resposta é dúvida**, como no link público: a confirmação continua aberta, com "Não foi
      possível confirmar a exclusão", e a lista é relida. Se a repetição responde 404, ela já não existia,
      e o resultado é o mesmo. O mesmo vale para o desfazer: um 404 pode ser da que já voltou, e só lendo a
      conversa se sabe. Até a API responder, ela continua como excluída. Se a pessoa não tentar de novo,
      `Saidas` pergunta sozinho, com esperas cada vez maiores.
    - **A resposta em andamento** de uma conversa excluída continua enquanto dá para desfazer, e volta com
      ela. Ela é interrompida quando o aviso sai ou, com o menu fechado, quando os 30 s passam. O que
      chegar nesse meio não é anunciado.
- **Tipos:** `src/lib/api/tipos.ts` segue o contrato combinado nas issues #59 e #60. Quando o OpenAPI das
  rotas de conversa for publicado, o arquivo passa a ser gerado com `openapi-typescript`.

## Compartilhar a conversa

O botão "Compartilhar" fica no cabeçalho da conversa e abre um diálogo
(`src/components/conversa/compartilhar.tsx`) com três ações: criar o link público somente leitura,
copiar e revogar. Só quem está na conversa, com sessão, chega a ele.

- **Criar.** `POST /v1/conversas/{id}/compartilhar`. Há um link ativo por conversa: repetir devolve o
  mesmo. O link mostra a conversa como estava ao ser criado; se ela mudou depois, o diálogo avisa e
  diz como compartilhar a versão atual (revogar e criar outro). Sem resposta na conversa, o botão
  fica desligado e diz por quê.
- **O endereço** é montado no navegador: a origem do próprio app, `/c/` e o token. Nada da conta nem
  da conversa vai nele. O token que a API devolve só vira endereço se estiver no formato (43
  caracteres de base64 de URL); fora dele, é falha ao criar, e não um link que não abre.
- **Copiar.** Usa a área de transferência do navegador e confirma na tela, no botão ("Copiado") e
  no aviso. Sem permissão para copiar, o diálogo seleciona o link no campo e diz para usar o atalho
  do teclado.
- **Revogar.** Pede confirmação, dizendo a consequência. `DELETE` na mesma rota. A página pública
  passa a responder 404 na hora, com a mesma página neutra de um link que nunca existiu. Um link
  novo tem outro endereço. Só o 204 confirma a revogação.
- **Nada muda na tela antes de a API responder.** O link só aparece quando existe, e só some quando
  foi revogado. Depois da resposta, o link (ou a falta dele) é gravado na conversa em cache e na
  lista, e a conversa é lida de novo. Ela também é lida ao abrir o diálogo e quando um pedido falha:
  a API pode ter feito o que foi pedido e a resposta ter se perdido. O diálogo diz o que a leitura
  mostrar; se nem ela responde, diz que o link pode continuar no ar. Com a sessão expirada, vai ao
  login.
- **Pedido sem resposta é dúvida, e não falha.** Só um 4xx garante que nada foi feito. Se a conexão
  cai, vem um 5xx ou a resposta está fora do contrato, a API ainda pode gravar o pedido, até depois da
  revogação que o cancelou e de uma leitura que não mostrou link nenhum.
  - Enquanto ela pode, a conversa é relida a cada 5 segundos. Sem link na leitura, o diálogo diz que
    ele pode estar no ar, e nunca que não ficou. Se ele aparecer, dá para revogar ali mesmo.
  - Vale também para os pedidos seguintes: revogar outro link nesse meio-tempo diz que a criação
    anterior ficou sem resposta.
  - A dúvida acaba quando o link aparece, ou com uma leitura sem link iniciada 2 minutos depois da
    falha. O prazo vem dos limites da API (`core/config.py`): a sessão no Redis (2 s), a espera por
    conexão e a conexão ao Postgres (5 s cada) e até seis comandos de 15 s somam 102 s. Se eles
    mudarem, `PODE_GRAVAR_MS` muda junto.
  - A revogação sem resposta também pode ser gravada depois. A conversa é relida pelo mesmo prazo, e
    a tela acompanha.
- **Uma operação de cada vez por conversa** (`useLinkPublico`, em `src/lib/api/compartilhamento.ts`).
  Dois pedidos que se cruzam no caminho podem terminar na ordem trocada e deixar no ar um link que a
  tela diz não existir. Por isso o pedido em curso segura os outros, mesmo que o diálogo feche e
  abra de novo ou que a pessoa troque de conversa e volte: ao reabrir, é ele que aparece.
  - **Nada começa com o diálogo fechado.** Ele continua na página, com o foco, enquanto sai da tela: o
    Enter que vem logo depois do Esc não cria nem revoga.
  - **Fechar o diálogo, ou sair da conversa, cancela a criação em curso.** Não basta interromper o
    pedido no navegador, porque a API pode já tê-lo recebido: a resposta é esperada, e o link que
    nasceu é revogado em seguida, como parte da mesma operação.
  - **A revogação em curso não se cancela.** Fechar não pode deixar no ar um link que a pessoa
    mandou tirar.
  - Com o diálogo fechado, o aviso "O link pode estar no ar" aparece ao lado do botão se a operação
    falha e o link continua lá, se um link aparece sem a pessoa ter visto ou se há dúvida. Ele sai
    quando ela vê no diálogo o que houve; na dúvida, só quando ela acaba.
  - A trava e a dúvida são desta aba. Recarregar a página perde as duas: a conversa é lida de novo, e
    o que a API tiver feito até ali aparece.
    Se outra aba tiver acabado de criar o link desta conversa, cancelar a criação aqui revoga esse
    mesmo link: há um só por conversa, e a API devolve o que já existe.
- **O conteúdo do diálogo só existe com ele aberto**, em um componente à parte: a conversa também é
  montada no servidor, onde não há `window` para dizer a origem do endereço.
- **Teclado e leitor de tela.** O foco começa na ação do passo (criar, ou copiar se já há link), vai
  para o controle que entra a cada passo e volta ao botão "Compartilhar" ao fechar. Depois de
  revogar, vai para o diálogo, e não para "Criar link": um Enter a mais criaria outro link. O
  resultado de cada ação é anunciado.

Testes: `compartilhar.test.tsx` (cada passo, as falhas, o foco, os pedidos atrasados, seguros antes
de chegar ao mock, e os que ficam sem resposta e são gravados depois),
`compartilhar.servidor.test.tsx` (a conversa montada sem navegador) e `e2e/compartilhar.spec.ts`
(pelo teclado, com o link aberto em uma janela sem sessão antes e depois de revogar; a criação e a
revogação atrasadas; a criação sem resposta, até o link nascer ou o prazo acabar; e no celular).

## Link público (`/c/<token>`)

A página que abre o link somente leitura de uma conversa. Abre sem sessão (`rotaPublica`) e fica fora
do shell do app.

- **De onde vem o conteúdo.** Só da rota pública da API (`GET /v1/compartilhados/{token}`), lida no
  servidor durante a renderização (`src/server/compartilhado.ts`). O pedido vai sem cookie: quem tem
  sessão vê o mesmo que qualquer outra pessoa, e a página nunca lê `/v1/conversas`. O navegador não
  pede nada à API.
- **O que aparece.** O retrato que a API congelou ao compartilhar, como ele veio: a pergunta resumida
  (ou a indicação de omitida), a resposta em markdown com tabelas e as fontes por tipo de nó (a
  chave, o trecho citado e o selo de proposto). Nome de pessoa chega como `[nome]`, e documento
  como `[CPF]`, `[CNPJ]` ou `[número]`. A página mostra as máscaras e não tenta desfazê-las.
- **O que não aparece.** Campo de pergunta, barra lateral, dado da conta e link para dentro do app.
  Do retrato, só os campos do contrato chegam ao HTML (`compartilhadoDe`): um campo a mais na
  resposta da API (custo, consulta ao grafo, id interno) fica de fora.
- **CPF, CNPJ e número longo: a última barreira é sobre o texto que a pessoa lê.** A API já
  entrega o retrato sem eles. O web confere de novo (`lib/publico/numeros.ts`), com a mesma regra
  da API (#193):
  1. A busca é no texto **visível normalizado**, e não nas variações de formato: compatibilidade
     Unicode (NFKC), algarismo de qualquer escrita, sem o que não ocupa lugar na tela (largura
     zero, hífen invisível, marca combinante, caractere de controle), e com toda sequência de
     espaços (espaço, tabulação, espaço que não quebra, espaço fino, preenchimento em branco,
     quebra de linha) lida como um espaço só, que é como o navegador a mostra.
  2. A unidade é a **sequência inteira** de algarismos ligados por nada ou por até três
     separadores seguidos. Separador é **qualquer caractere que não seja letra, algarismo nem
     vírgula**: espaço, ponto, hífen, barra, parêntese, dois-pontos, aspas, asterisco, sinal de
     mais, símbolo, emoji (um só, embora ocupe duas unidades UTF-16). Não há lista para furar. A
     letra corta a sequência, e a vírgula também: é ela que deixa o valor em reais em claro. A
     letra modificadora (`ʼ`, `ˋ`, `ー`) é sinal, e liga. Não importa o dígito verificador (CPF
     digitado errado é dado pessoal).
  3. **A marca escrita como texto é transparente.** O HTML da resposta não é interpretado: aparece
     na tela como foi escrito. Por isso `<b>529</b>.982.247-25` é um CPF que a pessoa lê. Dentro
     da marca (`<b>`, `</b>`, `<br>`, o comentário `<!-- -->`, a entidade `&nbsp;`, o byte em
     codificação de URL `%2F`, com ou sem a barra de escape antes) nada corta a sequência e nada
     conta no limite de três. O algarismo escrito dentro da marca aparece na tela como os outros,
     e conta: o número em um `title="…"` sai, e `529<982>247<b>25` e `529.982.247%25` também.
     `a < b`, com espaço, não é marca, e o pseudônimo `<cpf:…>` continua sendo pseudônimo.
  4. Toda sequência com **11 dígitos ou mais** sai, do primeiro ao último algarismo: 11 vira
     `[CPF]`, 14 vira `[CNPJ]`, qualquer outro tamanho vira `[número]`. Um CPF seguido de um ano
     forma 15 dígitos e sai inteiro. Com menos de 11, fica como veio: data, ano, e valor em reais.
     O rótulo conta os algarismos de fora das marcas quando eles bastam (o `<h2>` no meio de um
     CPF não muda o rótulo).
  5. O que já chega trocado (`[CPF]`, `[CNPJ]`, `[número]` ou o pseudônimo `<cpf:…>`) **vale por
     algarismo**: o algarismo ligado a ele é o resto do mesmo número, e o trecho inteiro vira
     `[número]` (`12.[número]`, `[CPF] 2024`). Rótulo sem algarismo ligado fica como está.
  6. **O texto é conferido em toda leitura possível**: como está na tela e, se tem codificação de
     URL ou entidade, também com elas abertas, em qualquer ordem, até não haver leitura nova. A
     entidade é lida como o HTML a lê: em código, ou pelo nome, também sem o ponto e vírgula nos
     nomes antigos (`529&nbsp982`). Sai a união do que cada leitura acha, porque nenhuma dispensa
     as outras: em `529.982.247%25` só a da tela vê o CPF (aberto, o `%25` leva os dois últimos
     dígitos), e em `529%252E982…` ou `cpf%3A9f2c…` só a aberta vê. O sinal que a tela mostra onde
     não há caractere (código sem uso, sinal de substituição) é lido como sinal e também como
     nada: o markdown põe um U+FFFD no lugar do controle escrito em código, e `c&#1;pf:` chega à
     regra com ele entre o `c` e o `pf:`. Um texto com mais de 32 leituras sai inteiro, como
     `[número]`: não dá para dizer o que há ali.
  7. **A regra é reaplicada ao resultado até não achar mais nada**: o rótulo que entrou pode ficar
     ao lado de um algarismo que antes nada ligava a ele. Se cinco voltas não bastam, o texto sai
     inteiro.

  **O pseudônimo também vira `[CPF]`** (`lib/publico/pseudonimo.ts`): `<cpf:…>`, com qualquer
  miolo, ou só `cpf:` e o miolo, que são quatro hexadecimais ou mais. As partes dele (cada letra,
  os dois-pontos, cada hexadecimal) se ligam como os algarismos do número: por nada ou por até
  três separadores, com a marca transparente (`cpf: 5a3c 5a3c…`, `C.P.F.: 5a3c…`,
  `cpf:5a3c<i>5a3c…</i>`). A marca também pode ter uma parte dele dentro
  (`<!-- cpf:5a3c<i>5a3c…</i> -->`): cada uma é tentada dos dois jeitos, saltada e lida. "CPF: de
  acordo com…" não é um, porque o miolo não termina com letra colada; com oito hexadecimais
  seguidos no fim já não é palavra, e sai mesmo assim (`cpf:5a3c…5a3cxyz`).

  Onde a regra é aplicada:
  - no título, na pergunta e nas fontes, que são texto simples e a página mostra como vieram
    (`compartilhadoDe`);
  - na resposta, **uma vez só, no servidor, na árvore do markdown já interpretado**
    (`rehypeSemNumero`), antes de existir HTML. Nada é trocado no markdown cru: `529\.982…`,
    `529&period;982…`, `529&#32;&#32;982…` e `**529**.982…` só viram um CPF na tela, e trocar um
    pedaço antes parte o número (`**12**.345.678/0001-00` ficava `12.[número]`). A unidade é o
    **bloco** (parágrafo, título, item de lista, célula, bloco de código): o texto visível dele é
    montado atravessando negrito, itálico, código, link e texto alternativo de imagem, e a regra
    vale para esse texto inteiro. O bloco que tem algo a trocar vira **texto simples, inteiro**:
    perde a formatação, e não sobra pedaço do número. Atributo com número longo (endereço de
    link, dica, id de nota, classe), conferido nas mesmas leituras, sai inteiro, e o link fica na
    página só como texto;
  - no número que o navegador escreve antes do item de uma lista numerada, que aparece na tela e
    não está no texto: ele conta como começo do item. Se completa um número longo (`529.` e
    `982.247-25`), o texto sai e a lista vira lista de marcadores.

  **O markdown da resposta só existe no servidor.** Ele sai de `compartilhadoDe` como a API
  mandou, sem conferência, e só o `MarkdownPublico` o lê. Os dois componentes da página
  (`markdown-publico.tsx` e `conversa-compartilhada.tsx`) importam `server-only`: usá-los em
  componente de cliente quebra o build. Não passe o `conteudo` de uma resposta a um componente de
  cliente nem o use como texto (descrição, resumo): ele iria para o navegador sem máscara. O e2e
  confere que o markdown cru não está no HTML nem no que a página embute para o navegador.

  Blocos diferentes não são emendados: o número de uma célula não se junta ao da célula ao lado,
  nem o de um item ao do item seguinte, senão uma tabela de anos viraria `[número]`.

  **O que a regra esconde a mais, de propósito** (só aqui, no retrato público; na conversa, CNPJ e
  números aparecem como sempre): telefone com DDD, período escrito como `01/01/2026 - 31/12/2026`
  ou `2024 (01/01/2024 a 31/12/2024)`, anos seguidos sem vírgula, número de processo, linha
  digitável, a conta com 11 algarismos ou mais (`123456 * 789012`), o algarismo escrito logo
  depois de um `[CPF]` (`[CPF]: 3 documentos` vira `[número] documentos`), o número curto ao
  lado de uma marca com algarismo dentro (`Lei%2014.754%2F2023`, em que os bytes somam três
  algarismos), a vírgula e a letra escritas em codificação de URL, que não cortam, o endereço de
  link com muitos números, e o ano ou a palavra só com letras de "a" a "f" logo depois de "CPF:"
  (`CPF: 2024`, `CPF: cada titular`), que se confundem com o miolo do pseudônimo. O bloco que
  perde um número perde também o negrito, o itálico e os links dele. Na dúvida, esconde.

  **O que a regra não lê.** Letra à vista corta a sequência, de qualquer alfabeto, mesmo a que
  parece um traço (`一`). Algarismo escrito por extenso ou em outra codificação (hexadecimal solto,
  base64) não é sequência de algarismos. Do pseudônimo, o miolo sozinho não é reconhecido, nem o
  prefixo sem os dois-pontos ou com letra de outro alfabeto no lugar do "c", do "p" ou do "f".

  **O custo da leitura cresce com o tamanho do texto**, e não com o quadrado dele: cada busca é uma
  passada só, sem expressão regular que volte atrás, e o número de leituras e de voltas tem teto.
  Há teste com textos de centenas de milhares de caracteres.

  **Os casos** estão em `src/test/retrato-publico.casos.json`, com o que cada um tem de esconder
  e de mostrar e o **texto exato de cada bloco** (`blocos`): é ele que pega o pedaço de número
  que sobra ao lado do rótulo. São os mesmos da API. O teste de componente passa cada caso pela
  renderização sozinha e pelo caminho inteiro, e varre o número partido por negrito, itálico,
  código, riscado, link e marca de HTML em todo ponto, comparando a página com a regra escrita
  de outro jeito (`pelaRegra`, `algarismosQueSobram` e `revelado`, em
  `src/test/retrato-publico.ts`). O teste da regra compara as duas escritas em milhares de textos
  sorteados, e exige que nenhuma leitura do que a página mostra revele algo (`revelado`). O e2e
  abre todos no build de produção, com e sem JavaScript, e confere bloco a bloco o HTML inicial do
  servidor, o `textContent` e o `innerText`. **Ao mexer nesse caminho,
  acrescente o caso ao arquivo, com os blocos, e teste o HTML renderizado**, e não o objeto.

- **Link que não abre.** Inexistente, revogado, de conversa excluída ou com o token fora do formato:
  a mesma página, com HTTP 404, o mesmo título e o mesmo texto. Ela não diz qual é o caso. O token
  vai no caminho do pedido à API; fora do formato (43 caracteres de base64 de URL), ele nem sai do
  web. Quando a API não responde (fora do ar, prazo, resposta fora do contrato), a página é outra:
  avisa que é passageiro e oferece tentar de novo.
- **Markdown.** `react-markdown` com `remark-gfm`, renderizado no servidor: o navegador não recebe
  o código do markdown. HTML dentro do texto aparece como texto, imagem não é carregada e só
  endereço `http(s)` vira link, com `rel="noopener noreferrer"`. O alinhamento de coluna pedido no
  markdown vira classe, porque a política de conteúdo bloqueia estilo em linha. A tabela usa as
  mesmas células da conversa (`components/conversa/celula.tsx`): número à direita, código em mono,
  status como selo.
- **Cabeçalhos.** Além dos fixos e da política de conteúdo com nonce: `Referrer-Policy: no-referrer`
  (o endereço carrega o token, que é a chave de leitura) e `Cache-Control: no-store` (o link
  revogado para de abrir na hora).
- **Sem JavaScript**, a conversa de um link válido funciona inteira: as fontes abrem com
  `details`. A página de link não encontrado responde o mesmo 404, mas o texto dela é montado no
  navegador (é como o Next entrega o `notFound()`): sem JavaScript, ela fica em branco.

## Mocks

Os mesmos handlers MSW (`mocks/handlers.ts`) servem aos testes do Vitest e à API de mock. A API de mock
fica atrás do repasse do Next, então o desenvolvimento e o e2e exercitam o mesmo caminho de produção:
navegador, `/api`, API.

O `POST /v1/chat` do mock (`mocks/chat.ts`) manda os eventos na ordem e no formato da API, guarda os
turnos pelo `turno_id` e aplica as mesmas recusas (404, 409 e 422). A conversa criada ou respondida
aparece depois na lista e no `GET /v1/conversas/{id}`. Ele segue a API também nestes pontos:

- Cada CPF válido da pergunta vira `<cpf:...>` antes de ela ser comparada, guardada ou virar título
  (`mocks/pseudonimo.ts`). A chave é sorteada a cada execução do mock: não há chave real. Os
  títulos saem sem o pseudônimo.
- O desfecho do turno é gravado antes do título definitivo e do evento final. Quem sai antes disso
  deixa o turno interrompido; quem sai depois encontra a resposta gravada.
- O mock sabe que o cliente saiu em qualquer momento. Por HTTP, o fechamento da conexão cancela o
  corpo da resposta: no meio dela, pelo `pipeline`; antes de ela começar, pelo próprio servidor
  (`mocks/http.ts`). Dentro do processo (nos testes), vale também o sinal do pedido. Assim o
  pedido que o cliente abandona antes da resposta deixa o turno interrompido, e não pendente
  para sempre.
- A conversa sai por turno, na ordem das perguntas: a resposta do turno retomado vem logo depois da
  pergunta dele, mesmo que outro tenha sido respondido antes.
- Os turnos das conversas de exemplo também valem para o reenvio e para o 409.
- Cada usuário tem as suas conversas: além de `consultor`, entra qualquer `consultor+<nome>`. O que
  um cria ou muda não aparece para o outro, e o link público abre sem sessão, seja de quem for.
- `consultor+nova-<nome>` entra com a senha temporária `uma-temporaria-de-exemplo` e precisa criar a sua.
  A de `consultor+vencida-<nome>` está certa, mas já venceu.
- `GET`, `POST`, `PATCH /v1/admin/usuarios` e `POST /v1/admin/usuarios/{id}/senha` seguem o ADR 0015. Cada
  `consultor` administra e só vê as contas que criou; elas entram de verdade e começam sem conversas.
- `POST` e `DELETE /v1/conversas/{id}/compartilhar` seguem a API: um link ativo por conversa
  (repetir devolve o mesmo), o retrato congelado na hora de criar, 204 ao revogar com ou sem link,
  404 para conversa que não existe, sessão e CSRF exigidos. O token novo tem o formato do da API
  (43 caracteres de base64 de URL).
- Nas rotas de uma conversa, o id fora do formato (32 hexadecimais) é recusado com 422, e 404 fica
  para a que não existe.
- `PATCH /v1/conversas/{id}` renomeia e arquiva com as mesmas recusas do modelo da API
  (`AtualizarConversa`), comparadas caso a caso. O CPF do nome vira o pseudônimo, `atualizada_em` não
  muda e o link público segue com o nome de quando nasceu.
- `DELETE /v1/conversas/{id}` tira a conversa da lista, diz até quando dá para desfazer (30 segundos),
  derruba o link público dela e não deixa o id servir para outra. `POST …/restaurar` a devolve dentro
  do prazo, com o mesmo link público, e responde 404 depois dele ou para a que não foi excluída.
- `GET /v1/compartilhados/{token}` é a única rota sem sessão. A conversa de exemplo "Ranking de
  complexidade dos dossiês" tem link público (`TOKEN_COMPARTILHADO`, em `mocks/dados.ts`). O
  retrato segue a política da API: pergunta resumida, nome de titular como `[nome]`, só os campos
  públicos. Qualquer outro token, no formato ou fora dele, recebe o mesmo 404
  `compartilhamento_nao_encontrado`. A exceção é `TOKEN_HOSTIL`: um retrato que a API não
  entregaria, com o CPF de teste escondido no markdown, para o e2e provar a barreira do web.

Uma marca no texto da pergunta escolhe o roteiro:

| Marca na pergunta       | O que acontece                                                             |
| ----------------------- | -------------------------------------------------------------------------- |
| nenhuma                 | Resposta com fontes e tabela                                               |
| menciona imposto        | Abstenção por estar fora de escopo                                         |
| menciona carnê-leão     | A orientação da Receita, citada por inteiro                                |
| `#llm_indisponivel`     | Termina em `error` com esse código                                         |
| `#tempo_esgotado`       | Termina em `error` com esse código                                         |
| `#resposta_nao_gravada` | A primeira tentativa termina em `error`; o reenvio do mesmo turno responde |
| `#queda`                | Na primeira tentativa a conexão fecha no meio, sem evento final            |

Na API de mock há uma pausa entre os eventos, para o andamento aparecer (`MOCK_CHAT_INTERVALO_MS`,
padrão 180).

Os dados de `mocks/dados.ts` são sintéticos. Nunca coloque dado real de cliente em mock, teste ou
captura.

## Segurança

- Nenhum segredo no frontend. Não existe variável `NEXT_PUBLIC_*` neste projeto.
- **Cabeçalhos de segurança** (`src/server/seguranca.ts`):
  - Em toda resposta: `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
    `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy` desligando os recursos do
    aparelho, `Strict-Transport-Security` de dois anos, sem `includeSubDomains`, e
    `X-Robots-Tag: noindex, nofollow` (nada aqui é para buscador: nem tela, nem repasse, nem arquivo).
  - No link público (`/c/<token>`), por cima dos fixos: `Referrer-Policy: no-referrer` e
    `Cache-Control: no-store`.
  - A `Content-Security-Policy` depende do caminho:

    | Caminho                      | Política                                                      |
    | ---------------------------- | ------------------------------------------------------------- |
    | Telas (tudo o mais)          | Com um nonce novo a cada requisição, gerado no `src/proxy.ts` |
    | `/api/*` (repasse)           | `default-src 'none'; frame-ancestors 'none'`                  |
    | `/_next/*` (arquivos do app) | Nenhuma: só os cabeçalhos fixos acima                         |

  - Na política das telas, em produção:
    - script só roda com o nonce, ou carregado por um script que o tem (`'strict-dynamic'`);
    - `<style>` inline só vale com o nonce; folha de estilo em arquivo vale se for do próprio domínio;
    - não há `'unsafe-inline'` nem `'unsafe-eval'`;
    - imagem, fonte e chamada de rede, só do próprio domínio;
    - `frame-ancestors 'none'` impede embutir a página em outro site.
- **Toda tela é renderizada na requisição.** O nonce não existe no build, então não há página
  pré-renderizada (`cacheComponents` fica desligado). Não religue sem trocar a política: o HTML
  gerado no build sai sem nonce e o navegador bloqueia todos os scripts.
- **Biblioteca que cria folha de estilo no navegador precisa do nonce.** O `Provedores` o entrega ao
  Radix (trava de rolagem dos diálogos) e ao Motion. Ao adicionar outra, confira no e2e: qualquer
  bloqueio da política no console reprova o teste.
- No `pnpm dev` a política libera `'unsafe-eval'` e estilo inline, que o próprio Next exige em
  desenvolvimento.
- **Script estranho ao conferir no navegador.** Programa de segurança que inspeciona HTTPS na máquina
  (VPN ou antivírus) pode injetar um script próprio na página, com um caminho longo e aleatório no
  nosso domínio. Ele aparece na aba de rede e pode deixar no console um erro de tipo MIME vindo de
  `/login`. Confira o iniciador da requisição na aba Rede e compare com um navegador sem inspeção
  local de HTTPS. O `curl` ajuda a conferir o HTML inicial, mas scripts também podem ser carregados
  depois.
- Texto que vem da API é renderizado como texto, nunca como HTML.
- Formulário com dado sensível declara `method="post"` e só libera o botão depois da hidratação
  (`useHidratado`): antes disso o navegador enviaria por GET, com os campos na URL.
- Sair só é dado como concluído quando a API confirma. Se a chamada falha, a tela avisa que a sessão
  pode continuar ativa.
- Nada de dado pessoal em log, URL ou analytics.
- A página pública de compartilhamento não mostra metadado interno (custo, Cypher) nem dado pessoal:
  veja "Link público".
