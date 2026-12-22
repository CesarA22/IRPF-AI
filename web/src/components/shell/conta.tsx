"use client";

import { useState } from "react";
import { Botao, BotaoIcone } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { IconeSair } from "@/components/ui/icones";
import { useSair, useSessao } from "@/lib/api/sessao";

/** Rodapé da barra lateral: quem está logado e a saída. */
export function Conta() {
  const sessao = useSessao();
  const sair = useSair();
  // Estado próprio, e não o da mutação: o aviso fica na tela (e o foco no botão) enquanto a nova
  // tentativa corre.
  const [falhou, setFalhou] = useState(false);
  const usuario = sessao.data?.usuario;

  function tentarSair() {
    sair.mutate(undefined, { onError: () => setFalhou(true) });
  }

  return (
    <div className="shrink-0 border-t border-line-subtle">
      {falhou ? (
        <div className="flex flex-col items-start gap-2 px-4 pt-3 pb-1">
          <p role="alert" className="text-sm text-danger">
            Não foi possível sair. A sessão pode continuar ativa neste navegador.
          </p>
          <Botao tamanho="sm" disabled={sair.isPending} onClick={tentarSair}>
            Tentar de novo
          </Botao>
        </div>
      ) : null}
      <div className="flex h-12 items-center gap-2 pr-2 pl-4">
        {usuario ? (
          <>
            <span
              aria-hidden
              className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-bg text-xs font-medium text-accent-strong uppercase"
            >
              {usuario.slice(0, 1)}
            </span>
            <span className="min-w-0 flex-1 truncate text-sm text-fg-muted">{usuario}</span>
            <BotaoIcone rotulo="Sair" disabled={sair.isPending} onClick={tentarSair}>
              <IconeSair />
            </BotaoIcone>
          </>
        ) : (
          <>
            <Esqueleto className="size-6 rounded-full" />
            <Esqueleto className="h-3 w-24" />
          </>
        )}
      </div>
    </div>
  );
}
