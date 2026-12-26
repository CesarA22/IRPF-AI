import type { Metadata, Viewport } from "next";
import { IBM_Plex_Mono, IBM_Plex_Sans } from "next/font/google";
import { headers } from "next/headers";
import { Provedores } from "./provedores";
import "./globals.css";

const plexSans = IBM_Plex_Sans({
  variable: "--font-plex-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  display: "swap",
});

const plexMono = IBM_Plex_Mono({
  variable: "--font-plex-mono",
  subsets: ["latin"],
  weight: ["400", "500"],
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: "IRPF AI", template: "%s · IRPF AI" },
  description: "Assistente de verificação da documentação do IRPF.",
  // Ferramenta interna: nada aqui deve ser indexado.
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#0f1319",
  colorScheme: "dark",
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // O nonce desta requisição, gerado no `proxy.ts`. O Next já o põe nos próprios scripts; aqui ele
  // segue para as bibliotecas que criam folha de estilo no navegador.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <html lang="pt-BR" className={`${plexSans.variable} ${plexMono.variable} h-full`}>
      <body className="h-full">
        <Provedores nonce={nonce}>{children}</Provedores>
      </body>
    </html>
  );
}
