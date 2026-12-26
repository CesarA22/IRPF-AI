import react from "@vitejs/plugin-react";
import path from "node:path";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: {
    tsconfigPaths: true,
    alias: { "server-only": path.resolve(import.meta.dirname, "src/test/vazio.ts") },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    // Com a máquina ocupada, um teste de teclado passa dos 5 s do padrão sem nada errado.
    testTimeout: 15_000,
    // Os grupos de data dependem do fuso: os testes rodam sempre no de São Paulo.
    env: { TZ: "America/Sao_Paulo" },
  },
});
