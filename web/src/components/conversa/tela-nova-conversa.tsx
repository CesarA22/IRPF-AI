"use client";

import { useState } from "react";
import { BarraSuperior } from "@/components/shell/barra-superior";
import { IconeUsar } from "@/components/ui/icones";
import { Composer } from "./composer";

/** Perguntas que o agente já responde com ferramenta determinística (ADR 0002, seção 5). */
const EXEMPLOS = [
  "Quais tipos de ativo existem e quais contribuintes os usam?",
  "Quais são os cinco dossiês mais complexos?",
  "Que documentos são exigidos para um imóvel?",
  "Quais itens do dossiê CT-001 estão sem documento?",
];

/** Estado vazio: começa uma conversa. */
export function TelaNovaConversa() {
  const [rascunho, setRascunho] = useState("");

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <BarraSuperior />
      <main className="relative flex min-h-0 flex-1 flex-col overflow-y-auto px-4 md:px-6">
        <div className="mx-auto my-auto w-full max-w-reading py-10">
          <h1 className="text-2xl font-semibold tracking-tight text-fg-strong">O que você quer verificar?</h1>
          <p className="mt-2 text-md text-fg-muted">
            Pergunte sobre a documentação, a ontologia e as pendências dos contribuintes.
          </p>

          <div className="mt-6">
            {/* O envio da pergunta (streaming do /v1/chat) entra na issue #62. */}
            <Composer valor={rascunho} aoMudar={setRascunho} aoEnviar={() => undefined} focarAoAbrir />
          </div>

          <section aria-labelledby="exemplos" className="mt-10">
            <h2 id="exemplos" className="text-xs font-medium text-fg-subtle">
              Exemplos de pergunta
            </h2>
            <ul className="mt-2 divide-y divide-line-subtle border-y border-line-subtle">
              {EXEMPLOS.map((exemplo) => (
                <li key={exemplo}>
                  <button
                    type="button"
                    onClick={() => setRascunho(exemplo)}
                    className="group flex min-h-10 w-full items-center justify-between gap-4 py-2 text-left text-base text-fg-muted -outline-offset-2 transition-colors hover:text-fg"
                  >
                    {exemplo}
                    <IconeUsar className="shrink-0 text-fg-disabled transition-colors group-hover:text-accent" />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </main>
    </div>
  );
}
