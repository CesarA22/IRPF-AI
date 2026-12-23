import { render, screen } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { compartilhadoDe } from "@/server/compartilhado";
import { ConversaCompartilhada } from "./conversa-compartilhada";
import { MarkdownPublico } from "./markdown-publico";

/** CPF de teste, válido e de ninguém. */
const CPF = "529.982.247-25";
const DIGITOS = "52998224725";
const PSEUDONIMO = `cpf:${"9f2c".repeat(16)}`;

/** Só letras, algarismos e o que forma o pseudônimo: é como o olho junta o que o HTML separa. */
const junto = (texto: string) => texto.normalize("NFKC").replace(/[^0-9a-z:]/gi, "");

/** O que a pessoa lê e o HTML inteiro (com os atributos), para procurar o dado nos dois. */
function renderizado(markdown: string): { texto: string; html: string } {
  const { container } = render(<MarkdownPublico texto={markdown} />);
  return { texto: container.textContent ?? "", html: container.innerHTML };
}

function semDadoPessoal({ texto, html }: { texto: string; html: string }): void {
  for (const onde of [texto, html, decodeURIComponent(html)]) {
    expect(junto(onde)).not.toContain(DIGITOS);
    expect(junto(onde)).not.toContain(junto(PSEUDONIMO));
  }
}

describe("o CPF que o Markdown remonta não aparece no link público", () => {
  it.each([
    ["pontuação escapada", "O CPF 529\\.982\\.247\\-25 consta."],
    ["pontuação como entidade", "O CPF 529&period;982&period;247&#45;25 consta."],
    ["algarismos como entidade", "O CPF &#53;&#50;&#57;.982.247-&#x32;&#x35; consta."],
    ["primeiro grupo em negrito", "O CPF **529**.982.247-25 consta."],
    ["itálico no meio e código no fim", "O CPF 529.*982*.247-`25` consta."],
    ["parte dentro de um link", "O CPF [529.982](https://example.com/).247-25 consta."],
    ["parte riscada", "O CPF ~~529.982.247~~-25 consta."],
    ["fim no texto alternativo de uma imagem", "O CPF 529.982.247-![25](https://example.com/a.png) consta."],
    ["sem pontuação, partido por um negrito", "O CPF 52998**224725** consta."],
    ["espaço de largura zero entre os grupos", "O CPF 529\u200b.982\u2060.247-25 consta."],
    ["hífen invisível e marca combinante", "O CPF 5\u00ad29.982.247-2\u03015 consta."],
    ["travessão no lugar do hífen", "O CPF 529.982.247\u201325 consta."],
    ["algarismos de outra escrita, escapados", "O CPF \uff15\uff12\uff19\\.982\\.247\\-25 consta."],
    ["em título", "## Dossiê de 529\\.982\\.247\\-25"],
    ["em item de lista", "- titular 529\\.982\\.247\\-25\n- outro item"],
    ["em citação", "> o CPF **529**.982.247-25 foi informado"],
    ["em bloco de código", "```\n529\u200b.982.247-25\n```"],
    ["dentro de HTML escrito no markdown", 'Veja <span title="529.982.247-25">o titular</span> do dossiê.'],
    ["em bloco de HTML escrito no markdown", "<div>\n529.982.247-25\n</div>"],
    ["com caractere de controle no meio", "O CPF 529\u0001.982.247-25 consta."],
    ["com preenchimento em branco no lugar do espaço", "O CPF 529\u3164982\u3164247\u316425 consta."],
    [
      "em célula de tabela",
      "| Titular | Documento |\n|---|---|\n| [nome] | 529\\.982\\.247\\-25 |\n| [nome] | **529**.982.247-25 |",
    ],
  ])("%s", (_caso, markdown) => {
    const visto = renderizado(markdown);
    semDadoPessoal(visto);
    expect(visto.texto).toContain("[CPF]");
    expect(visto.texto).not.toContain(CPF);
  });

  it.each([
    ["delimitadores como entidade", `Titular &lt;${PSEUDONIMO}&gt;, do dossiê CT-001.`],
    ["delimitadores escapados", `Titular \\<${PSEUDONIMO}\\>, do dossiê CT-001.`],
    ["miolo em negrito", `Titular &lt;cpf:**${PSEUDONIMO.slice(4)}**&gt;, do dossiê CT-001.`],
    ["sem os delimitadores", `Titular ${PSEUDONIMO}, do dossiê CT-001.`],
    ["cru, lido pelo markdown como endereço", `Titular <${PSEUDONIMO}>, do dossiê CT-001.`],
    ["em célula de tabela", `| Titular |\n|---|\n| &lt;${PSEUDONIMO}&gt; |`],
  ])("o pseudônimo do CPF também: %s", (_caso, markdown) => {
    const visto = renderizado(markdown);
    semDadoPessoal(visto);
    expect(visto.texto).toContain("[CPF]");
    expect(visto.texto).not.toMatch(/cpf:/i);
  });

  it.each([
    ["endereço de link", `[a fonte](https://example.com/?cpf=${DIGITOS}) consta.`, "a fonte consta."],
    [
      "endereço de link, codificado",
      "[a fonte](https://example.com/529%2E982%2E247%2D25) consta.",
      "a fonte consta.",
    ],
    ["dica de link", '[a fonte](https://example.com/ "CPF 529\\.982\\.247\\-25") consta.', "a fonte consta."],
    [
      "rótulo de nota de rodapé",
      `Consta a nota[^${DIGITOS}].\n\n[^${DIGITOS}]: texto da nota`,
      "texto da nota",
    ],
    ["linguagem de bloco de código", `\`\`\`${DIGITOS}\nconsulta\n\`\`\``, "consulta"],
    [
      "nome da região da tabela, tirado do título dela",
      "**Bens de 529\\.982\\.247\\-25**\n\n| Bem | Valor |\n|---|---|\n| Imóvel | R$ 1.000,00 |",
      "Imóvel",
    ],
  ])("o CPF também não fica em atributo do HTML: %s", (_caso, markdown, sobra) => {
    const visto = renderizado(markdown);
    semDadoPessoal(visto);
    expect(visto.texto).toContain(sobra);
  });

  it("a tabela continua com o título como nome, já sem o CPF", () => {
    render(
      <MarkdownPublico
        texto={"**Bens de 529\\.982\\.247\\-25**\n\n| Bem | Valor |\n|---|---|\n| Imóvel | R$ 1.000,00 |"}
      />,
    );
    expect(screen.getByRole("region", { name: "Bens de [CPF]" })).toBeInTheDocument();
  });

  it("o que não é CPF fica como veio", () => {
    const markdown = [
      "Protocolo 529\\.982\\.247\\-26, valor de R$ 11.215.400,00 e 1.204 itens em CT-004.",
      "",
      "| Titular | Valor |",
      "|---|---|",
      "| [nome] [nome] (sintética) | R$ 2.998.224,72 |",
      "",
      "Veja [a norma](https://example.com/in-2255) e o hash 9f2c9f2c9f2c9f2c9f2c9f2c9f2c9f2c.",
    ].join("\n");
    const { container } = render(<MarkdownPublico texto={markdown} />);
    expect(container.textContent).toContain("Protocolo 529.982.247-26, valor de R$ 11.215.400,00");
    expect(container.textContent).toContain("[nome] [nome] (sintética)");
    expect(container.textContent).toContain("R$ 2.998.224,72");
    expect(container.textContent).toContain("9f2c9f2c9f2c9f2c9f2c9f2c9f2c9f2c");
    expect(container.textContent).not.toContain("[CPF]");
    expect(container.querySelector("a")).toHaveAttribute("href", "https://example.com/in-2255");
  });

  it("da resposta da API ao HTML da página: o CPF escapado na tabela não chega", () => {
    const conversa = compartilhadoDe({
      titulo: "Titulares do dossiê",
      compartilhado_em: "2026-12-22T13:12:00Z",
      mensagens: [
        {
          papel: "assistant",
          conteudo: [
            "**Titulares**",
            "",
            "| Titular | Documento |",
            "|---|---|",
            "| [nome] | 529\\.982\\.247\\-25 |",
            "| [nome] | 529&period;982&period;247-25 |",
            `| [nome] | &lt;${PSEUDONIMO}&gt; |`,
          ].join("\n"),
          resumida: false,
          criada_em: "2026-12-22T13:05:03Z",
          citacoes: [],
        },
      ],
    });
    expect(conversa).not.toBeNull();
    const html = renderToStaticMarkup(<ConversaCompartilhada conversa={conversa!} />);
    expect(junto(html)).not.toContain(DIGITOS);
    expect(html).not.toMatch(/cpf:/i);
    expect(html.match(/\[CPF\]/g)).toHaveLength(3);
  });
});
