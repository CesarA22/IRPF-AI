import { useState, type MouseEvent, type PointerEvent } from "react";
import { dePonteiro, Solturas } from "./ponteiro";

interface Gesto {
  /** O botão em que começou. Nulo, se foi fora de um ou com outro botão do mouse. Se foi antes do diálogo, não se sabe. */
  botao?: Element | null;
}

const botaoDe = (alvo: EventTarget) => (alvo instanceof Element ? alvo.closest("button") : null);

/** Recusa o evento do ponteiro que não começou no botão em que ele cai. */
function conferir(evento: MouseEvent, gesto: Gesto | undefined): void {
  const { nativeEvent, target } = evento;
  // Sem gesto nenhum aqui, o evento que não diz o tipo também é da tecnologia assistiva.
  const semGesto = !gesto && (nativeEvent as Partial<globalThis.PointerEvent>).pointerType === undefined;
  if (semGesto || gesto?.botao === botaoDe(target)) return;
  evento.preventDefault();
  evento.stopPropagation();
}

function vigiar() {
  /** O gesto de cada ponteiro que apertou aqui e ainda não soltou: o começo de um não vale para outro. */
  const emCurso = new Map<number, Gesto>();
  const soltos = new Solturas<Gesto>();
  /** O do último a apertar ou soltar. */
  let ultimo: Gesto | undefined;

  return {
    onPointerDownCapture: ({ pointerId, button, target }: PointerEvent) => {
      ultimo = { botao: button === 0 ? botaoDe(target) : null };
      emCurso.set(pointerId, ultimo);
    },
    onPointerUpCapture: ({ pointerId }: PointerEvent) => {
      ultimo = emCurso.get(pointerId) ?? {};
      emCurso.delete(pointerId);
      soltos.guardar(pointerId, ultimo);
    },
    onPointerCancelCapture: ({ pointerId }: PointerEvent) => {
      emCurso.delete(pointerId);
    },
    // É ele que muda o foco. O do mouse vem quando ele aperta, e o do toque, depois de o dedo sair.
    onMouseDownCapture: (evento: MouseEvent) => {
      conferir(evento, ultimo);
    },
    onClickCapture: (evento: MouseEvent) => {
      if (dePonteiro(evento.nativeEvent)) conferir(evento, soltos.tirar(evento.nativeEvent));
    },
  };
}

/**
 * Para o diálogo que abre em cima de onde a pessoa está mexendo: nele, só vale o gesto de ponteiro que começa e
 * termina no mesmo botão. O dedo que já estava na tela quando ele abriu sai de cima de um botão que não apertou,
 * e o navegador entrega o clique a esse botão. O teclado e a tecnologia assistiva não têm gesto, e valem sempre.
 */
export const useSoGestoInteiro = () => useState(vigiar)[0];
