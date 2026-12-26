"use client";

import { AnimatePresence, useIsPresent } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useEffectEvent, useId, useRef, useState } from "react";
import { Botao } from "@/components/ui/botao";
import { textoLegivel } from "@/lib/chat/cpf";
import type { AvisoDeSaida as DaSaida } from "@/lib/chat/saidas";
import { useAvisosDeSaida, useSaidas } from "@/lib/chat/provedor";
import { transicao } from "@/lib/motion";
import { useAnunciar } from "./anuncios";
import { focarNaLista } from "./linhas";

/** Quanto o aviso fica na tela sem ninguém nele. */
const NA_TELA_MS = 5_000;

const TEXTO: Record<DaSaida["fase"], string> = {
  feita: "Conversa excluída.",
  desfazendo: "Conversa excluída.",
  naoVoltou: "Não foi possível confirmar que ela voltou.",
  tarde: "Não dá mais para desfazer.",
};
const ACAO: Record<DaSaida["fase"], string> = {
  feita: "Desfazer",
  desfazendo: "Desfazendo…",
  naoVoltou: "Tentar de novo",
  tarde: "Fechar",
};
const RESTAURADA = "Conversa restaurada.";

/** Leva o foco ao aviso, e não ao desfazer dele: um Enter a mais não desfaz. `false`: não está na tela. */
export function focarNoAviso(conversaId: string): boolean {
  const aviso = document.querySelector<HTMLElement>(`[data-aviso="${conversaId}"]`);
  aviso?.focus();
  return aviso !== null;
}

/**
 * As conversas que acabaram de sair, no pé da lista, cada uma com o desfazer dela. A mais nova entra em
 * cima, e as que já estavam não mudam de lugar. Somem sozinhas, a não ser com a pessoa em alguma.
 */
export function AvisosDeSaida() {
  const avisos = useAvisosDeSaida();
  const [comPonteiro, setComPonteiro] = useState(false);
  const [comFoco, setComFoco] = useState(false);
  // O navegador não diz que o último aviso saiu de baixo do ponteiro.
  if (comPonteiro && avisos.length === 0) setComPonteiro(false);

  // A barra pode sair da tela com quem está em um aviso: a janela mudou de largura.
  const aoDesmontar = useEffectEvent(() => {
    if (comFoco) focarNaLista(null);
  });
  useEffect(() => () => aoDesmontar(), []);

  return (
    <div
      className="shrink-0"
      // `onPointerEnter` perde a entrada quando o que cobria a pilha, como o diálogo, sai da página.
      onPointerOver={() => setComPonteiro(true)}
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
    >
      <AnimatePresence>
        {avisos.map((aviso) => (
          <Aviso key={aviso.conversaId} aviso={aviso} parado={comPonteiro || comFoco} />
        ))}
      </AnimatePresence>
    </div>
  );
}

function Aviso({ aviso, parado }: { aviso: DaSaida; parado: boolean }) {
  const { conversaId, ate, fase } = aviso;
  const saidas = useSaidas();
  const anunciar = useAnunciar();
  const idDoTexto = useId();
  const elemento = useRef<HTMLDivElement>(null);
  const naTela = useIsPresent();
  const nome = textoLegivel(aviso.titulo);
  // Com o nome: quem ouve pode já estar em outro aviso.
  const dizer = (texto: string) => anunciar(`${texto} ${nome}`);

  useEffect(() => {
    if (parado) return;
    // A que ficou para trás com a gaveta fechada não oferece o que a API já não faz.
    const resta = fase === "tarde" ? NA_TELA_MS : Math.min(NA_TELA_MS, ate - Date.now());
    const espera = setTimeout(() => saidas.fechar(conversaId), resta);
    return () => clearTimeout(espera);
  }, [ate, conversaId, fase, parado, saidas]);

  /** Na dúvida, a API pode responder sem a pessoa tentar de novo. A resposta a um pedido é de quem o fez. */
  const emDuvida = useRef(false);
  const aoMudar = useEffectEvent(() => {
    const voltou = !saidas.excluidas().has(conversaId);
    if (emDuvida.current && voltou) dizer(RESTAURADA);
    if (emDuvida.current && fase === "tarde") dizer(TEXTO.tarde);
    emDuvida.current = fase === "naoVoltou";
    // Quem está nele quando ele sai vai para a conversa que voltou ou, sem ela, para a lista.
    if (!naTela && elemento.current?.contains(document.activeElement))
      focarNaLista(voltou ? conversaId : null);
  });
  useEffect(() => aoMudar(), [fase, naTela]);

  async function agir() {
    if (fase === "tarde") return saidas.fechar(conversaId);
    const desfecho = await saidas.desfazer(conversaId);
    if (desfecho !== "nada") dizer(desfecho === "voltou" ? RESTAURADA : TEXTO[desfecho]);
  }

  return (
    <m.div
      ref={elemento}
      data-aviso={conversaId}
      role="group"
      aria-labelledby={idDoTexto}
      tabIndex={-1}
      layout="position"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, transition: transicao.saida }}
      transition={transicao.base}
      onKeyDown={(evento) => {
        if (evento.key !== "Escape") return;
        saidas.fechar(conversaId);
        // Com o desfazer no ar ele não fecha, e a pessoa sai dele.
        if (fase === "desfazendo") focarNaLista(null);
      }}
      className="mx-2 mb-2 flex items-center justify-between gap-2 rounded-md bg-overlay py-1.5 pr-1.5 pl-3 shadow-overlay -outline-offset-2"
    >
      <div id={idDoTexto} className="min-w-0">
        <p className="text-sm text-fg">{TEXTO[fase]}</p>
        <p className="line-clamp-2 text-xs wrap-anywhere text-fg-muted">{nome}</p>
      </div>
      <Botao
        tamanho="sm"
        className="pointer-coarse:h-10"
        aria-busy={fase === "desfazendo"}
        onClick={() => void agir()}
      >
        {ACAO[fase]}
      </Botao>
    </m.div>
  );
}
