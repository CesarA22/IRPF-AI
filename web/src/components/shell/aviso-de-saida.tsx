"use client";

import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useEffectEvent, useId, useRef, useState } from "react";
import { Botao } from "@/components/ui/botao";
import type { AvisoDeSaida as Aviso } from "@/lib/chat/saidas";
import { useAvisoDeSaida, useSaidas } from "@/lib/chat/provedor";
import { transicao } from "@/lib/motion";
import { useAnunciar } from "./anuncios";
import { focarNaLista } from "./linhas";

/** Quanto o aviso fica na tela sem ninguém nele. */
const NA_TELA_MS = 5_000;

const TEXTO: Record<Aviso["fase"], string> = {
  feita: "Conversa excluída.",
  desfazendo: "Conversa excluída.",
  naoVoltou: "Não foi possível confirmar que ela voltou.",
  tarde: "Não dá mais para desfazer.",
};
const ACAO: Record<Aviso["fase"], string> = {
  feita: "Desfazer",
  desfazendo: "Desfazendo…",
  naoVoltou: "Tentar de novo",
  tarde: "Fechar",
};

const RESTAURADA = "Conversa restaurada.";

/** Leva o foco ao aviso, e não ao desfazer dele: um Enter a mais não desfaz. `false`: não está na tela. */
export function focarNoAviso(): boolean {
  const aviso = document.querySelector<HTMLElement>("[data-aviso]");
  aviso?.focus();
  return aviso !== null;
}

/** A última exclusão, no pé da lista, com o desfazer. Some sozinha, a não ser com a pessoa nela. */
export function AvisoDeSaida() {
  const saidas = useSaidas();
  const aviso = useAvisoDeSaida();
  const anunciar = useAnunciar();
  const idDoTexto = useId();
  const [comPonteiro, setComPonteiro] = useState(false);
  const [comFoco, setComFoco] = useState(false);
  /** O mesmo que `comFoco`, para quem termina depois: o navegador não avisa quando o aviso some. */
  const foco = useRef(false);
  const parado = comPonteiro || comFoco;

  useEffect(() => {
    if (aviso === null || parado) return;
    // A que ficou para trás com a gaveta fechada não oferece o que a API já não faz.
    const resta = aviso.fase === "tarde" ? NA_TELA_MS : Math.min(NA_TELA_MS, aviso.ate - Date.now());
    const espera = setTimeout(() => saidas.fechar(), resta);
    return () => clearTimeout(espera);
  }, [aviso, parado, saidas]);

  function mudarFoco(dentro: boolean) {
    foco.current = dentro;
    setComFoco(dentro);
  }

  /** O aviso saiu com o foco nele. `conversaId`: a conversa que voltou à lista, se voltou. */
  function sair(conversaId: string | null) {
    setComPonteiro(false);
    if (!foco.current) return;
    mudarFoco(false);
    focarNaLista(conversaId);
  }

  // Na dúvida, a API pode responder sem a pessoa tentar de novo. A resposta a um pedido é de quem o fez.
  const aoSaberDaApi = useEffectEvent((conversaId: string) => {
    if (aviso?.fase === "tarde") return anunciar(TEXTO.tarde);
    if (saidas.excluidas().has(conversaId)) return;
    anunciar(RESTAURADA);
    sair(conversaId);
  });
  const emDuvida = aviso?.fase === "naoVoltou" ? aviso.conversaId : null;
  const eraDuvida = useRef(emDuvida);
  useEffect(() => {
    if (eraDuvida.current !== null && emDuvida === null) aoSaberDaApi(eraDuvida.current);
    eraDuvida.current = emDuvida;
  }, [emDuvida]);

  // A barra pode sair da tela com o aviso e com quem está nele: a janela mudou de largura.
  const aoDesmontar = useEffectEvent(() => sair(null));
  useEffect(() => () => aoDesmontar(), []);

  function fechar() {
    saidas.fechar();
    sair(null);
  }

  async function agir({ conversaId, fase }: Aviso) {
    if (fase === "tarde") return fechar();
    const desfecho = await saidas.desfazer();
    if (desfecho === "nada") return;
    if (desfecho !== "voltou") return anunciar(TEXTO[desfecho]);
    anunciar(RESTAURADA);
    sair(conversaId);
  }

  return (
    <AnimatePresence>
      {aviso === null ? null : (
        <m.div
          data-aviso
          role="group"
          aria-labelledby={idDoTexto}
          tabIndex={-1}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, transition: transicao.saida }}
          transition={transicao.base}
          onPointerEnter={() => setComPonteiro(true)}
          onPointerLeave={() => setComPonteiro(false)}
          onFocus={() => mudarFoco(true)}
          onBlur={({ currentTarget, relatedTarget }) =>
            mudarFoco(
              currentTarget.contains(relatedTarget) ||
                currentTarget.contains(document.activeElement) ||
                // Quando a barra some, o navegador tira o foco antes de o aviso sair da página.
                currentTarget.checkVisibility?.() === false,
            )
          }
          onKeyDown={(evento) => {
            if (evento.key === "Escape") fechar();
          }}
          className="mx-2 mb-2 flex shrink-0 items-center justify-between gap-2 rounded-md bg-overlay py-1.5 pr-1.5 pl-3 shadow-overlay -outline-offset-2"
        >
          <p id={idDoTexto} className="text-sm text-fg">
            {TEXTO[aviso.fase]}
          </p>
          <Botao
            tamanho="sm"
            className="pointer-coarse:h-10"
            aria-busy={aviso.fase === "desfazendo"}
            onClick={() => void agir(aviso)}
          >
            {ACAO[aviso.fase]}
          </Botao>
        </m.div>
      )}
    </AnimatePresence>
  );
}
