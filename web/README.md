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

### Variáveis de ambiente

| Variável             | Para quê                                                             | Padrão |
| -------------------- | -------------------------------------------------------------------- | ------ |
| `API_INTERNAL_URL`   | Endereço da API na rede privada, sem barra no fim                    | nenhum |
| `TRUSTED_PROXY_HOPS` | Quantos proxies confiáveis há na frente do web (ver "IP do cliente") | `1`    |

## Scripts

| Comando          | O que faz                                                                         |
| ---------------- | --------------------------------------------------------------------------------- |
| `pnpm dev`       | Servidor de desenvolvimento                                                       |
| `pnpm build`     | Build de produção                                                                 |
| `pnpm start`     | Serve o build                                                                     |
| `pnpm lint`      | ESLint e conferência de formatação (Prettier)                                     |
| `pnpm format`    | Formata o código                                                                  |
| `pnpm typecheck` | Gera os tipos das rotas e roda o `tsc`                                            |
| `pnpm test`      | Testes de unidade e de componente (Vitest, Testing Library, MSW)                  |
| `pnpm e2e`       | Fluxos principais no navegador, com checagem de acessibilidade (Playwright e axe) |
| `pnpm capturas`  | Gera as capturas de tela para aprovação visual                                    |
| `pnpm mock:api`  | Sobe a API de mock                                                                |

O `e2e` e as `capturas` usam o build de produção: rode `pnpm build` antes. Na primeira vez, instale o
navegador com `pnpm exec playwright install chromium`. As capturas saem em `.capturas/`, ou na pasta
indicada em `CAPTURAS_DIR`.

Antes de abrir PR: `pnpm lint`, `pnpm typecheck`, `pnpm test` e `pnpm build` verdes.

## Estrutura

```
src/
  app/                 rotas (App Router)
    (app)/             telas com o shell: nova conversa e /conversas/[id]
    login/             login
    api/[...path]/     repasse do navegador para a API
  components/
    ui/                primitivos do design system (botão, campo, selo, ícones)
    shell/             barra lateral, barra superior, lista de conversas
    conversa/          pergunta, resposta, tabela, painel de fontes, composer
    login/
  lib/
    api/               cliente HTTP, tipos do contrato, hooks de dados
    hooks/
  server/proxy-api.ts  regras do repasse para a API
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
- **Cache:** toda resposta do repasse sai com `Cache-Control`. Vale o da API; se ela não mandar, o
  repasse responde `no-store`.
- **IP do cliente:** a API limita tentativas de login por IP, então o repasse precisa dizer o IP certo.
  Ele manda um `X-Forwarded-For` de um valor só: o que o proxy confiável acrescentou, contando da
  direita (`TRUSTED_PROXY_HOPS`). O que o cliente escrever no header é descartado.
  **No primeiro deploy de cada ambiente, confira**, logo depois de subir e antes de liberar o acesso:
  faça uma requisição comum a `/api/v1/sessao` (sem mandar esse header) e olhe o log do web. Sem
  aviso, o padrão está certo. Se aparecer `X-Forwarded-For chegou com N valores e TRUSTED_PROXY_HOPS
é 1`, ajuste a variável para N. O aviso sai uma vez por tamanho de cadeia, por processo, e mais
  tarde pode vir de um cliente atrás de proxy próprio: por isso a conferência é logo no início.
  Valor menor que o real faz todos os usuários parecerem um IP só (um erro de senha bloqueia todos);
  valor maior que o real aceita IP escrito pelo cliente.
- **Tipos:** `src/lib/api/tipos.ts` segue o contrato combinado nas issues #59 e #60. Quando o OpenAPI das
  rotas de conversa for publicado, o arquivo passa a ser gerado com `openapi-typescript`.

## Mocks

Os mesmos handlers MSW (`mocks/handlers.ts`) servem aos testes do Vitest e à API de mock. A API de mock
fica atrás do repasse do Next, então o desenvolvimento e o e2e exercitam o mesmo caminho de produção:
navegador, `/api`, API.

Os dados de `mocks/dados.ts` são sintéticos. Nunca coloque dado real de cliente em mock, teste ou
captura.

## Segurança

- Nenhum segredo no frontend. Não existe variável `NEXT_PUBLIC_*` neste projeto.
- Texto que vem da API é renderizado como texto, nunca como HTML.
- Formulário com dado sensível declara `method="post"` e só libera o botão depois da hidratação
  (`useHidratado`): antes disso o navegador enviaria por GET, com os campos na URL.
- Sair só é dado como concluído quando a API confirma. Se a chamada falha, a tela avisa que a sessão
  pode continuar ativa.
- Nada de dado pessoal em log, URL ou analytics.
- A página pública de compartilhamento não mostra metadado interno (custo, Cypher).
