import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MarkdownPublico } from "./markdown-publico";

const RESPOSTA = [
  "- A ontologia tem 2 tipos de ativo; 2 aparecem em ao menos um dossiê.",
  "- “Imóvel” (TI-IMOVEL): 6 itens em 2 dossiês: SINT-CT-001 e SINT-CT-003.",
  "",
  "**Tipos de ativo e contribuintes que os usam**",
  "",
  "| Tipo | Código | Status | Itens | Titular |",
  "|---|---|---|---|---|",
  "| Imóvel | TI-IMOVEL | aprovado | 6 | [nome] [nome] (sintética) |",
  "| Criptoativo | TI-CRIPTOATIVO | proposto | 1.204 | [CPF] |",
].join("\n");

describe("MarkdownPublico", () => {
  it("renderiza a lista e o negrito, com os códigos do grafo em mono", () => {
    render(<MarkdownPublico texto={RESPOSTA} />);
    const itens = screen.getAllByRole("listitem");
    expect(itens).toHaveLength(2);
    expect(itens[1]).toHaveTextContent(
      "“Imóvel” (TI-IMOVEL): 6 itens em 2 dossiês: SINT-CT-001 e SINT-CT-003.",
    );
    const codigo = within(itens[1]!).getByText("SINT-CT-001");
    expect(codigo).toHaveClass("font-mono", "whitespace-nowrap");
    expect(screen.getByText("Tipos de ativo e contribuintes que os usam").tagName).toBe("STRONG");
  });

  it("a tabela vira uma região que rola de lado, com o título dela como nome", () => {
    render(<MarkdownPublico texto={RESPOSTA} />);
    const regiao = screen.getByRole("region", { name: "Tipos de ativo e contribuintes que os usam" });
    expect(regiao).toHaveAttribute("tabindex", "0");
    expect(regiao).toHaveClass("overflow-x-auto");
    const tabela = within(regiao).getByRole("table");
    expect(
      within(tabela)
        .getAllByRole("columnheader")
        .map((th) => th.textContent),
    ).toEqual(["Tipo", "Código", "Status", "Itens", "Titular"]);
    expect(within(tabela).getAllByRole("row")).toHaveLength(3);
  });

  it("tabela sem título antes dela ainda tem nome", () => {
    render(<MarkdownPublico texto={"| A | B |\n|---|---|\n| 1 | 2 |"} />);
    expect(screen.getByRole("region", { name: "Tabela" })).toBeInTheDocument();
  });

  it("coluna de número alinha à direita em mono, e a de status vira selo", () => {
    render(<MarkdownPublico texto={RESPOSTA} />);
    expect(screen.getByRole("columnheader", { name: "Itens" })).toHaveClass("text-right");
    expect(screen.getByRole("columnheader", { name: "Tipo" })).toHaveClass("text-left");
    const numero = screen.getByRole("cell", { name: "1.204" });
    expect(numero).toHaveClass("text-right", "font-mono");
    const proposto = within(screen.getByRole("cell", { name: "proposto" })).getByText("proposto");
    expect(proposto).toHaveClass("bg-warning-bg");
  });

  it("a afirmação marcada como proposta ganha o selo, e a nota sobre proposto sai discreta", () => {
    render(
      <MarkdownPublico
        texto={[
          "- “Criptoativo” (TI-CRIPTOATIVO): nenhum dossiê usa este tipo. _(proposto)_",
          "- Um termo _em destaque_ continua em itálico.",
          "",
          "_Itens marcados como proposto ainda não foram aprovados pelo escritório._",
        ].join("\n")}
      />,
    );
    const [proposta, comum] = screen.getAllByRole("listitem");
    const selo = within(proposta!).getByText("proposto");
    expect(selo).toHaveClass("bg-warning-bg");
    expect(proposta).not.toHaveTextContent("(proposto)");
    expect(within(comum!).getByText("em destaque").tagName).toBe("EM");
    const nota = screen.getByText("Itens marcados como proposto ainda não foram aprovados pelo escritório.");
    expect(nota.closest("p")).toHaveClass("text-sm", "text-fg-subtle");
  });

  it("as máscaras da API aparecem como texto: [nome] e [CPF] não viram link nem somem", () => {
    render(<MarkdownPublico texto={RESPOSTA} />);
    expect(screen.getByRole("cell", { name: "[nome] [nome] (sintética)" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "[CPF]" })).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("HTML dentro do texto é texto: nada é injetado na página", () => {
    const { container } = render(
      <MarkdownPublico
        texto={
          'Antes <script>alert(1)</script> <img src=x onerror="alert(2)"> <b>negrito</b> <iframe src="https://exemplo.invalid"></iframe> depois'
        }
      />,
    );
    expect(container.querySelector("script, img, iframe, b")).toBeNull();
    expect(container).toHaveTextContent("Antes");
    expect(container).toHaveTextContent("depois");
    expect(container).toHaveTextContent("<script>alert(1)</script>");
    expect(container.innerHTML).not.toMatch(/<script|<img|<iframe/);
  });

  it("link externo abre em outra aba, sem passar a origem; os outros endereços viram só texto", () => {
    const { container } = render(
      <MarkdownPublico
        texto={[
          "[Receita](https://www.gov.br/receitafederal)",
          "[script](javascript:alert(1))",
          "[dados](data:text/html,<b>x</b>)",
          "[interno](/conversas/abc)",
          "[correio](mailto:alguem@exemplo.invalid)",
        ].join(" · ")}
      />,
    );
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "https://www.gov.br/receitafederal");
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer");
    expect(links[0]).toHaveAttribute("target", "_blank");
    expect(container).toHaveTextContent("script · dados · interno · correio");
    expect(container.innerHTML).not.toMatch(/javascript:|data:text|mailto:/);
  });

  it("imagem não é carregada: fica só o texto alternativo", () => {
    const { container } = render(
      <MarkdownPublico texto="![Gráfico de ativos](https://exemplo.invalid/a.png)" />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container).toHaveTextContent("Gráfico de ativos");
    expect(container.innerHTML).not.toContain("exemplo.invalid");
  });

  it("nenhum estilo em linha, que a política de conteúdo bloquearia: o alinhamento do markdown vira classe", () => {
    const { container } = render(
      <MarkdownPublico texto={"| Nome | Valor | Meio |\n|:---|---:|:---:|\n| a | b | c |"} />,
    );
    expect(container.querySelector("[style]")).toBeNull();
    expect(screen.getByRole("columnheader", { name: "Valor" })).toHaveClass("text-right");
    expect(screen.getByRole("cell", { name: "b" })).toHaveClass("text-right");
    expect(screen.getByRole("cell", { name: "c" })).toHaveClass("text-center");
    expect(screen.getByRole("cell", { name: "a" })).toHaveClass("text-left");
  });

  it("lista de tarefas: o estado vai escrito, e a página continua sem campo nenhum", () => {
    const { container } = render(
      <MarkdownPublico texto={"- [x] conferir o informe\n- [ ] juntar o recibo"} />,
    );
    expect(container.querySelector("input")).toBeNull();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "feito conferir o informe",
      "a fazer juntar o recibo",
    ]);
  });

  it("título dentro da resposta desce de nível: a página já tem o h1 e o h2", () => {
    render(<MarkdownPublico texto={"# Um\n\n## Dois\n\n#### Quatro"} />);
    expect(screen.getAllByRole("heading").map((h) => h.tagName)).toEqual(["H3", "H3", "H4"]);
  });

  it("bloco de código rola de lado e alcança o teclado", () => {
    const { container } = render(<MarkdownPublico texto={"```\nMATCH (n) RETURN n\n```"} />);
    const bloco = container.querySelector("pre");
    expect(bloco).toHaveAttribute("tabindex", "0");
    expect(bloco).toHaveClass("overflow-x-auto");
  });
});
