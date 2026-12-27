import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ID_ABSTENCAO, ID_DEMO, conversaDeExemplo } from "../../../mocks/dados.ts";
import type { MensagemAssistente, MensagemUsuario } from "@/lib/api/tipos";
import { renderizar } from "@/test/render";
import { AGORA } from "@/test/servidor";
import { MensagemDoUsuario, Resposta } from "./mensagens";

function respostaDe(id: string): MensagemAssistente {
  const mensagem = conversaDeExemplo(id, AGORA)?.mensagens.find((m) => m.papel === "assistant");
  if (!mensagem || mensagem.papel !== "assistant") throw new Error("fixture sem resposta");
  return mensagem;
}

const pergunta = (extras: Partial<MensagemUsuario> = {}): MensagemUsuario => ({
  id: 1,
  turno_id: "0123456789abcdef0123456789abcdef",
  papel: "user",
  conteudo: "Quais pendências tem o dossiê CT-001?",
  criada_em: AGORA.toISOString(),
  request_id: "req-1",
  estado: "respondida",
  erro_codigo: null,
  ...extras,
});

/** O que a API guarda no lugar de um CPF, e que não é para a pessoa ler. */
const TOKEN = `<cpf:${"ab12".repeat(16)}>`;

describe("Resposta", () => {
  it("mostra [CPF] no lugar do pseudônimo, na afirmação, na tabela e na abstenção", () => {
    const mensagem = respostaDe(ID_DEMO);
    const [afirmacao] = mensagem.afirmacoes;
    const [tabela] = mensagem.tabelas;
    const colunas = [tabela!.colunas[0]!, `Itens de ${TOKEN}`, ...tabela!.colunas.slice(2)];
    const linha = [`Titular ${TOKEN}`, ...tabela!.linhas[0]!.slice(1)];
    const [citacao, ...outras] = mensagem.citacoes;
    const { container } = renderizar(
      <>
        <Resposta
          mensagem={{
            ...mensagem,
            afirmacoes: [{ ...afirmacao!, texto: `O titular ${TOKEN} tem 2 itens.` }],
            citacoes: [{ ...citacao!, props: { ferramenta: `itens de ${TOKEN}` } }, ...outras],
            tabelas: [{ ...tabela!, titulo: `Itens de ${TOKEN}`, colunas, linhas: [linha] }],
          }}
          refEmFoco={null}
          aoAbrirFontes={vi.fn()}
        />
        <Resposta
          mensagem={{ ...respostaDe(ID_ABSTENCAO), conteudo: `Não há dados de ${TOKEN}.` }}
          refEmFoco={null}
          aoAbrirFontes={vi.fn()}
        />
      </>,
    );
    expect(screen.getByText("O titular [CPF] tem 2 itens.")).toBeInTheDocument();
    expect(screen.getAllByText("Titular [CPF]")).not.toHaveLength(0);
    expect(screen.getByRole("region", { name: "Itens de [CPF]" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Itens de [CPF]" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Fonte 1: Consulta ao grafo, itens de [CPF]" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Não há dados de [CPF].")).toBeInTheDocument();
    // Nem no texto nem em atributo (rótulo da tabela, dos marcadores e do botão das fontes da linha).
    expect(container.innerHTML).not.toMatch(/cpf:|ab12/i);
  });

  it("numera as fontes de cada afirmação e abre a fonte clicada", async () => {
    const aoAbrirFontes = vi.fn();
    renderizar(<Resposta mensagem={respostaDe(ID_DEMO)} refEmFoco={null} aoAbrirFontes={aoAbrirFontes} />);

    const imovel = screen.getByText(/“Imóvel”/).closest("li")!;
    const marcadores = within(imovel).getAllByRole("button");
    expect(marcadores.map((m) => m.textContent)).toEqual(["1", "3", "6", "+2"]);
    expect(marcadores[1]).toHaveAccessibleName("Fonte 3: Tipo de item, Imóvel");

    await userEvent.click(marcadores[1]!);
    expect(aoAbrirFontes).toHaveBeenLastCalledWith("TipoItem:TI-IMOVEL");
  });

  it("sinaliza a afirmação proposta e explica o que é proposto", () => {
    renderizar(<Resposta mensagem={respostaDe(ID_DEMO)} refEmFoco={null} aoAbrirFontes={vi.fn()} />);
    const cripto = screen.getByText(/“Criptoativo”/).closest("li")!;
    expect(within(cripto).getByText("proposto")).toBeInTheDocument();
    const imovel = screen.getByText(/“Imóvel”/).closest("li")!;
    expect(within(imovel).queryByText("proposto")).not.toBeInTheDocument();
    expect(
      screen.getByText("Itens marcados como proposto ainda não foram aprovados pelo escritório."),
    ).toBeInTheDocument();
  });

  it("mostra verificação, confiança e o total de fontes", async () => {
    const aoAbrirFontes = vi.fn();
    renderizar(<Resposta mensagem={respostaDe(ID_DEMO)} refEmFoco={null} aoAbrirFontes={aoAbrirFontes} />);
    expect(screen.getByText("Verificada")).toBeInTheDocument();
    expect(screen.getByText(/Confiança alta/)).toHaveTextContent("Confiança alta 0,90");

    await userEvent.click(screen.getByRole("button", { name: "9 fontes" }));
    expect(aoAbrirFontes).toHaveBeenLastCalledWith();
  });

  it("oferece a tabela também como lista de rótulo e valor, para coluna estreita", () => {
    renderizar(<Resposta mensagem={respostaDe(ID_DEMO)} refEmFoco={null} aoAbrirFontes={vi.fn()} />);
    const lista = screen.getByRole("list", { name: "Tipos de ativo e contribuintes que os usam" });
    const imovel = within(lista).getByText("Imóvel").closest("li")!;
    expect(
      within(imovel)
        .getAllByRole("term")
        .map((t) => t.textContent),
    ).toEqual(["Código", "Natureza", "Status", "Itens", "Dossiês", "Quais"]);
    expect(
      within(imovel)
        .getAllByRole("definition")
        .map((d) => d.textContent),
    ).toEqual(["TI-IMOVEL", "ativo", "aprovado", "7", "3", "CT-001, CT-002 e CT-004"]);
    expect(within(imovel).getByRole("button", { name: "Fontes de Imóvel (5)" })).toBeInTheDocument();
  });

  it("renderiza a tabela e abre as fontes da linha, sem a consulta na frente", async () => {
    const aoAbrirFontes = vi.fn();
    renderizar(<Resposta mensagem={respostaDe(ID_DEMO)} refEmFoco={null} aoAbrirFontes={aoAbrirFontes} />);
    const tabela = screen.getByRole("table");
    expect(
      within(tabela)
        .getAllByRole("columnheader")
        .map((c) => c.textContent),
    ).toEqual(["Tipo", "Código", "Natureza", "Status", "Itens", "Dossiês", "Quais", "Fontes"]);
    expect(within(tabela).getAllByRole("row")).toHaveLength(5);

    await userEvent.click(within(tabela).getByRole("button", { name: "Fontes de Imóvel (5)" }));
    expect(aoAbrirFontes).toHaveBeenLastCalledWith("TipoItem:TI-IMOVEL");
  });

  it("destaca o marcador da fonte em foco", () => {
    renderizar(
      <Resposta mensagem={respostaDe(ID_DEMO)} refEmFoco="TipoItem:TI-IMOVEL" aoAbrirFontes={vi.fn()} />,
    );
    const imovel = screen.getByText(/“Imóvel”/).closest("li")!;
    expect(within(imovel).getByRole("button", { name: /^Fonte 3/ })).toHaveClass("bg-accent");
    expect(within(imovel).getByRole("button", { name: /^Fonte 1/ })).not.toHaveClass("bg-accent");
  });

  it("diz quem responde, com o símbolo ao lado do nome, também quando se abstém", () => {
    for (const id of [ID_DEMO, ID_ABSTENCAO]) {
      const { unmount } = renderizar(
        <Resposta mensagem={respostaDe(id)} refEmFoco={null} aoAbrirFontes={vi.fn()} />,
      );
      const [quem] = screen.getAllByRole("heading", { level: 2 });
      expect(quem).toHaveTextContent(/^IRPF AI respondeu$/);
      expect(quem!.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
      unmount();
    }
  });

  it("apresenta a abstenção com o motivo, sem selo de verificada", () => {
    renderizar(<Resposta mensagem={respostaDe(ID_ABSTENCAO)} refEmFoco={null} aoAbrirFontes={vi.fn()} />);
    expect(screen.getByText("Não sei responder com segurança")).toBeInTheDocument();
    expect(screen.getByText(/Motivo: a pergunta está fora do que o assistente faz\./)).toBeInTheDocument();
    expect(screen.queryByText("Verificada")).not.toBeInTheDocument();
  });

  it("o texto citado de uma fonte mantém as linhas e o recuo dela, com o selo de proposto antes", () => {
    const texto =
      "Manual, “Deduções”:\n“São dedutíveis:\n- as médicas, exceto:\n  - as reembolsadas.\nA | B”";
    const mensagem = respostaDe(ID_DEMO);
    const proposta = { ...mensagem.afirmacoes[0]!, citacoes: [], sinalizacoes: ["proposto" as const] };
    const afirmacoes = [texto, "Uma linha só."].map((dela) => ({ ...proposta, texto: dela }));
    renderizar(
      <>
        <Resposta mensagem={{ ...mensagem, afirmacoes }} refEmFoco={null} aoAbrirFontes={vi.fn()} />
        <Resposta
          mensagem={{ ...respostaDe(ID_ABSTENCAO), conteudo: `Sem base aprovada.\n${texto}` }}
          refEmFoco={null}
          aoAbrirFontes={vi.fn()}
        />
      </>,
    );
    const [afirmacao, abstencao] = screen.getAllByText(/São dedutíveis/);
    expect(afirmacao!.textContent).toBe(`proposto${texto}`);
    expect(abstencao!.textContent).toBe(`Sem base aprovada.\n${texto}`);
    for (const paragrafo of [afirmacao, abstencao]) expect(paragrafo).toHaveClass("whitespace-pre-wrap");
    expect(screen.getByText("Uma linha só.").textContent).toBe("Uma linha só.proposto");
  });

  it("trata o texto da afirmação como texto, nunca como HTML", () => {
    const mensagem = respostaDe(ID_DEMO);
    const hostil = { ...mensagem.afirmacoes[0]!, texto: '<img src=x onerror="alert(1)"> <b>negrito</b>' };
    const { container } = renderizar(
      <Resposta mensagem={{ ...mensagem, afirmacoes: [hostil] }} refEmFoco={null} aoAbrirFontes={vi.fn()} />,
    );
    expect(container.querySelector("img, b")).toBeNull();
    expect(screen.getByText(/<img src=x onerror=/)).toBeInTheDocument();
  });
});

describe("MensagemDoUsuario", () => {
  it("mostra a pergunta sem aviso quando houve resposta", () => {
    renderizar(<MensagemDoUsuario mensagem={pergunta()} />);
    expect(screen.getByText("Quais pendências tem o dossiê CT-001?")).toBeInTheDocument();
    expect(screen.queryByText(/interrompida|Não foi possível|indisponível/)).not.toBeInTheDocument();
  });

  it("mostra [CPF] no lugar do pseudônimo que a API guardou", () => {
    renderizar(<MensagemDoUsuario mensagem={pergunta({ conteudo: `Pendências do CPF ${TOKEN}?` })} />);
    expect(screen.getByText("Pendências do CPF [CPF]?")).toBeInTheDocument();
  });

  it("explica o erro llm_indisponivel em linguagem clara", () => {
    renderizar(
      <MensagemDoUsuario mensagem={pergunta({ estado: "erro", erro_codigo: "llm_indisponivel" })} />,
    );
    expect(
      screen.getByText(
        "O serviço de IA está indisponível no momento. A pergunta ficou guardada: tente de novo mais tarde.",
      ),
    ).toHaveClass("text-danger");
  });

  it("usa a mensagem genérica para código desconhecido, sem mostrar o código", () => {
    renderizar(<MensagemDoUsuario mensagem={pergunta({ estado: "erro", erro_codigo: "erro_interno" })} />);
    expect(screen.getByText(/^Não foi possível responder a esta pergunta\./)).toBeInTheDocument();
    expect(screen.queryByText(/erro_interno/)).not.toBeInTheDocument();
  });

  it("avisa quando a resposta foi interrompida", () => {
    renderizar(<MensagemDoUsuario mensagem={pergunta({ estado: "interrompida" })} />);
    expect(screen.getByText("A resposta foi interrompida antes de terminar.")).toBeInTheDocument();
  });
});
