import { render, screen } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { compartilhadoDe } from "@/server/compartilhado";
import { CASOS, junto, lidoComNumeros, ROTULOS, type Caso } from "@/test/retrato-publico";
import { ConversaCompartilhada } from "./conversa-compartilhada";
import { MarkdownPublico } from "./markdown-publico";
import { rehypeSemNumero } from "./sem-numero";
import type { No } from "./tabelas";

/** O que a pessoa lê, com os números de lista, e o HTML inteiro (com os atributos). */
interface Visto {
  texto: string;
  lido: string;
  html: string;
}

/** Só a renderização: o markdown chega como veio, sem a conferência do servidor. */
function renderizado(markdown: string): Visto {
  const { container } = render(<MarkdownPublico texto={markdown} />);
  return { texto: container.textContent ?? "", lido: lidoComNumeros(container), html: container.innerHTML };
}

/** O caminho inteiro: da resposta da API ao HTML que o servidor manda. */
function daApi(markdown: string): Visto {
  const conversa = compartilhadoDe({
    titulo: "Titulares do dossiê",
    compartilhado_em: "2026-12-22T13:12:00Z",
    mensagens: [
      {
        papel: "assistant",
        conteudo: markdown,
        resumida: false,
        criada_em: "2026-12-22T13:05:03Z",
        citacoes: [],
      },
    ],
  });
  if (conversa === null) throw new Error("retrato fora do contrato");
  const pagina = document.createElement("div");
  pagina.innerHTML = renderToStaticMarkup(<ConversaCompartilhada conversa={conversa} />);
  const resposta = pagina.querySelector("article");
  if (resposta === null) throw new Error("página sem a resposta");
  return { texto: resposta.textContent ?? "", lido: lidoComNumeros(resposta), html: resposta.outerHTML };
}

function decodificado(html: string): string {
  try {
    return decodeURIComponent(html);
  } catch {
    return html;
  }
}

function conferir(caso: Caso, visto: Visto): void {
  for (const onde of [visto.texto, visto.lido, visto.html, decodificado(visto.html)]) {
    for (const dado of caso.esconde) expect(junto(onde)).not.toContain(dado);
  }
  for (const trecho of caso.mostra) expect(visto.texto).toContain(trecho);
  if (caso.grupo === "fica") {
    for (const rotulo of ROTULOS) expect(visto.texto).not.toContain(rotulo);
  } else if (caso.grupo !== "atributo") {
    expect(ROTULOS.some((rotulo) => visto.texto.includes(rotulo))).toBe(true);
  }
  if (caso.grupo === "pseudonimo") expect(visto.html).not.toMatch(/cpf:/i);
}

describe("CPF, CNPJ e número longo não aparecem no link público", () => {
  it("os casos cobrem o que foi decidido para o retrato público", () => {
    expect(new Set(CASOS.map((caso) => caso.id)).size).toBe(CASOS.length);
    const ids = CASOS.map((caso) => caso.id);
    for (const pedido of [
      "cpf_com_digito_verificador_errado",
      "cpf_colado_a_um_ano",
      "cnpj_com_pontuacao",
      "cnpj_sem_pontuacao",
      "linha_digitavel_de_darf",
      "telefone_com_ddd",
      "valor_em_reais",
      "cpf_dois_espacos",
      "cpf_entidade_de_espaco_dupla",
      "cpf_tabulacao",
      "cpf_espaco_que_nao_quebra",
      "cpf_espaco_fino",
      "cpf_largura_zero_entre_os_grupos",
    ]) {
      expect(ids).toContain(pedido);
    }
    // Quem esconde algo diz o quê, e quem fica não esconde nada.
    for (const caso of CASOS) {
      expect(caso.esconde.length > 0, caso.id).toBe(caso.grupo !== "fica");
      expect(caso.mostra.length, caso.id).toBeGreaterThan(0);
    }
  });

  describe.each(CASOS)("$grupo: $id", (caso) => {
    it("só com a renderização", () => {
      conferir(caso, renderizado(caso.markdown));
    });

    it("da resposta da API ao HTML da página", () => {
      conferir(caso, daApi(caso.markdown));
    });
  });

  it("o número do item completa o número longo: o texto sai e a lista perde a numeração", () => {
    const { container } = render(<MarkdownPublico texto={"529. **982**.247-25\n530. outro item"} />);
    expect(container.querySelector("ol")).toBeNull();
    expect([...container.querySelectorAll("ul > li")].map((item) => item.textContent)).toEqual([
      "[CPF]",
      "outro item",
    ]);
    expect(container.innerHTML).not.toContain("529");
  });

  it("listas numeradas uma dentro da outra: os números de todas contam, e todas perdem a numeração", () => {
    const { container } = render(<MarkdownPublico texto={"5. 2. 9. 9. 8. 2. 2. 4. 7. 2. **5**"} />);
    expect(container.querySelector("ol")).toBeNull();
    expect(container.querySelectorAll("ul")).toHaveLength(10);
    expect(container.textContent?.trim()).toBe("[CPF]");
  });

  it("os números das listas sozinhos formam o número longo: as listas perdem a numeração", () => {
    const { container } = render(<MarkdownPublico texto={"5. 2. 9. 9. 8. 2. 2. 4. 7. 2. 5. **titular**"} />);
    expect(container.querySelector("ol")).toBeNull();
    expect(container.textContent?.trim()).toBe("titular");
    // O texto do item não tem número: fica como veio, com a formatação.
    expect(container.querySelector("strong")).toHaveTextContent("titular");
  });

  it("só o primeiro texto do item fica na linha do número dele", () => {
    const { container } = render(
      <MarkdownPublico texto={"529. titular\n\n     982.247-25 em outro parágrafo\n\n     7. 982.247-25"} />,
    );
    expect(container.querySelector("ol")?.getAttribute("start")).toBe("529");
    expect(container.textContent).toContain("982.247-25 em outro parágrafo");
    expect(container.textContent).not.toContain("[CPF]");
  });

  it("cada item conta com o número dele, e não com o do primeiro", () => {
    const { container } = render(<MarkdownPublico texto={"9. primeiro item\n10. **123456**.789"} />);
    expect(container.querySelector("ol")).toBeNull();
    expect([...container.querySelectorAll("li")].map((item) => item.textContent)).toEqual([
      "primeiro item",
      "[CPF]",
    ]);
  });

  it("a caixa de tarefa, que não tem texto, não separa o número do item do texto dele", () => {
    const { container } = render(<MarkdownPublico texto={"529. [x] **982**.247-25"} />);
    expect(container.querySelector("ol")).toBeNull();
    expect(container.textContent).not.toContain("982");
    expect(container.textContent).toContain("[CPF]");
  });

  it("o número no texto do item numerado sai sem mexer na lista nem no resto do item", () => {
    const { container } = render(
      <MarkdownPublico texto={"3. titular **529**.982.247-25 no dossiê\n4. outro item"} />,
    );
    expect(container.querySelector("ol")?.getAttribute("start")).toBe("3");
    expect([...container.querySelectorAll("ol > li")].map((item) => item.textContent)).toEqual([
      "titular [CPF] no dossiê",
      "outro item",
    ]);
  });

  describe("na árvore", () => {
    const texto = (value: string): No => ({ type: "text", value });
    const elemento = (tagName: string, children: No[], properties: Record<string, unknown> = {}): No => ({
      type: "element",
      tagName,
      properties,
      children,
    });
    const limpa = (arvore: No): No => {
      rehypeSemNumero()(arvore);
      return arvore;
    };

    it("a lista que perde a numeração perde também o número em que começava", () => {
      const lista = elemento("ol", [elemento("li", [texto("982.247-25")])], { start: 529 });
      limpa({ type: "root", children: [lista] });
      expect(lista).toEqual(elemento("ul", [elemento("li", [texto("[CPF]")])]));
    });

    it("depois de um bloco, o texto do item já não está na linha do número", () => {
      const item = elemento("li", [
        texto("titular"),
        elemento("ul", [elemento("li", [texto("dossiê")])]),
        texto("982.247-25"),
      ]);
      const lista = elemento("ol", [item], { start: 529 });
      limpa({ type: "root", children: [lista] });
      expect(lista.tagName).toBe("ol");
      expect(lista.properties).toEqual({ start: 529 });
      expect(item.children?.at(-1)).toEqual(texto("982.247-25"));
    });

    it("o número do item fica só com o primeiro trecho de texto, e não com o segundo", () => {
      const item = elemento("li", [texto("titular"), elemento("p", [texto("982.247-25")])]);
      const lista = elemento("ol", [item], { start: 529 });
      limpa({ type: "root", children: [lista] });
      expect(lista.tagName).toBe("ol");
      expect(item.children?.at(-1)).toEqual(elemento("p", [texto("982.247-25")]));
    });
  });

  it("a lista numerada comum continua numerada, do número em que começa", () => {
    const { container } = render(
      <MarkdownPublico texto={"7. Lei 14.754/2023\n8. Exercícios de 2024 e 2025\n9. 1.204 itens"} />,
    );
    const lista = container.querySelector("ol");
    expect(lista?.getAttribute("start")).toBe("7");
    expect(lista?.querySelectorAll("li")).toHaveLength(3);
    expect(lidoComNumeros(container)).toContain("7. Lei 14.754/2023");
  });

  it("a tabela continua com o título como nome, já sem o CPF", () => {
    render(
      <MarkdownPublico
        texto={"**Bens de 529\\.982\\.247\\-25**\n\n| Bem | Valor |\n|---|---|\n| Imóvel | R$ 1.000,00 |"}
      />,
    );
    expect(screen.getByRole("region", { name: "Bens de [CPF]" })).toBeInTheDocument();
  });

  it("o trecho que perde o número perde a formatação, e o resto do bloco continua como era", () => {
    const { container } = render(
      <MarkdownPublico
        texto={"Titular **529**.982.247-25, veja [a norma](https://example.com/in-2255) e *isto*."}
      />,
    );
    expect(container.textContent).toBe("Titular [CPF], veja a norma e isto.");
    expect(container.querySelector("strong")).toBeNull();
  });

  it("o que não é número longo fica como veio, com a formatação e o link", () => {
    const markdown = [
      "Valor de **R$ 11.215.400,00** e 1.204 itens em CT-004.",
      "",
      "| Titular | Valor |",
      "|---|---|",
      "| [nome] [nome] (sintética) | R$ 2.998.224,72 |",
      "",
      "Veja [a norma](https://example.com/in-2255) e o hash 9f2c9f2c9f2c9f2c9f2c9f2c9f2c9f2c.",
    ].join("\n");
    const { container } = render(<MarkdownPublico texto={markdown} />);
    expect(container.textContent).toContain("Valor de R$ 11.215.400,00 e 1.204 itens em CT-004.");
    expect(container.querySelector("strong")).toHaveTextContent("R$ 11.215.400,00");
    expect(container.textContent).toContain("[nome] [nome] (sintética)");
    expect(container.textContent).toContain("R$ 2.998.224,72");
    expect(container.textContent).toContain("9f2c9f2c9f2c9f2c9f2c9f2c9f2c9f2c");
    for (const rotulo of ROTULOS) expect(container.textContent).not.toContain(rotulo);
    expect(container.querySelector("a")).toHaveAttribute("href", "https://example.com/in-2255");
  });

  it("o link cujo endereço tem número longo fica na página só como texto", () => {
    const markdown = "Veja [a lei](https://example.com/_ato2023-2026/2023/lei/l14754.htm).";
    const { container } = render(<MarkdownPublico texto={markdown} />);
    expect(container.textContent).toBe("Veja a lei.");
    expect(container.querySelector("a")).toBeNull();
    // Pelo caminho inteiro também: o endereço não chega cortado, com um rótulo no meio.
    const visto = daApi(markdown);
    expect(visto.texto).toContain("Veja a lei.");
    expect(visto.html).not.toMatch(/href|example\.com/);
  });
});
