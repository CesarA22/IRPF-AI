import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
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
