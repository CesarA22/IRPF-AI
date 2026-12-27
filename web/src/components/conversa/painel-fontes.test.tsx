import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { respostaDaBaseLegal } from "../../../mocks/dados.ts";
import type { Citacao } from "@/lib/api/tipos";
import { renderizar } from "@/test/render";
import { PainelFontes } from "./painel-fontes";

/** No formato que a API de development devolve: descrição e cálculo vêm nas propriedades. */
const CITACOES: Citacao[] = [
  {
    ref: "Consulta:1",
    label: "Consulta",
    status: null,
    origem: null,
    texto: null,
    props: {
      ferramenta: "tipos_de_ativo_e_contribuintes",
      linhas: 7,
      derivacao: "itens e dossiês distintos contados em código",
    },
  },
  {
    ref: "TipoItem:TI-IMOVEL",
    label: "TipoItem",
    status: "aprovado",
    origem: "manual",
    texto: null,
    props: {
      codigo: "TI-IMOVEL",
      nome: "Imóvel",
      natureza: "ativo",
      descricao: "Imóvel residencial, comercial, terreno ou imóvel em construção.",
    },
  },
];

const fontes = () =>
  within(screen.getByRole("complementary", { name: "Fontes da resposta" })).getAllByRole("listitem");

describe("PainelFontes", () => {
  it("a fonte tem o nome como título e a chave embaixo, em mono", () => {
    renderizar(<PainelFontes aberto citacoes={CITACOES} refEmFoco={null} aoFechar={vi.fn()} />);
    const [consulta, tipo] = fontes().map((item) => within(item));
    expect(consulta!.getByRole("heading")).toHaveTextContent(/^Tipos de ativo e contribuintes$/);
    expect(consulta!.getByText("tipos_de_ativo_e_contribuintes")).toHaveClass("font-mono");
    expect(tipo!.getByRole("heading")).toHaveTextContent(/^Imóvel$/);
    expect(tipo!.getByText("TI-IMOVEL")).toHaveClass("font-mono");
  });

  it("o código no meio do nome ou do texto vai em mono, sem quebrar", () => {
    const documento: Citacao = {
      ref: `Documento:${"9f".repeat(32)}`,
      label: "Documento",
      status: null,
      origem: null,
      texto: null,
      props: { tipo_codigo: "TD-ESCRITURA", regra: "A V03 não confere o modelo TV55." },
    };
    renderizar(<PainelFontes aberto citacoes={[documento]} refEmFoco={null} aoFechar={vi.fn()} />);
    for (const codigo of ["TD-ESCRITURA", "V03"]) {
      expect(screen.getByText(codigo)).toHaveClass("font-mono", "whitespace-nowrap");
    }
    expect(screen.queryByText("V55")).not.toBeInTheDocument();
  });

  it("texto longo abre recortado, com um botão para ver inteiro; o curto aparece todo, sem botão", async () => {
    const { citacoes } = respostaDaBaseLegal();
    renderizar(<PainelFontes aberto citacoes={citacoes} refEmFoco={null} aoFechar={vi.fn()} />);
    const [, , curto, , longo] = fontes().map((item) => within(item));
    const texto = (rotulo: RegExp, onde: typeof longo) => onde!.getByText(rotulo);
    expect(texto(/^Apresenta o somatório/, curto)).not.toHaveClass("line-clamp-6");
    expect(curto!.queryByRole("button")).not.toBeInTheDocument();

    // O recorte é só visual: o texto todo está na página desde o começo.
    const legal = texto(/^Imposto pago no Carnê-Leão/, longo);
    expect(legal).toHaveTextContent("multa de ofício de 50% do imposto devido.");
    expect(legal).toHaveClass("line-clamp-6", "whitespace-pre-wrap");
    await userEvent.click(longo!.getByRole("button", { name: "Ver o texto inteiro", expanded: false }));
    expect(legal).not.toHaveClass("line-clamp-6");
    await userEvent.click(longo!.getByRole("button", { name: "Recolher o texto", expanded: true }));
    expect(legal).toHaveClass("line-clamp-6");
  });

  it("mostra a descrição do nó como texto corrido, sem rótulo cru da propriedade", () => {
    renderizar(<PainelFontes aberto citacoes={CITACOES} refEmFoco={null} aoFechar={vi.fn()} />);
    const tipo = within(fontes()[1]!);
    expect(tipo.getByText("Imóvel residencial, comercial, terreno ou imóvel em construção.")).toBeVisible();
    expect(tipo.queryByText("descricao")).not.toBeInTheDocument();
    expect(tipo.getByText("aprovado")).toBeVisible();
  });

  it("prosa não vai em mono, que quebraria as palavras no meio; código e número vão", () => {
    renderizar(<PainelFontes aberto citacoes={CITACOES} refEmFoco={null} aoFechar={vi.fn()} />);
    const consulta = within(fontes()[0]!);
    expect(consulta.getByText("cálculo")).toBeVisible();
    expect(consulta.getByText("itens e dossiês distintos contados em código")).not.toHaveClass("font-mono");
    expect(consulta.getByText("7")).toHaveClass("font-mono");
    // Nenhum valor quebra em qualquer letra: quebra entre palavras e, se não couber, onde der.
    // O nome da classe é montado aqui para o Tailwind não a gerar a partir deste arquivo.
    const quebraEmQualquerLetra = ["break", "all"].join("-");
    for (const valor of screen
      .getByRole("complementary", { name: "Fontes da resposta" })
      .querySelectorAll("dd")) {
      expect(valor).not.toHaveClass(quebraEmQualquerLetra);
    }
  });
});
