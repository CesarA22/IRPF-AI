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
/** Com o aviso de outra exclusão na tela, o que se diz da anterior não pode parecer dela. */
const DA_ANTERIOR = {
  voltou: "A conversa excluída antes foi restaurada.",
  naoVoltou: "Não foi possível confirmar que a conversa excluída antes voltou.",
  tarde: "A conversa excluída antes não volta mais.",
};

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
  const parado = comPonteiro || comFoco;

  useEffect(() => {
    if (aviso === null || parado) return;
    // A que ficou para trás com a gaveta fechada não oferece o que a API já não faz.
    const resta = aviso.fase === "tarde" ? NA_TELA_MS : Math.min(NA_TELA_MS, aviso.ate - Date.now());
    const espera = setTimeout(() => saidas.fechar(), resta);
    return () => clearTimeout(espera);
  }, [aviso, parado, saidas]);

  /**
   * O aviso saiu da tela, talvez com a pessoa nele: o navegador não diz que ele saiu de baixo do ponteiro.
   * `conversaId`: a conversa que voltou à lista, se voltou.
   */
  function sair(conversaId: string | null) {
    setComPonteiro(false);
    if (comFoco) focarNaLista(conversaId);
  }

  // O foco segue a saída do aviso, e não o fim do pedido: até lá, outra exclusão pode ter tomado o lugar dele,
  // ou a janela pode ter mudado de largura, e a pessoa está no aviso que ficou.
  const aoMudar = useEffectEvent((deAntes: Aviso | null) => {
    if (deAntes === null) return;
    const voltou = !saidas.excluidas().has(deAntes.conversaId);
    // Na dúvida, a API pode responder sem a pessoa tentar de novo. A resposta a um pedido é dita por quem o fez.
    if (deAntes.fase === "naoVoltou") {
      if (voltou) anunciar(RESTAURADA);
      else if (aviso?.fase === "tarde") anunciar(TEXTO.tarde);
    }
    if (aviso === null) sair(voltou ? deAntes.conversaId : null);
  });
  const deAntes = useRef(aviso);
  useEffect(() => {
    aoMudar(deAntes.current);
    deAntes.current = aviso;
  }, [aviso]);

  // A barra pode sair da tela com o aviso e com quem está nele: a janela mudou de largura.
  const aoDesmontar = useEffectEvent(() => sair(null));
  useEffect(() => () => aoDesmontar(), []);

  async function agir({ conversaId, fase }: Aviso) {
    if (fase === "tarde") return saidas.fechar();
    const desfecho = await saidas.desfazer();
    if (desfecho === "nada") return;
    const naTela = saidas.aviso();
    if (naTela !== null && naTela.conversaId !== conversaId) return anunciar(DA_ANTERIOR[desfecho]);
    anunciar(desfecho === "voltou" ? RESTAURADA : TEXTO[desfecho]);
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
          onFocus={() => setComFoco(true)}
          onBlur={({ currentTarget, relatedTarget }) =>
            setComFoco(
              currentTarget.contains(relatedTarget) ||
                currentTarget.contains(document.activeElement) ||
                // Quando a barra some, o navegador tira o foco antes de o aviso sair da página.
                currentTarget.checkVisibility?.() === false,
            )
          }
          onKeyDown={(evento) => {
            if (evento.key !== "Escape") return;
            saidas.fechar();
            // Com o desfazer no ar ele não fecha, e a pessoa sai dele.
            if (saidas.aviso() !== null) focarNaLista(null);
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
