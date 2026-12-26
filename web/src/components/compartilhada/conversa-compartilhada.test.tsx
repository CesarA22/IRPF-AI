import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Compartilhado } from "@/lib/api/tipos";
import { ConversaCompartilhada, PERGUNTA_OMITIDA } from "./conversa-compartilhada";
import { LinkIndisponivel, LinkNaoEncontrado } from "./moldura";

const CONVERSA: Compartilhado = {
  titulo: "Ranking de complexidade dos dossiês",
  compartilhado_em: "2026-12-23T02:30:00Z",
  mensagens: [
    {
      papel: "user",
      conteudo: "Pergunta sobre dossiês, mais, complexos",
      resumida: true,
      criada_em: "2026-12-22T13:05:00Z",
      citacoes: [],
    },
    {
      papel: "assistant",
      conteudo: "- 1o: SINT-CT-006 ([nome] [nome] (sintética)), titular de CPF [CPF].",
      resumida: false,
      criada_em: "2026-12-22T13:05:03Z",
      citacoes: [
        { ref: "Consulta:1", label: "Consulta", texto: null, status: null },
        { ref: "Dossie:SINT-CT-006", label: "Dossie", texto: null, status: null },
      ],
    },
    {
      papel: "user",
      conteudo: PERGUNTA_OMITIDA,
      resumida: true,
      criada_em: "2026-12-22T13:06:00Z",
      citacoes: [],
    },
    {
      papel: "assistant",
      conteudo: "Não sei responder com segurança.",
      resumida: false,
      criada_em: "2026-12-22T13:06:02Z",
      citacoes: [],
    },
  ],
};

describe("ConversaCompartilhada", () => {
  it("mostra o título, a data em que foi compartilhada (horário de Brasília) e o aviso de cópia", () => {
    render(<ConversaCompartilhada conversa={CONVERSA} />);
    expect(
      screen.getByRole("heading", { level: 1, name: "Ranking de complexidade dos dossiês" }),
    ).toBeVisible();
    // 02:30 UTC do dia 23 ainda é dia 22 em Brasília.
    const data = screen.getByText("22 de dezembro de 2026");
    expect(data.tagName).toBe("TIME");
    expect(data).toHaveAttribute("datetime", "2026-12-23T02:30:00Z");
    expect(screen.getByText(/As perguntas aparecem resumidas/)).toBeVisible();
    expect(screen.getByText("Somente leitura")).toBeVisible();
  });

  it("mostra perguntas e respostas na ordem, com as máscaras da API como vieram", () => {
    render(<ConversaCompartilhada conversa={CONVERSA} />);
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Pergunta (resumida)",
      "IRPF AI respondeu",
      "Pergunta (resumida)",
      "IRPF AI respondeu",
    ]);
    expect(screen.getByText("Pergunta sobre dossiês, mais, complexos")).toBeVisible();
    const respostas = screen.getAllByRole("article", { name: "Resposta do assistente" });
    expect(respostas).toHaveLength(2);
    expect(respostas[0]).toHaveTextContent(
      "1o: SINT-CT-006 ([nome] [nome] (sintética)), titular de CPF [CPF].",
    );
    expect(within(respostas[0]!).getByText("2 fontes")).toBeInTheDocument();
    // Sem citação, sem bloco de fontes.
    expect(respostas[1]?.querySelector("details")).toBeNull();
  });

  it("a pergunta omitida aparece apagada: é um aviso, não o que a pessoa escreveu", () => {
    render(<ConversaCompartilhada conversa={CONVERSA} />);
    expect(screen.getByText(PERGUNTA_OMITIDA)).toHaveClass("text-fg-subtle");
    expect(screen.getByText("Pergunta sobre dossiês, mais, complexos")).toHaveClass("text-fg");
  });

  it("é só leitura: sem campo de texto, sem botão, sem formulário e sem link para dentro do app", () => {
    const { container } = render(<ConversaCompartilhada conversa={CONVERSA} />);
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
    expect(container.querySelector("form, input, textarea")).toBeNull();
  });

  it("conversa sem mensagens diz isso, em vez de ficar em branco", () => {
    render(<ConversaCompartilhada conversa={{ ...CONVERSA, mensagens: [] }} />);
    expect(screen.getByText("Esta conversa não tem mensagens.")).toBeVisible();
  });
});

describe("os estados do link", () => {
  it("não encontrado: uma página neutra, sem dizer por quê e sem saída para dentro do app", () => {
    const { container } = render(<LinkNaoEncontrado />);
    expect(screen.getByRole("heading", { level: 1, name: "Link não encontrado" })).toBeVisible();
    expect(screen.getByText("Este link não existe ou não está mais disponível.")).toBeVisible();
    expect(container).not.toHaveTextContent(/revogad|exclu[ií]d|expir|inválid/i);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("indisponível: diz que é passageiro e oferece tentar de novo, na mesma página", () => {
    render(<LinkIndisponivel token="link_publico_de_exemplo_somente_leitura_001" />);
    expect(
      screen.getByRole("heading", { level: 1, name: "Não foi possível abrir a conversa" }),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Tentar de novo" })).toHaveAttribute(
      "href",
      "/c/link_publico_de_exemplo_somente_leitura_001",
    );
  });
});
