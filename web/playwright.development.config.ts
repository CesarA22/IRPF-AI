import { defineConfig, devices } from "@playwright/test";

/**
 * O fluxo da pergunta contra o ambiente de development. Só a pedido, fora do CI:
 *
 *   railway run -e development -s api -- pnpm e2e:development
 *
 * O endereço e as credenciais vêm das variáveis da `api` e não ficam gravados: sem trace, captura nem
 * vídeo. A conversa que o teste cria é apagada no fim.
 */
if (process.env.RAILWAY_ENVIRONMENT_NAME !== "development") {
  throw new Error("Rode com as variáveis de development: veja o topo de playwright.development.config.ts.");
}

export default defineConfig({
  testDir: "./e2e",
  testMatch: /development\.spec\.ts/,
  outputDir: "./test-results",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    baseURL: `https://${process.env.RAILWAY_SERVICE_WEB_URL}`,
    locale: "pt-BR",
    timezoneId: "America/Sao_Paulo",
    colorScheme: "dark",
    trace: "off",
    screenshot: "off",
    video: "off",
  },
});
