"use client";

import { useId, useState } from "react";
import { Botao, BotaoIcone } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { IconeSair } from "@/components/ui/icones";
import { useSair, useSessao } from "@/lib/api/sessao";
import { useAnunciar } from "./anuncios";

const FALHOU = "Não foi possível sair. A sessão pode continuar ativa neste navegador.";

/** Rodapé da barra lateral: quem está logado e a saída. */
export function Conta() {
  const sessao = useSessao();
  const sair = useSair();
  const anunciar = useAnunciar();
  const idDaFalha = useId();
  // Estado próprio, e não o da mutação: o aviso fica na tela (e o foco no botão) enquanto a nova
  // tentativa corre.
  const [falhou, setFalhou] = useState(false);
  const usuario = sessao.data?.usuario;

  async function tentarSair() {
    try {
      await sair.mutateAsync();
    } catch {
      setFalhou(true);
      anunciar(FALHOU);
    }
  }

  return (
    <div className="shrink-0 border-t border-line-subtle">
      {falhou ? (
        <div className="flex flex-col items-start gap-2 px-4 pt-3 pb-1">
          <p id={idDaFalha} className="text-sm text-danger">
            {FALHOU}
          </p>
          <Botao
            tamanho="sm"
            aria-describedby={idDaFalha}
            disabled={sair.isPending}
            onClick={() => void tentarSair()}
          >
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
            <BotaoIcone rotulo="Sair" disabled={sair.isPending} onClick={() => void tentarSair()}>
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
