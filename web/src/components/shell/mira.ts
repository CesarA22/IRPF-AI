import { useCallback, useEffect, useRef, type MouseEvent, type RefObject } from "react";

/** O aviso neste ponto da janela, mesmo com um diálogo por cima. `null`: na pilha, mas em nenhum aviso. */
function avisoEm(pilha: HTMLElement, x: number, y: number): string | null | undefined {
  const contem = (elemento: Element) => {
    const { left, right, top, bottom } = elemento.getBoundingClientRect();
    return x >= left && x < right && y >= top && y < bottom;
  };
  if (!contem(pilha)) return undefined;
  return [...pilha.querySelectorAll<HTMLElement>("[data-aviso]")].find(contem)?.dataset.aviso ?? null;
}

/**
 * Diz se um clique na pilha é em um aviso que não estava na mira: a pilha rolou para mostrar quem recebeu o
 * foco, e outro aviso ficou debaixo do mouse parado. A mira é onde a pessoa deixou o mouse, e só ela a muda.
 *
 * O teclado e o toque não têm mira: o que eles escolhem vale sempre.
 */
export function useMira(pilha: RefObject<HTMLElement | null>): (clique: MouseEvent) => boolean {
  /** `undefined`: vale o que estiver debaixo do mouse. */
  const mira = useRef<string | null | undefined>(undefined);
  const doMouse = useRef(false);
  useEffect(() => {
    const elemento = pilha.current!;
    let [x, y] = [NaN, NaN];
    const ver = ({ type, pointerType, clientX, clientY }: PointerEvent) => {
      if (type === "pointerdown") doMouse.current = pointerType === "mouse";
      // No mesmo ponto, quem se moveu foi a página: o navegador conta o que ela pôs debaixo do mouse.
      if (pointerType !== "mouse" || (clientX === x && clientY === y)) return;
      [x, y] = [clientX, clientY];
      mira.current = avisoEm(elemento, x, y);
    };
    // Quem gira a roda vê o que ela traz para debaixo do mouse. Dali em diante, a mira é essa.
    const girar = () => {
      mira.current = undefined;
    };
    const teclar = () => {
      if (mira.current === undefined) mira.current = avisoEm(elemento, x, y);
    };
    const fim = new AbortController();
    const ouvir = { capture: true, passive: true, signal: fim.signal };
    for (const tipo of ["pointerover", "pointermove", "pointerdown"] as const)
      window.addEventListener(tipo, ver, ouvir);
    window.addEventListener("keydown", teclar, ouvir);
    elemento.addEventListener("wheel", girar, ouvir);
    return () => fim.abort();
  }, [pilha]);
  return useCallback(({ detail, target }) => {
    if (detail === 0 || !doMouse.current || mira.current === undefined) return false;
    const aviso = (target as Element).closest<HTMLElement>("[data-aviso]")?.dataset.aviso;
    return aviso !== undefined && aviso !== mira.current;
  }, []);
}
