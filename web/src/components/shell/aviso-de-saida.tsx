"use client";

import { AnimatePresence, useIsPresent } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState } from "react";
import { Botao } from "@/components/ui/botao";
import { tituloLegivel } from "@/lib/chat/cpf";
import type { AvisoDeSaida as DaSaida } from "@/lib/chat/saidas";
import { useAvisosDeSaida, useNomeDe, useOcupada, useSaidas } from "@/lib/chat/provedor";
import { transicao } from "@/lib/motion";
import { dePonteiro } from "@/lib/ponteiro";
import { guardarOLugar, TOQUE_DUPLO_MS } from "@/lib/toque-duplo";
import { useAnunciar } from "./anuncios";
import { focarNaLista } from "./linhas";
import { useMira } from "./mira";
import { comNome, DESFEITA, textoDaSaida, useArquivar } from "./saida-da-lista";

/** Quanto o aviso fica na tela sem ninguém nele. */
const NA_TELA_MS = 5_000;

const ACAO: Record<DaSaida["fase"], string> = {
  naoSaiu: "Tentar de novo",
  feita: "Desfazer",
  desfazendo: "Desfazendo…",
  naoVoltou: "Tentar de novo",
  tarde: "Fechar",
};
const FORA = { opacity: 0, transition: transicao.saida };

/** Um lugar da pilha. O `vazio` ainda ocupa o espaço do aviso que saiu dele. */
interface Lugar {
  readonly aviso: DaSaida;
  readonly vazio: boolean;
}

/**
 * Onde fica cada aviso, de cima para baixo. Nenhum muda de lugar enquanto está na tela: o clique de quem ia
 * desfazer uma conversa cairia em outra. Quem entra ocupa o vazio mais baixo. Sem vazio, ou com a pessoa na
 * pilha, vai para cima. Os vazios acabam juntos, quando não há mais aviso nem a pessoa ali.
 */
function lugaresDe(
  avisos: readonly DaSaida[],
  antes: readonly Lugar[],
  comPessoa: boolean,
): readonly Lugar[] {
  if (avisos.length === 0 && !comPessoa) return [];
  const novos = new Map(avisos.map((aviso) => [aviso.conversaId, aviso]));
  const lugares = antes.map((lugar) => {
    const aviso = lugar.vazio ? undefined : novos.get(lugar.aviso.conversaId);
    if (!aviso) return { ...lugar, vazio: true };
    novos.delete(aviso.conversaId);
    return { ...lugar, aviso };
  });
  for (const aviso of [...novos.values()].reverse()) {
    const vazio = comPessoa ? -1 : lugares.findLastIndex((lugar) => lugar.vazio);
    if (vazio === -1) lugares.unshift({ aviso, vazio: false });
    else lugares[vazio] = { aviso, vazio: false };
  }
  return lugares;
}

/** Rola o mínimo para um destes avisos aparecer inteiro: o mais perto. */
function mostrarUm(pilha: HTMLElement, avisos: Iterable<HTMLElement>): void {
  const distancias = Array.from(avisos, (aviso) => {
    const { offsetTop, offsetHeight } = aviso.parentElement!;
    const acima = offsetTop - pilha.scrollTop;
    return acima < 0 ? acima : Math.max(acima + offsetHeight - pilha.clientHeight, 0);
  });
  pilha.scrollTop += distancias.sort((a, b) => Math.abs(a) - Math.abs(b))[0] ?? 0;
}

/**
 * As conversas que acabaram de sair, no pé da lista, cada uma com o desfazer dela. Somem sozinhas, a não ser
 * com a pessoa em alguma. Ocupam no máximo metade do espaço que dividem com a lista, e daí em diante rolam.
 */
export function AvisosDeSaida() {
  const avisos = useAvisosDeSaida();
  const [comPonteiro, setComPonteiro] = useState(false);
  const [comFoco, setComFoco] = useState(false);
  const comPessoa = comPonteiro || comFoco;
  const [pilha, setPilha] = useState(() => ({ avisos, comPessoa, lugares: lugaresDe(avisos, [], false) }));
  if (pilha.avisos !== avisos || pilha.comPessoa !== comPessoa)
    setPilha({ avisos, comPessoa, lugares: lugaresDe(avisos, pilha.lugares, comPessoa) });

  const elemento = useRef<HTMLDivElement>(null);
  const foraDaMira = useMira(elemento);

  const quantos = pilha.lugares.length;
  const antes = useRef(quantos);
  // Com a pessoa na pilha, os que entram, em cima, não tiram os outros do lugar: ela rola quanto eles escondem,
  // por mais que entrem juntos.
  useLayoutEffect(() => {
    const no = elemento.current!;
    const novos = [...no.children].slice(0, Math.max(quantos - antes.current, 0));
    antes.current = quantos;
    if (!comPessoa) return;
    const altura = novos.reduce((soma, lugar) => soma + (lugar as HTMLElement).offsetHeight, 0);
    const escondido = (total: number) => Math.max(total - no.clientHeight, 0);
    no.scrollTop += escondido(no.scrollHeight) - escondido(no.scrollHeight - altura);
  }, [comPessoa, quantos]);

  // Pode ter sobrado à vista só o lugar de quem saiu. A pausa é para o segundo toque nele não cair em outro.
  useEffect(() => {
    if (pilha.comPessoa) return;
    const mostrar = () => mostrarUm(elemento.current!, elemento.current!.querySelectorAll("[data-aviso]"));
    const espera = setTimeout(mostrar, TOQUE_DUPLO_MS);
    window.addEventListener("resize", mostrar);
    return () => {
      clearTimeout(espera);
      window.removeEventListener("resize", mostrar);
    };
  }, [pilha]);

  // A barra pode sair da tela com quem está em um aviso: a janela mudou de largura.
  const aoDesmontar = useEffectEvent(() => {
    if (comFoco) focarNaLista(null);
  });
  useEffect(() => () => aoDesmontar(), []);

  return (
    <div
      ref={elemento}
      // Quem acompanha os que entram são os efeitos daqui, e não o navegador.
      className="relative max-h-[max(50%,--spacing(20))] shrink-0 [scrollbar-width:thin] overflow-x-hidden overflow-y-auto [overflow-anchor:none]"
      onClickCapture={(evento) => {
        if (foraDaMira(evento)) evento.stopPropagation();
      }}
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
        {pilha.lugares.map(({ aviso, vazio }, n, { length }) => (
          // Contado de baixo: quem entra em cima não muda o lugar dos outros. A largura é a da barra lateral:
          // a de rolagem ocupa a margem, e nenhum botão anda para o lado quando ela aparece.
          <div key={length - n} className="w-[100cqw] px-2.5 pt-px pb-1.75">
            <Aviso
              key={aviso.conversaId}
              aviso={aviso}
              vazio={vazio}
              parado={comPessoa}
              maisNovo={aviso === avisos[0]}
            />
          </div>
        ))}
      </AnimatePresence>
    </div>
  );
}

interface PropsDoAviso {
  aviso: DaSaida;
  /** Ele já saiu, e só guarda o lugar. */
  vazio: boolean;
  /** Não some sozinho. */
  parado: boolean;
  maisNovo: boolean;
}

function Aviso({ aviso, vazio, parado, maisNovo }: PropsDoAviso) {
  const { conversaId, titulo, saida, ate, fase } = aviso;
  const saidas = useSaidas();
  const ocupada = useOcupada(conversaId);
  const nome = useNomeDe({ id: conversaId, titulo });
  const arquivar = useArquivar();
  const anunciar = useAnunciar();
  const idDoTexto = useId();
  const idDoNome = useId();
  const elemento = useRef<HTMLDivElement>(null);
  const naTela = useIsPresent() && !vazio;
  const dizer = (texto: string) => anunciar(comNome(texto, saidas.nomeDe({ id: conversaId, titulo })));

  useEffect(() => {
    // Com um pedido no ar, ele espera a resposta.
    if (parado || ocupada || !naTela) return;
    // A que ficou para trás com a gaveta fechada não oferece o que a API já não faz.
    const resta = fase === "tarde" ? NA_TELA_MS : Math.min(NA_TELA_MS, ate - Date.now());
    const espera = setTimeout(() => saidas.fechar(conversaId), resta);
    return () => clearTimeout(espera);
  }, [ate, conversaId, fase, naTela, ocupada, parado, saidas]);

  // A pilha que já rola vai até o que acabou de entrar, se a pessoa não está nela.
  const aoEntrar = useEffectEvent(() => {
    const aqui = elemento.current!;
    if (naTela && maisNovo && !parado) mostrarUm(aqui.parentElement!.parentElement!, [aqui]);
  });
  useLayoutEffect(() => aoEntrar(), [naTela]);

  const acao = ocupada && fase === "naoSaiu" ? "Tentando…" : ACAO[fase];
  /** O que o botão dizia quando a pessoa o apertou. */
  const apertada = useRef(acao);

  /**
   * Na dúvida sobre a excluída, a API pode responder sem a pessoa tentar de novo. A resposta a um pedido é de
   * quem o fez.
   */
  const emDuvida = useRef(false);
  const aoMudar = useEffectEvent(() => {
    if (emDuvida.current && !saidas.excluidas().has(conversaId)) dizer(DESFEITA.excluir);
    if (emDuvida.current && fase === "tarde") dizer(textoDaSaida(saida, fase));
    emDuvida.current = saida === "excluir" && fase === "naoVoltou";
    // Quem está nele quando ele sai vai para a conversa, se ela está na lista à vista, ou para a lista.
    if (!naTela && elemento.current?.contains(document.activeElement)) focarNaLista(conversaId);
  });
  // Antes de o navegador tirar o foco de quem ficou inerte.
  useLayoutEffect(() => aoMudar(), [fase, naTela]);

  async function agir(peloTeclado: boolean) {
    if (fase === "tarde") return saidas.fechar(conversaId);
    if (fase === "naoSaiu" && saida !== "excluir")
      return arquivar({ id: conversaId, titulo }, saida, peloTeclado);
    const desfecho = await saidas.desfazer(conversaId);
    if (desfecho !== "nada") dizer(desfecho === "voltou" ? DESFEITA[saida] : textoDaSaida(saida, desfecho));
  }

  return (
    <m.div
      ref={elemento}
      data-aviso={naTela ? conversaId : undefined}
      role="group"
      aria-labelledby={`${idDoTexto} ${idDoNome}`}
      // O lugar vazio não tem ação nem foco, e o leitor de tela não o vê.
      inert={!naTela}
      aria-hidden={!naTela}
      tabIndex={-1}
      // Menos que a folga embaixo dele: com mais, a pilha rolaria durante a entrada.
      initial={{ opacity: 0, y: 6 }}
      animate={vazio ? FORA : { opacity: 1, y: 0 }}
      exit={FORA}
      transition={transicao.base}
      onKeyDown={(evento) => {
        if (evento.key !== "Escape") return;
        saidas.fechar(conversaId);
        // Com um pedido no ar ele não fecha, e a pessoa sai dele.
        if (ocupada) focarNaLista(null);
      }}
      className="rounded-md bg-overlay py-1.5 pr-1.5 pl-3 shadow-overlay -outline-offset-2"
    >
      <p id={idDoTexto} className="text-sm text-fg">
        {textoDaSaida(saida, fase)}
      </p>
      {/* Sempre com a altura de duas linhas: o nome quebra em outro ponto quando o botão muda. */}
      <div className="flex min-h-8 items-center justify-between gap-2">
        <p id={idDoNome} className="line-clamp-2 min-w-0 text-xs wrap-anywhere text-fg-muted">
          {tituloLegivel(nome)}
        </p>
        <Botao
          tamanho="sm"
          className="pointer-coarse:h-10"
          aria-busy={ocupada}
          onPointerDown={() => {
            apertada.current = acao;
          }}
          onClick={({ currentTarget, detail, nativeEvent, timeStamp }) => {
            if (dePonteiro(nativeEvent)) {
              // A resposta muda o que o botão faz, ou o tira daqui: não é com o segundo clique de um duplo, nem
              // com quem apertou antes de ele mudar.
              guardarOLugar(currentTarget, timeStamp);
              if (apertada.current !== acao) return;
            }
            void agir(detail === 0);
          }}
        >
          {acao}
        </Botao>
      </div>
    </m.div>
  );
}
