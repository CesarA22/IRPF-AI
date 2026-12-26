import { useRef, type MouseEvent, type PointerEvent } from "react";

const botaoDe = (alvo: EventTarget) => (alvo instanceof Element ? alvo.closest("button") : null);

/**
 * Para o diálogo que abre em cima de onde a pessoa está mexendo: nele, só vale o gesto de ponteiro que começa e
 * termina no mesmo botão. O dedo que já estava na tela quando ele abriu sai de cima de um botão que não apertou,
 * e o navegador entrega o clique a esse botão. O teclado e a tecnologia assistiva não têm gesto, e valem sempre.
 */
export function useSoGestoInteiro() {
  /** Onde começou o gesto em curso. Nulo, se ele é de antes do diálogo ou se já deu o clique. */
  const inicio = useRef<EventTarget | null>(null);

  const conferir = (evento: MouseEvent) => {
    const { detail, nativeEvent, target } = evento;
    const dePonteiro = detail > 0 && (nativeEvent as globalThis.PointerEvent).pointerType !== "";
    if (!dePonteiro || (inicio.current && botaoDe(inicio.current) === botaoDe(target))) return;
    evento.preventDefault();
    evento.stopPropagation();
  };

  return {
    onPointerDownCapture: ({ target }: PointerEvent) => {
      inicio.current = target;
    },
    onPointerCancelCapture: () => {
      inicio.current = null;
    },
    // É ele que muda o foco, e no toque só vem depois de o dedo sair.
    onMouseDownCapture: conferir,
    onClickCapture: (evento: MouseEvent) => {
      conferir(evento);
      inicio.current = null;
    },
  };
}
