"use client";

import { useId, useRef, type ReactNode } from "react";
import { Botao, BotaoIcone } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { IconeSair, IconeSenha, IconeUsuarios } from "@/components/ui/icones";
import { Menu, type AcaoDoMenu } from "@/components/ui/menu";
import { useSair, useSessao } from "@/lib/api/sessao";
import { inicialDe } from "@/lib/saudacao";
import { useAnunciar } from "./anuncios";

const FALHOU = "Não foi possível sair. A sessão pode continuar ativa neste navegador.";

interface Props {
  children?: ReactNode;
  /** Pede o diálogo da senha. `aoSair`: devolve o foco ao menu da conta. */
  aoTrocarSenha?: (aoSair: () => void) => void;
  aoAbrirUsuarios?: () => void;
}

/**
 * Rodapé da barra lateral: quem está logado, com o menu da conta, e a saída, depois do que vier em `children`. A falha ao sair entra
 * em cima, e nenhum botão do rodapé sai do lugar. Em janela baixa, os dois dividem uma linha.
 */
export function Conta({ children, aoTrocarSenha, aoAbrirUsuarios }: Props) {
  const botao = useRef<HTMLButtonElement>(null);
  const sessao = useSessao();
  const anunciar = useAnunciar();
  const sair = useSair(() => anunciar(FALHOU));
  const idDaFalha = useId();
  const nome = sessao.data?.nome;
  const usuarios: AcaoDoMenu = {
    rotulo: "Usuários",
    icone: <IconeUsuarios />,
    aoEscolher: () => {
      botao.current?.focus();
      aoAbrirUsuarios?.();
    },
  };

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
              <Menu
                gatilho={
                  <button
                    ref={botao}
                    type="button"
                    aria-label={nome ? `Conta de ${nome}` : "Sua conta"}
                    className="-ml-2 flex h-8 min-w-0 flex-1 items-center gap-2 rounded-sm px-2 text-left text-sm text-fg-muted transition-colors hover:bg-hover hover:text-fg data-[state=open]:bg-active data-[state=open]:text-fg-strong pointer-coarse:h-10"
                  >
                    {nome ? (
                      <span
                        aria-hidden
                        className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-bg text-xs font-medium text-accent-strong uppercase"
                      >
                        {inicialDe(nome)}
                      </span>
                    ) : null}
                    <span className="truncate">{nome ?? "Sua conta"}</span>
                  </button>
                }
                acoes={[
                  // Quem não administra as contas nem sabe que a página existe.
                  ...(sessao.data?.papel === "admin" ? [usuarios] : []),
                  {
                    rotulo: "Trocar senha",
                    icone: <IconeSenha />,
                    aoEscolher: () => aoTrocarSenha?.(() => botao.current?.focus()),
                  },
                ]}
              />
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
