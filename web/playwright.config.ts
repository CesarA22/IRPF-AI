import { defineConfig, devices } from "@playwright/test";

const PORTA_WEB = 3100;
const PORTA_MOCK = 8787;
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
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://localhost:${PORTA_WEB}`,
    locale: "pt-BR",
    timezoneId: "America/Sao_Paulo",
    colorScheme: "dark",
    trace: "retain-on-failure",
  },
  projects: [
    { name: "chromium", testIgnore: /capturas\.spec\.ts/, use: { ...devices["Desktop Chrome"] } },
    // Capturas de aprovação visual: só a pedido, com `pnpm capturas`.
    { name: "capturas", testMatch: /capturas\.spec\.ts/, use: { ...devices["Desktop Chrome"] } },
  ],
  webServer: [
    {
      command: "node mocks/servidor.ts",
      env: { MOCK_PORT: String(PORTA_MOCK), MOCK_AGORA: AGORA },
      url: `http://127.0.0.1:${PORTA_MOCK}/v1/sessao`, // 401 sem sessão: já conta como no ar
      reuseExistingServer: !process.env.CI,
    },
    {
      command: `pnpm exec next start -p ${PORTA_WEB}`,
      env: { API_INTERNAL_URL: `http://127.0.0.1:${PORTA_MOCK}` },
      url: `http://localhost:${PORTA_WEB}/login`,
      reuseExistingServer: !process.env.CI,
    },
  ],
});
