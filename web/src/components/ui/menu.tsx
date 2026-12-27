"use client";

import { DropdownMenu } from "radix-ui";
import { useRef, type KeyboardEvent, type ReactElement, type ReactNode } from "react";
import { cx } from "@/lib/cx";
import { guardarOLugar } from "@/lib/toque-duplo";

export interface AcaoDoMenu {
  rotulo: string;
  icone: ReactNode;
  /** A ação tira algo da pessoa. O nome dela já diz isso; a cor só reforça. */
  perigo?: boolean;
  /** Começa com o menu já fora da tela, e é ela que decide para onde vai o foco. */
  aoEscolher: (escolha: { peloTeclado: boolean }) => void;
}

/** O item a que cada tecla leva. Se ele não existe, o foco fica onde está. `aqui` é -1 no menu que o ponteiro abriu. */
const DESTINO: Record<string, (aqui: number, ultimo: number) => number> = {
  ArrowDown: (aqui) => aqui + 1,
  ArrowUp: (aqui, ultimo) => (aqui < 0 ? ultimo : aqui - 1),
  Home: () => 0,
  PageUp: () => 0,
  End: (_, ultimo) => ultimo,
  PageDown: (_, ultimo) => ultimo,
};

/** Passado este tempo sem outra letra, a próxima começa uma busca nova. */
const BUSCA_MS = 1_000;
/** As letras digitadas em cada menu aberto. O que reabre é outro elemento, e começa sem nenhuma. */
const buscas = new WeakMap<HTMLElement, { letras: string; ate: number }>();

/** O próximo item que começa assim, dando a volta. A mesma letra repetida passa de um para o outro. */
function procurar(itens: HTMLElement[], aqui: number, letras: string): HTMLElement | undefined {
  const comeco = new Set(letras).size === 1 ? letras[0]! : letras;
  // Com mais de uma letra, o item em que a pessoa já está ainda pode ser o que ela procura.
  const de = comeco.length > 1 ? Math.max(aqui, 0) : aqui + 1;
  return [...itens.slice(de), ...itens.slice(0, de)].find((item) =>
    item.textContent.toLowerCase().startsWith(comeco),
  );
}

/**
 * As teclas que movem o foco, como no Radix, mas na hora. Ele só o moveria em um `setTimeout`: a tecla que
 * chegasse antes valeria para o item errado, e a letra atrasada desfaria a seta que veio depois dela.
 */
function moverOFoco(evento: KeyboardEvent<HTMLElement>) {
  const { key, timeStamp, currentTarget: menu } = evento;
  const destino = DESTINO[key];
  if (evento.ctrlKey || evento.altKey || evento.metaKey || (destino && evento.shiftKey)) {
    // Assim a tecla não é do menu. Naquele que o mouse abriu, o Radix a usaria mesmo assim.
    if (destino) evento.stopPropagation();
    return;
  }
  const busca = buscas.get(menu);
  const antes = busca && timeStamp < busca.ate ? busca.letras : "";
  const itens = [...menu.querySelectorAll<HTMLElement>('[role="menuitem"]')];
  const aqui = itens.indexOf(document.activeElement as HTMLElement);
  if (destino) {
    buscas.delete(menu);
    itens[destino(aqui, itens.length - 1)]?.focus();
  } else if (key.length === 1 && (key !== " " || antes)) {
    // O espaço, no meio da busca, é uma letra. Sem busca, ele escolhe o item.
    const letras = antes + key.toLowerCase();
    buscas.set(menu, { letras, ate: timeStamp + BUSCA_MS });
    procurar(itens, aqui, letras)?.focus();
  } else return;
  evento.preventDefault();
}

/** Menu de ações. Fechado com Esc, o foco volta ao botão que o abriu. */
export function Menu({ gatilho, acoes }: { gatilho: ReactElement; acoes: readonly AcaoDoMenu[] }) {
  const escolhida = useRef<{ acao: AcaoDoMenu; peloTeclado: boolean } | null>(null);
  /** O ponteiro acabou de soltar em um item: o clique que vem é dele, e não do teclado. */
  const comPonteiro = useRef(false);
  return (
    // Sem modal: ele esconderia do leitor de tela a página inteira, com o que nela recebe foco.
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger asChild>{gatilho}</DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          sideOffset={4}
          collisionPadding={8}
          onKeyDownCapture={moverOFoco}
          onCloseAutoFocus={(evento) => {
            const escolha = escolhida.current;
            escolhida.current = null;
            if (escolha === null) return;
            evento.preventDefault();
            escolha.acao.aoEscolher({ peloTeclado: escolha.peloTeclado });
          }}
          className="z-50 min-w-40 animate-pop-in rounded-md bg-overlay p-1 shadow-overlay outline-none"
        >
          {acoes.map((acao) => (
            <DropdownMenu.Item
              key={acao.rotulo}
              // Quem arrasta desde o botão e solta no item também escolhe, e esse clique é igual ao do teclado.
              onPointerUp={({ button }) => {
                comPonteiro.current = button === 0;
              }}
              onClick={({ currentTarget, timeStamp }) => {
                if (comPonteiro.current) guardarOLugar(currentTarget, timeStamp);
                escolhida.current = { acao, peloTeclado: !comPonteiro.current };
                comPonteiro.current = false;
              }}
              className={cx(
                "flex h-8 items-center gap-2 rounded-sm px-2 text-sm outline-none select-none data-highlighted:bg-active pointer-coarse:h-10",
                acao.perigo ? "text-danger" : "text-fg",
              )}
            >
              <span className={acao.perigo ? undefined : "text-fg-subtle"}>{acao.icone}</span>
              {acao.rotulo}
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
