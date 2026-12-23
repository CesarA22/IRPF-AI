import type { NextConfig } from "next";
import { CABECALHOS_FIXOS, POLITICA_DA_API } from "./src/server/seguranca";

const nextConfig: NextConfig = {
  // Sem pré-renderização (`cacheComponents`): a política de conteúdo usa um nonce por requisição,
  // e o HTML gerado no build não teria como carregá-lo. Toda tela é renderizada na requisição.
  typedRoutes: true,
  poweredByHeader: false,
  async headers() {
    return [
      // Em toda resposta: páginas, repasse da API e arquivos. A política de conteúdo das páginas
      // tem nonce e por isso sai do `proxy.ts`.
      { source: "/:caminho*", headers: CABECALHOS_FIXOS },
      { source: "/api/:caminho*", headers: [{ key: "Content-Security-Policy", value: POLITICA_DA_API }] },
    ];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
