import { createServer, type AddressInfo, type Server } from "node:net";
import { defineConfig, devices } from "@playwright/test";

/** Duas portas livres agora, escolhidas pelo sistema (as duas sondas ficam abertas juntas). */
async function portasLivres(): Promise<[number, number]> {
  const sondar = () =>
    new Promise<Server>((resolver, rejeitar) => {
      const sonda = createServer();
      sonda.once("error", rejeitar);
      sonda.listen(0, "127.0.0.1", () => resolver(sonda));
    });
  const sondas = [await sondar(), await sondar()] as const;
  const portas = sondas.map((sonda) => (sonda.address() as AddressInfo).port) as [number, number];
  await Promise.all(sondas.map((sonda) => new Promise((resolver) => sonda.close(resolver))));
  return portas;
}

/**
 * As portas do e2e são escolhidas a cada execução, entre as livres. Porta fixa não serve numa
 * máquina em que outros worktrees e outros projetos sobem serviços: a 8787, por exemplo, é comum,
 * e um e2e que a encontra ocupada ou não sobe ou, pior, testa contra o servidor de outro.
 *
 * Este arquivo é lido de novo em cada processo dos testes. As variáveis levam a eles as portas
 * que a execução escolheu, e também servem para fixá-las de fora (`E2E_PORTA_WEB`, `E2E_PORTA_MOCK`).
 */
if (!process.env.E2E_PORTA_WEB || !process.env.E2E_PORTA_MOCK) {
  const [web, mock] = await portasLivres();
  process.env.E2E_PORTA_WEB ??= String(web);
  process.env.E2E_PORTA_MOCK ??= String(mock);
}
const PORTA_WEB = Number(process.env.E2E_PORTA_WEB);
const PORTA_MOCK = Number(process.env.E2E_PORTA_MOCK);
/** Instante fixo do mock e do relógio do navegador: 22/12/2026, 14h30 em São Paulo. */
export const AGORA = "2026-12-22T17:30:00.000Z";

/**
 * O e2e roda contra o build de produção (`pnpm build` antes) com a API de mock atrás do proxy
 * do Next: o mesmo caminho de produção, navegador -> /api -> API.
 */
export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  // Folga para a primeira requisição de cada rota com o servidor recém-iniciado e vários testes em paralelo.
  expect: { timeout: 10_000 },
  // Os fluxos longos abrem várias páginas: em máquina carregada, passam dos 30 s do padrão. Um passo
  // preso continua falhando no limite dele, logo acima.
  timeout: 60_000,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://localhost:${PORTA_WEB}`,
    locale: "pt-BR",
    timezoneId: "America/Sao_Paulo",
    colorScheme: "dark",
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      testIgnore: /(capturas|development)\.spec\.ts/,
      use: { ...devices["Desktop Chrome"] },
    },
    // Capturas de aprovação visual: só a pedido, com `pnpm capturas`.
    { name: "capturas", testMatch: /capturas\.spec\.ts/, use: { ...devices["Desktop Chrome"] } },
  ],
  webServer: [
    {
      command: "node mocks/servidor.ts",
      env: { MOCK_PORT: String(PORTA_MOCK), MOCK_AGORA: AGORA },
      url: `http://127.0.0.1:${PORTA_MOCK}/v1/sessao`, // 401 sem sessão: já conta como no ar
      // O e2e só roda contra o que ele mesmo subiu: o que já está na porta pode ter outro código.
      reuseExistingServer: false,
    },
    {
      command: `pnpm exec next start -p ${PORTA_WEB}`,
      env: { API_INTERNAL_URL: `http://127.0.0.1:${PORTA_MOCK}` },
      url: `http://localhost:${PORTA_WEB}/login`,
      reuseExistingServer: false,
    },
  ],
});
