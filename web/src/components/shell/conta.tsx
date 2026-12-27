"use client";

import { useId, type ReactNode } from "react";
import { Botao, BotaoIcone } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { IconeSair } from "@/components/ui/icones";
import { useSair, useSessao } from "@/lib/api/sessao";
import { inicialDe } from "@/lib/saudacao";
import { useAnunciar } from "./anuncios";

const FALHOU = "Não foi possível sair. A sessão pode continuar ativa neste navegador.";

/**
 * Rodapé da barra lateral: quem está logado e a saída, depois do que vier em `children`. A falha ao sair entra
 * em cima, e nenhum botão do rodapé sai do lugar. Em janela baixa, os dois dividem uma linha.
 */
export function Conta({ children }: { children?: ReactNode }) {
  const sessao = useSessao();
  const anunciar = useAnunciar();
  const sair = useSair(() => anunciar(FALHOU));
  const idDaFalha = useId();
  const nome = sessao.data?.nome;

  return (
    <div className="shrink-0 border-t border-line-subtle">
      {sair.falhou ? (
        <div className="flex flex-col items-start gap-2 px-4 pt-3 pb-1">
          <p id={idDaFalha} className="text-sm text-danger">
            {FALHOU}
          </p>
          <Botao tamanho="sm" aria-describedby={idDaFalha} disabled={sair.pedindo} onClick={sair.pedir}>
            Tentar de novo
          </Botao>
        </div>
      ) : null}
      <div className="short:flex short:items-center">
        {children}
        <div className="flex h-12 min-w-0 items-center gap-2 pr-2 pl-4 short:flex-1">
          {sessao.isPending ? (
            <>
              <Esqueleto className="size-6 rounded-full" />
              <Esqueleto className="h-3 w-24" />
            </>
          ) : (
            <>
              {nome ? (
                <span
                  aria-hidden
                  className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-bg text-xs font-medium text-accent-strong uppercase"
                >
                  {inicialDe(nome)}
                </span>
              ) : null}
              <span className="min-w-0 flex-1 truncate text-sm text-fg-muted">{nome ?? "Sua conta"}</span>
              <BotaoIcone rotulo="Sair" disabled={sair.pedindo} onClick={sair.pedir}>
                <IconeSair />
              </BotaoIcone>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
