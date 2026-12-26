import { fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useMira } from "./mira";

/** Três avisos de 60 px a partir de y = 500, com 10 px entre eles, em uma pilha que vai de 490 a 600. */
const AVISOS = ["A", "B", "C"];
let rolagem = 0;

function Pilha({ aoEscolher }: { aoEscolher: (aviso: string) => void }) {
  const pilha = useRef<HTMLDivElement>(null);
  const foraDaMira = useMira(pilha);
  return (
    <div
      ref={pilha}
      onClickCapture={(evento) => {
        if (foraDaMira(evento)) evento.stopPropagation();
      }}
    >
      {AVISOS.map((aviso) => (
        <div key={aviso} data-aviso={aviso}>
          <button onClick={() => aoEscolher(aviso)}>{aviso}</button>
        </div>
      ))}
    </div>
  );
}

beforeEach(() => {
  rolagem = 0;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const n = AVISOS.indexOf(this.dataset.aviso ?? "");
    return n < 0 ? new DOMRect(10, 490, 200, 110) : new DOMRect(20, 500 + n * 70 - rolagem, 180, 60);
  });
});

/** Monta a pilha. O alvo do mouse é a página: há um diálogo por cima, ou não há nada. */
function montar() {
  const escolhidos: string[] = [];
  render(<Pilha aoEscolher={(aviso) => escolhidos.push(aviso)} />);
  const botao = (aviso: string) => screen.getByRole("button", { name: aviso });
  let mouse = { clientX: 0, clientY: 0 };
  return {
    escolhidos,
    botao,
    mover(clientX: number, clientY: number) {
      mouse = { clientX, clientY };
      fireEvent.pointerMove(document.body, { ...mouse, pointerType: "mouse" });
    },
    /** O que o navegador conta do mouse parado, quando algo aparece debaixo dele. */
    aparecer(clientX: number, clientY: number) {
      mouse = { clientX, clientY };
      fireEvent.pointerOver(document.body, { ...mouse, pointerType: "mouse" });
    },
    clicar(aviso: string, ponto = mouse) {
      fireEvent.pointerDown(botao(aviso), { ...ponto, pointerType: "mouse" });
      fireEvent.click(botao(aviso), { detail: 1 });
    },
    tocar(aviso: string, pointerType: string) {
      const ponto = { clientX: 100, clientY: 510, pointerType };
      fireEvent.pointerOver(botao(aviso), ponto);
      fireEvent.pointerDown(botao(aviso), ponto);
      fireEvent.pointerMove(botao(aviso), ponto);
      fireEvent.click(botao(aviso), { detail: 1 });
    },
    teclar: () => fireEvent.keyDown(document.body, { key: "Tab" }),
    girar: (onde: Element) => fireEvent.wheel(onde),
    ativarPeloTeclado: (aviso: string) => fireEvent.click(botao(aviso), { detail: 0 }),
  };
}

describe("useMira", () => {
  it("com o mouse parado, só vale o clique no aviso em que ele parou", () => {
    const { escolhidos, mover, clicar } = montar();
    mover(100, 530);
    clicar("A");
    rolagem = 70;
    clicar("B");
    expect(escolhidos).toEqual(["A"]);
    mover(101, 530);
    clicar("B");
    expect(escolhidos).toEqual(["A", "B"]);
  });

  it("o evento de movimento no mesmo ponto não é a pessoa movendo o mouse", () => {
    const { escolhidos, mover, clicar } = montar();
    mover(100, 530);
    rolagem = 70;
    mover(100, 530);
    clicar("B");
    expect(escolhidos).toEqual([]);
    mover(100, 531);
    clicar("B");
    expect(escolhidos).toEqual(["B"]);
  });

  it("o teclado e o toque escolhem o que quiserem, e o mouse continua onde estava", () => {
    const { escolhidos, mover, clicar, tocar, ativarPeloTeclado } = montar();
    mover(100, 530);
    rolagem = 70;
    tocar("B", "touch");
    tocar("C", "pen");
    expect(escolhidos).toEqual(["B", "C"]);
    clicar("B");
    expect(escolhidos).toEqual(["B", "C"]);
    ativarPeloTeclado("B");
    expect(escolhidos).toEqual(["B", "C", "B"]);
  });

  it("vale o clique em outro ponto, ainda que o navegador não tenha contado o movimento", () => {
    const { escolhidos, mover, clicar } = montar();
    mover(100, 530);
    rolagem = 70;
    clicar("B", { clientX: 100, clientY: 540 });
    expect(escolhidos).toEqual(["B"]);
    rolagem = 140;
    clicar("C", { clientX: 100, clientY: 540 });
    expect(escolhidos).toEqual(["B"]);
  });

  it("vale o que a roda trouxe, e o que estava ali quando o teclado foi usado depois dela", () => {
    const { escolhidos, mover, clicar, girar, teclar, botao } = montar();
    mover(100, 530);
    girar(botao("A"));
    rolagem = 70;
    clicar("B");
    expect(escolhidos).toEqual(["B"]);
    teclar();
    rolagem = 140;
    teclar();
    clicar("C");
    expect(escolhidos).toEqual(["B"]);
    rolagem = 70;
    clicar("B");
    expect(escolhidos).toEqual(["B", "B"]);
  });

  it("a roda fora da pilha, como sobre um diálogo, não traz nada para debaixo do mouse", () => {
    const { escolhidos, mover, clicar, girar } = montar();
    mover(100, 530);
    girar(document.body);
    rolagem = 70;
    clicar("B");
    expect(escolhidos).toEqual([]);
  });

  it("o mouse já estava parado ali quando a pilha apareceu: a mira é o que ela pôs debaixo dele", () => {
    const { escolhidos, aparecer, clicar } = montar();
    aparecer(100, 530);
    rolagem = 70;
    aparecer(100, 530);
    clicar("B");
    expect(escolhidos).toEqual([]);
    rolagem = 0;
    clicar("A");
    expect(escolhidos).toEqual(["A"]);
  });

  it.each([
    ["entre dois avisos", 100, 565, []],
    ["acima do primeiro", 100, 499, []],
    ["na margem da esquerda", 15, 530, []],
    ["na margem da direita", 205, 530, []],
    ["na primeira linha do aviso", 20, 500, ["A"]],
    ["na última linha do aviso", 199, 559, ["A"]],
    ["logo abaixo dele", 199, 560, []],
    ["logo depois dele", 200, 559, []],
  ])("o mouse parou %s", (_, x, y, esperados) => {
    const { escolhidos, mover, clicar } = montar();
    mover(x, y);
    clicar("A");
    expect(escolhidos).toEqual(esperados);
  });

  it.each([
    ["à esquerda", 9, 530],
    ["à direita", 210, 530],
    ["acima", 100, 489],
    ["abaixo", 100, 600],
  ])("o mouse parou fora da pilha, %s: vale o que aparecer debaixo dele", (_, x, y) => {
    const { escolhidos, mover, clicar, teclar } = montar();
    mover(x, y);
    teclar();
    clicar("A");
    clicar("B");
    expect(escolhidos).toEqual(["A", "B"]);
  });

  it("sem o mouse ter se movido, vale o clique", () => {
    const { escolhidos, clicar, teclar } = montar();
    teclar();
    clicar("C");
    expect(escolhidos).toEqual(["C"]);
  });

  it("deixa passar o clique que não é em um aviso", () => {
    const { mover } = montar();
    const cliques = vi.fn();
    window.addEventListener("click", cliques);
    mover(100, 530);
    const pilha = screen.getByRole("button", { name: "A" }).closest("[data-aviso]")!.parentElement!;
    fireEvent.pointerDown(pilha, { clientX: 100, clientY: 530, pointerType: "mouse" });
    fireEvent.click(pilha, { detail: 1 });
    window.removeEventListener("click", cliques);
    expect(cliques).toHaveBeenCalledOnce();
  });
});
