"use client";

import { useRouter } from "next/navigation";
import { Dialog } from "radix-ui";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { cx } from "@/lib/cx";
import { focarNoDialogo } from "@/lib/foco";
import { useAtalho } from "@/lib/hooks/use-atalho";
import { useMedia } from "@/lib/hooks/use-media";
import { useChegada } from "@/lib/chat/provedor";
import { BarraLateral } from "./barra-lateral";
import { ContextoDoShell } from "./contexto";

const CHAVE = "irpf:lateral";
const EVENTO = "irpf:lateral";
/** A partir daqui (breakpoint `lg`) a barra lateral é fixa; abaixo, é a gaveta. */
const TELA_LARGA = "(min-width: 64rem)";

function assinarPreferencia(avisar: () => void) {
  window.addEventListener(EVENTO, avisar);
  window.addEventListener("storage", avisar);
  return () => {
    window.removeEventListener(EVENTO, avisar);
    window.removeEventListener("storage", avisar);
  };
}

function lerPreferencia(): boolean {
  try {
    return window.localStorage.getItem(CHAVE) !== "recolhida";
  } catch {
    return true; // storage bloqueado: a barra fica aberta e a preferência não é guardada
  }
}

/** Estrutura do app: barra lateral recolhível (gaveta no celular) e a área de conteúdo. */
export function Shell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const { escolher } = useChegada();
  const lateralAberta = useSyncExternalStore(assinarPreferencia, lerPreferencia, () => true);
  const [menuAberto, setMenuAberto] = useState(false);
  const [buscaAberta, setBuscaAberta] = useState(false);
  const gaveta = useRef<HTMLDivElement>(null);
  /** O que acontece com o foco quando a gaveta sai da tela. */
  const aoSair = useRef<(() => void) | null>(null);
  const telaLarga = useMedia(TELA_LARGA, true);
  const gavetaAberta = menuAberto && !telaLarga;

  // A gaveta não existe na tela larga. Se a janela alarga com ela aberta, fecha de vez: um diálogo
  // aberto e escondido por CSS deixaria a página inteira bloqueada, sem nada visível para fechar.
  useEffect(() => {
    const larga = window.matchMedia(TELA_LARGA);
    const aoMudar = () => {
      if (larga.matches) setMenuAberto(false);
    };
    larga.addEventListener("change", aoMudar);
    return () => larga.removeEventListener("change", aoMudar);
  }, []);

  const alternarLateral = useCallback(() => {
    try {
      window.localStorage.setItem(CHAVE, lerPreferencia() ? "recolhida" : "aberta");
    } catch {
      return;
    }
    window.dispatchEvent(new Event(EVENTO));
  }, []);

  const abrirMenu = useCallback(() => {
    // Com a gaveta já na tela, o foco está nela (Ctrl+K de novo): quem a abriu foi outro.
    if (gaveta.current === null) {
      const quemAbriu = document.activeElement;
      aoSair.current = () => quemAbriu instanceof HTMLElement && quemAbriu.focus();
    }
    setMenuAberto(true);
  }, []);
  const fecharMenu = useCallback(() => setMenuAberto(false), []);
  const depoisDoMenu = useCallback((acao: () => void) => {
    if (gaveta.current) aoSair.current = acao;
    else acao();
  }, []);
  /** A pessoa escolheu um destino: a gaveta fecha, e a tela inicial fica sabendo. */
  const aoNavegar = useCallback(
    (caminho: string) => {
      setMenuAberto(false);
      escolher(caminho);
    },
    [escolher],
  );

  useAtalho({ tecla: "o", ctrl: true, shift: true }, () => {
    aoNavegar("/");
    router.push("/");
  });
  useAtalho({ tecla: "k", ctrl: true }, () => {
    // A busca mora na barra lateral: abre a barra (ou a gaveta) antes de focar o campo.
    if (window.matchMedia(TELA_LARGA).matches) {
      if (!lerPreferencia()) alternarLateral();
    } else {
      abrirMenu();
    }
    setBuscaAberta(true);
  });

  const controles = useMemo(
    () => ({ lateralAberta, alternarLateral, abrirMenu, depoisDoMenu }),
    [lateralAberta, alternarLateral, abrirMenu, depoisDoMenu],
  );
  const busca = { aberta: buscaAberta, aoMudar: setBuscaAberta };

  return (
    <ContextoDoShell value={controles}>
      <div className="relative flex h-dvh overflow-hidden">
        <a
          href="#conteudo"
          className="sr-only z-50 rounded-sm bg-overlay px-3 py-2 text-sm text-fg focus-visible:not-sr-only focus-visible:absolute focus-visible:top-2 focus-visible:left-2"
        >
          Pular para o conteúdo
        </a>

        <aside
          aria-label="Barra lateral"
          inert={!telaLarga || !lateralAberta}
          className={cx(
            // O miolo fica preso à direita: ao recolher, a barra desliza para fora com a borda.
            "relative hidden shrink-0 justify-end overflow-hidden bg-sunken transition-[width,visibility] duration-250 lg:flex",
            lateralAberta ? "w-70" : "invisible w-0",
          )}
        >
          <div className="h-full w-70 shrink-0 border-r border-line-subtle">
            <BarraLateral recolhivel busca={busca} aoNavegar={aoNavegar} />
          </div>
        </aside>

        <Dialog.Root open={gavetaAberta} onOpenChange={setMenuAberto}>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-40 bg-scrim data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in lg:hidden" />
            <Dialog.Content
              ref={gaveta}
              aria-describedby={undefined}
              tabIndex={-1}
              onOpenAutoFocus={focarNoDialogo}
              onCloseAutoFocus={() => aoSair.current?.()}
              // No campo de renomear, o Esc desiste do nome, e a gaveta fica.
              onEscapeKeyDown={(evento) => {
                if (evento.target instanceof Element && evento.target.closest("form"))
                  evento.preventDefault();
              }}
              className="fixed inset-y-0 left-0 z-50 w-[min(20rem,86vw)] border-r border-line-subtle bg-sunken shadow-overlay outline-none data-[state=closed]:animate-drawer-out data-[state=open]:animate-drawer-in lg:hidden"
            >
              <Dialog.Title className="sr-only">Menu</Dialog.Title>
              <BarraLateral
                saindo={!gavetaAberta}
                busca={busca}
                aoNavegar={aoNavegar}
                aoFechar={fecharMenu}
              />
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>

        <div id="conteudo" className="flex min-w-0 flex-1 flex-col">
          {children}
        </div>
      </div>
    </ContextoDoShell>
  );
}
