import { render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { describe, expect, it } from "vitest";
import { compartilhadoDe } from "@/server/compartilhado";
import {
  algarismosQueSobram,
  blocosLidos,
  CASOS,
  junto,
  leituras,
  lidoComNumeros,
  PENDENTES_NO_WEB,
  pelaRegra,
  revelado,
  ROTULOS,
  TROCADA,
  type Caso,
} from "@/test/retrato-publico";
import { ConversaCompartilhada } from "./conversa-compartilhada";
import { MarkdownPublico } from "./markdown-publico";
import { rehypeSemNumero } from "./sem-numero";
import type { No } from "./tabelas";

/** O que a pessoa lê, com os números de lista, o HTML inteiro (com os atributos) e bloco a bloco. */
interface Visto {
  texto: string;
  lido: string;
  html: string;
  blocos: string[];
}

const blocosDe = (no: Node): string[] => blocosLidos(no).map((bloco) => bloco.texto);

/** O HTML que o servidor manda, lido como o navegador o lê. */
function doServidor(elemento: ReactElement): HTMLElement {
  const pagina = document.createElement("div");
  pagina.innerHTML = renderToStaticMarkup(elemento);
  return pagina;
}

/** Só a renderização: o markdown chega como a API mandou. */
function renderizado(markdown: string): Visto {
  const { container } = render(<MarkdownPublico texto={markdown} />);
  return {
    texto: container.textContent ?? "",
    lido: lidoComNumeros(container),
    html: container.innerHTML,
    blocos: blocosDe(container),
  };
}

/** O caminho inteiro, da resposta da API ao HTML que o servidor manda: a resposta e o corpo dela. */
function respostaDaApi(markdown: string): { resposta: Element; corpo: Element } {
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
  const resposta = doServidor(<ConversaCompartilhada conversa={conversa} />).querySelector("article");
  const corpo = resposta?.querySelector(":scope > h2 + div");
  if (!resposta || !corpo) throw new Error("página sem a resposta");
  return { resposta, corpo };
}

function daApi(markdown: string): Visto {
  const { resposta, corpo } = respostaDaApi(markdown);
  return {
    texto: corpo.textContent ?? "",
    lido: lidoComNumeros(corpo),
    html: resposta.outerHTML,
    blocos: blocosDe(corpo),
  };
}

function conferir(caso: Caso, visto: Visto): void {
  // O texto exato de cada bloco: é o que pega o pedaço de número que sobra ao lado do rótulo.
  expect(visto.blocos).toEqual(caso.blocos);
  for (const bloco of visto.blocos) expect(revelado(bloco)).toBeNull();
  for (const onde of [visto.texto, visto.lido, visto.html, ...leituras(visto.html)]) {
    for (const dado of caso.esconde) expect(junto(onde)).not.toContain(dado);
  }
  for (const trecho of caso.mostra) expect(visto.texto).toContain(trecho);
  // No grupo do nome (#272), o rótulo que entra é o "[nome]".
  const rotulos = caso.grupo === "nome" ? ["[nome]"] : ROTULOS;
  if (caso.grupo === "fica") {
    for (const rotulo of rotulos) expect(visto.texto).not.toContain(rotulo);
  } else if (caso.grupo !== "atributo") {
    expect(rotulos.some((rotulo) => visto.texto.includes(rotulo))).toBe(true);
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
      // As duas reproduções da rodada 3: o número partido por negrito, no parágrafo e na célula.
      "cnpj_com_o_primeiro_grupo_em_negrito",
      "cnpj_com_o_primeiro_grupo_em_negrito_em_celula",
      "cpf_com_a_raiz_em_negrito_seguido_de_tres_anos",
      "cpf_com_a_raiz_em_negrito_seguido_de_tres_anos_em_celula",
      "resto_de_cnpj_ligado_ao_rotulo",
      "resto_de_cpf_ligado_ao_rotulo",
      // A regra generalizada: qualquer sinal liga, e a marca de HTML escrita como texto não corta.
      "cpf_entre_aspas_e_parenteses",
      "telefone_com_ddd_entre_parenteses",
      "cpf_com_marca_de_negrito_em_html",
      "cpf_com_marcas_escapadas",
      "cpf_com_comentario_em_html",
      "cpf_com_entidade_escrita_como_texto",
      "cpf_com_algarismos_dentro_da_marca",
      "cpf_com_marca_em_celula",
      "virgula_corta_a_sequencia",
      "sinal_de_menor_com_espaco_nao_e_marca",
      // Os casos que a revisão da API (#193) trouxe: valem nos dois lados.
      "cpf_em_cerca_de_tils_partido_em_duas_linhas",
      "cpf_em_codigo_recuado_partido_em_duas_linhas",
      "cpf_em_celula_que_sobra_na_linha_da_tabela",
      "pseudonimo_com_caractere_invisivel_no_prefixo",
      "pseudonimo_sem_algarismo_com_caractere_de_controle_no_prefixo",
      "lista_que_comeca_em_528_com_o_segundo_item_escrito_como_1",
      "cpf_no_numero_da_lista_com_titulo_no_item",
      "cpf_codificado_na_definicao_do_link",
      "separador_de_linha_antes_do_paragrafo_com_cpf",
      // O número codificado: cada leitura vê o que as outras não veem.
      "cpf_com_porcento_no_lugar_do_hifen",
      "cpf_com_porcento_no_lugar_do_hifen_em_celula",
      "cpf_com_porcento_no_lugar_do_hifen_em_codigo",
      "cpf_sem_pontuacao_com_porcento_no_meio",
      "cpf_com_separadores_em_codificacao_de_url",
      "cpf_com_separadores_codificados_duas_vezes",
      "cpf_com_ponto_codificado_quatro_vezes",
      "cpf_que_so_a_leitura_do_meio_mostra",
      "cpf_com_separadores_codificados_e_um_porcento",
      "cpf_com_espacos_em_codificacao_de_url",
      "cpf_com_espaco_que_nao_quebra_em_codificacao_de_url",
      "cpf_com_largura_zero_em_codificacao_de_url",
      "cpf_com_o_porcento_escrito_como_entidade",
      "cnpj_com_barra_em_codificacao_de_url",
      "pseudonimo_em_codificacao_de_url",
      "pseudonimo_com_largura_zero_codificada_no_prefixo",
      "pseudonimo_com_dois_pontos_como_entidade_em_codigo",
      "cpf_com_porcento_depois_do_numero_da_lista",
      "cpf_com_porcento_no_endereco_do_link",
      "cpf_com_porcento_na_definicao_do_link",
      "cpf_com_espaco_que_nao_quebra_codificado_no_endereco_do_link",
      "codificacao_de_url_sem_numero_longo",
    ]) {
      expect(ids).toContain(pedido);
    }
    // O e2e procura cada trecho escondido na página INTEIRA, que mostra todos os casos juntos: o
    // que um caso esconde não pode estar no que outro mostra, nem na emenda entre dois blocos.
    const pagina = junto(CASOS.map((caso) => caso.blocos.join(" ")).join(" "));
    for (const caso of CASOS) {
      for (const dado of caso.esconde) {
        expect(junto(dado), `${caso.id}: "${dado}" fora da forma reduzida`).toBe(dado);
        expect(pagina.includes(dado), `${caso.id}: "${dado}" está no que outro caso mostra`).toBe(false);
      }
    }
    for (const caso of CASOS) {
      // Quem esconde algo diz o quê, e quem fica não esconde nada. No grupo do rótulo que já
      // chega posto, o que se confere é o texto exato.
      if (caso.grupo !== "rotulo") expect(caso.esconde.length > 0, caso.id).toBe(caso.grupo !== "fica");
      expect(caso.mostra.length, caso.id).toBeGreaterThan(0);
      expect(caso.blocos.length, caso.id).toBeGreaterThan(0);
      // O esperado não pode pedir o que a regra proíbe, em nenhuma leitura.
      for (const bloco of caso.blocos) expect(revelado(bloco), caso.id).toBeNull();
    }
  });

  it("o markdown da resposta só é lido no servidor: os dois componentes recusam o navegador", () => {
    for (const arquivo of ["markdown-publico.tsx", "conversa-compartilhada.tsx"]) {
      const fonte = readFileSync(`src/components/compartilhada/${arquivo}`, "utf8");
      expect(fonte.startsWith('import "server-only";\n'), arquivo).toBe(true);
      expect(fonte, arquivo).not.toMatch(/["']use client["']/);
    }
  });

  describe.each(CASOS)("$grupo: $id", (caso) => {
    // O grupo pendente no web falha por enquanto, e ESTRITO: se passar, o teste falha (#272).
    const teste = PENDENTES_NO_WEB.has(caso.grupo) ? it.fails : it;

    teste("só com a renderização", () => {
      conferir(caso, renderizado(caso.markdown));
    });

    teste("da resposta da API ao HTML da página", () => {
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

    it("o número partido entre nós em linha, em qualquer ponto e em qualquer bloco, sai inteiro", () => {
      const lido = (no: No): string =>
        no.type === "text" ? (no.value ?? "") : (no.children ?? []).map(lido).join("");
      const NUMEROS = [
        "529.982.247-25",
        "12.345.678/0001-00",
        "0001234-56.2026.8.26.0100",
        "R$ 1.234.567,89",
      ];
      let conferidos = 0;
      for (const numero of NUMEROS) {
        const esperado = pelaRegra(`Antes ${numero} depois`);
        for (let de = 0; de < numero.length; de += 1) {
          for (let ate = de + 1; ate <= numero.length; ate += 1) {
            for (const marca of ["strong", "em", "code", "del", "a", "span", "sup"]) {
              for (const tipo of ["p", "li", "td", "th", "h2", "pre"]) {
                const bloco = elemento(tipo, [
                  texto(`Antes ${numero.slice(0, de)}`),
                  elemento(marca, [texto(numero.slice(de, ate))]),
                  texto(`${numero.slice(ate)} depois`),
                ]);
                limpa({ type: "root", children: [elemento("div", [bloco])] });
                if (lido(bloco) !== esperado)
                  expect(lido(bloco), `${tipo} > ${marca} [${de}, ${ate})`).toBe(esperado);
                conferidos += 1;
              }
            }
          }
        }
      }
      expect(conferidos).toBeGreaterThan(20000);
    });

    it("o número partido em três, com uma marca dentro da outra, sai inteiro", () => {
      const numero = "12.345.678/0001-00";
      for (let a = 1; a < numero.length; a += 1) {
        for (let b = a + 1; b < numero.length; b += 1) {
          const bloco = elemento("td", [
            elemento("strong", [texto(numero.slice(0, a)), elemento("em", [texto(numero.slice(a, b))])]),
            elemento("a", [elemento("code", [texto(numero.slice(b))])], { href: "https://example.com/a" }),
          ]);
          limpa({ type: "root", children: [elemento("tr", [bloco])] });
          expect(bloco.children, `[${a}, ${b})`).toEqual([texto("[CNPJ]")]);
        }
      }
    });

    it("o endereço codificado mais de uma vez, ou com % solto, é lido até o fim", () => {
      for (const href of [
        "https://example.com/529%252E982%252E247%252D25",
        "https://example.com/529%25252E982%25252E247%25252D25",
        "https://example.com/100%/529%2E982%2E247%2D25",
        "https://example.com/?q=529+982+247+25",
        "https://example.com/?q=529%2B982%2B247%2B25",
        // O número que só a leitura fechada vê: aberto, o %25 leva os dois últimos dígitos.
        "https://example.com/529.982.247%25",
        "https://example.com/52998%224725",
        "https://example.com/529%2E982%2E247%25",
        // O que só a leitura do meio vê, e o caractere de mais de um byte.
        "https://example.com/529%2E982%2E247%2525",
        "https://example.com/529%C2%A0982%C2%A0247%C2%A025",
        "https://example.com/?cnpj=12.345.678%2F0001-00",
        "https://example.com/529&#46;982&#46;247-25",
        "https://example.com/?titular=cpf%3A9f2c9f2c9f2c",
        // Codificado mais vezes do que se lê: não dá para dizer o que há ali.
        `https://example.com/a%${"25".repeat(40)}2Eb`,
      ]) {
        const link = elemento("a", [texto("a fonte")], { href });
        limpa({ type: "root", children: [elemento("p", [link])] });
        expect(link.properties, href).toEqual({});
      }
      // O endereço sem número longo fica, com ou sem codificação.
      for (const href of [
        "https://example.com/lei%2014.754",
        "https://example.com/a+b?ano=2024",
        "https://example.com/100%",
        "https://example.com/declara%C3%A7%C3%A3o-2024?a=1&ano=2025",
      ]) {
        const link = elemento("a", [texto("a fonte")], { href });
        limpa({ type: "root", children: [elemento("p", [link])] });
        expect(link.properties, href).toEqual({ href });
      }
    });

    it("o número codificado sai de qualquer atributo, e o resto do elemento fica", () => {
      for (const nome of ["href", "title", "id", "className"]) {
        const valor = nome === "className" ? ["nota", "n-529.982.247%25"] : "n-529.982.247%25";
        const link = elemento("a", [texto("a fonte")], { [nome]: valor, rel: "nofollow" });
        limpa({ type: "root", children: [elemento("p", [link])] });
        expect(link, nome).toEqual(elemento("a", [texto("a fonte")], { rel: "nofollow" }));
      }
    });

    it("o atributo que é número, e não texto, também é conferido", () => {
      const celula = elemento("td", [texto("12")], { colSpan: 52998224725, rowSpan: 2 });
      limpa({ type: "root", children: [celula] });
      expect(celula).toEqual(elemento("td", [texto("12")], { rowSpan: 2 }));
    });

    it("o bloco codificado mais vezes do que se lê sai inteiro, e o vizinho fica como veio", () => {
      const [fundo, vizinho] = [
        elemento("p", [
          texto("Registro "),
          elemento("strong", [texto(`a%${"25".repeat(40)}2Eb`)]),
          texto(" ok"),
        ]),
        elemento("p", [elemento("strong", [texto("outro")]), texto(" texto")]),
      ];
      limpa({ type: "root", children: [fundo, vizinho] });
      expect(fundo).toEqual(elemento("p", [texto("[número]")]));
      expect(vizinho).toEqual(elemento("p", [elemento("strong", [texto("outro")]), texto(" texto")]));
    });

    it("o rótulo que entrou por último ainda se liga ao número do item da lista", () => {
      const lista = elemento("ol", [elemento("li", [texto("<a 529<982.247-25>")])], { start: 7 });
      limpa({ type: "root", children: [lista] });
      expect(lista).toEqual(elemento("ul", [elemento("li", [texto("[número]>")])]));
    });

    it("o endereço que já chega com um rótulo no meio não leva a lugar nenhum: sai", () => {
      for (const href of [
        "https://example.com/[CPF]/informe",
        "https://example.com/?cnpj=%5BCNPJ%5D",
        "https://example.com/%5Bn%C3%BAmero%5D",
        "https://example.com/%255BCPF%255D",
        "https://example.com/&#91;CPF&#93;/informe",
      ]) {
        const link = elemento("a", [texto("a fonte")], { href });
        limpa({ type: "root", children: [elemento("p", [link])] });
        expect(link.properties, href).toEqual({});
      }
      // Só o endereço do link: a dica com um rótulo é texto que já foi trocado, e fica.
      const comDica = elemento("a", [texto("a fonte")], {
        href: "https://example.com/a",
        title: "Titular [CPF]",
      });
      limpa({ type: "root", children: [elemento("p", [comDica])] });
      expect(comDica.properties).toEqual({ href: "https://example.com/a", title: "Titular [CPF]" });
    });

    it("o pseudônimo que o markdown leu como link automático volta a ser texto e sai", () => {
      for (const miolo of ["ab12", "9f2c9f2c9f2c9f2c", "titular-1"]) {
        const paragrafo = elemento("p", [
          texto("Titular "),
          elemento("a", [texto(`cpf:${miolo}`)], { href: `cpf:${miolo}` }),
          texto(", do dossiê"),
        ]);
        limpa({ type: "root", children: [paragrafo] });
        expect(paragrafo.children, miolo).toEqual([texto("Titular [CPF], do dossiê")]);
      }
      // Em maiúsculas também, e o link comum não é confundido com ele.
      // O miolo que não é hexadecimal só sai por ter vindo do link automático.
      for (const miolo of ["ab12", "titular-1"]) {
        const maiusculo = elemento("p", [elemento("a", [texto(`CPF:${miolo}`)], { href: `CPF:${miolo}` })]);
        limpa({ type: "root", children: [maiusculo] });
        expect(maiusculo.children, miolo).toEqual([texto("[CPF]")]);
      }
      const comum = elemento("a", [texto("a norma")], { href: "https://example.com/cpf:titular" });
      limpa({ type: "root", children: [elemento("p", [comum])] });
      expect(comum).toEqual(elemento("a", [texto("a norma")], { href: "https://example.com/cpf:titular" }));
    });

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

  it("o título de tabela com número vira texto simples, e o número não vai para o nome da tabela", () => {
    const { container } = render(
      <MarkdownPublico
        texto={"**Bens de 529\\.982\\.247\\-25**\n\n| Bem | Valor |\n|---|---|\n| Imóvel | R$ 1.000,00 |"}
      />,
    );
    expect(container.querySelector("p")?.textContent).toBe("Bens de [CPF]");
    expect(container.querySelector("strong")).toBeNull();
    // Sem o negrito, o parágrafo deixa de ser o título: a tabela fica com o nome de sempre.
    expect(screen.getByRole("region", { name: "Tabela" })).toBeInTheDocument();
    expect(container.innerHTML).not.toContain("529");
  });

  it("o bloco que perde o número vira texto simples, inteiro: sem negrito, sem itálico e sem link", () => {
    const { container } = render(
      <MarkdownPublico
        texto={"Titular **529**.982.247-25, veja [a norma](https://example.com/in-2255) e *isto*."}
      />,
    );
    expect(container.querySelector("p")?.innerHTML).toBe("Titular [CPF], veja a norma e isto.");
  });

  it("o número inteiro dentro de um só negrito, ou de um só link, também vira texto simples", () => {
    for (const markdown of [
      "**529.982.247-25**",
      "[529.982.247-25](https://example.com/a)",
      "`529.982.247-25`",
    ]) {
      const { container, unmount } = render(<MarkdownPublico texto={markdown} />);
      expect(container.querySelector("p")?.innerHTML, markdown).toBe("[CPF]");
      unmount();
    }
  });

  it("o outro bloco da mesma resposta continua com a formatação dele", () => {
    const { container } = render(
      <MarkdownPublico
        texto={"Titular **529**.982.247-25.\n\nVeja **a norma** e [o texto](https://example.com/in)."}
      />,
    );
    const [primeiro, segundo] = [...container.querySelectorAll("p")];
    expect(primeiro?.innerHTML).toBe("Titular [CPF].");
    expect(segundo?.querySelector("strong")).toHaveTextContent("a norma");
    expect(segundo?.querySelector("a")).toHaveAttribute("href", "https://example.com/in");
  });

  describe("o número partido por formatação, em qualquer ponto, pelo caminho inteiro da API ao HTML", () => {
    const NUMEROS = [
      ["529.982.247-25", "[CPF]"],
      ["12.345.678/0001-00", "[CNPJ]"],
      ["529.982.247-25 2024 2025 2026", "[número]"],
    ] as const;
    const MARCAS: [string, (trecho: string) => string][] = [
      ["negrito", (trecho) => `**${trecho}**`],
      ["itálico", (trecho) => `*${trecho}*`],
      ["código", (trecho) => `\`${trecho}\``],
      ["riscado", (trecho) => `~~${trecho}~~`],
      ["link", (trecho) => `[${trecho}](https://example.com/a)`],
    ];
    const BLOCOS: [string, (linhas: string[]) => string][] = [
      ["parágrafo", (linhas) => linhas.join("\n\n")],
      [
        "célula",
        (linhas) =>
          ["| Dossiê | Texto |", "|---|---|", ...linhas.map((linha) => `| CT-001 | ${linha} |`)].join("\n"),
      ],
    ];

    describe.each(MARCAS)("%s", (_nome, marca) => {
      it.each(BLOCOS)("em %s", (_bloco, montar) => {
        for (const [numero, rotulo] of NUMEROS) {
          // Todo trecho do número, de qualquer começo a qualquer fim, dentro da marca.
          const linhas: string[] = [];
          for (let de = 0; de < numero.length; de += 1) {
            for (let ate = de + 1; ate <= numero.length; ate += 1) {
              linhas.push(
                `Antes ${numero.slice(0, de)}${marca(numero.slice(de, ate))}${numero.slice(ate)} depois.`,
              );
            }
          }
          const markdown = montar(linhas);
          // O que o navegador mostraria sem máscara nenhuma, e o que a regra manda fazer com isso.
          const semMascara = blocosDe(
            doServidor(<Markdown remarkPlugins={[remarkGfm]}>{markdown}</Markdown>),
          );
          const naPagina = blocosDe(respostaDaApi(markdown).corpo);
          expect(naPagina).toEqual(semMascara.map(pelaRegra));
          // Onde a marca foi lida como formatação, o bloco inteiro é só o rótulo e o texto em volta.
          const formatadas = semMascara.flatMap((bloco, n) =>
            bloco === `Antes ${numero} depois.` ? [n] : [],
          );
          expect(formatadas.length).toBeGreaterThan(linhas.length / 2);
          for (const n of formatadas) expect(naPagina[n]).toBe(`Antes ${rotulo} depois.`);
        }
      });
    });
  });

  describe("a marca de HTML escrita no markdown, em qualquer ponto do número, pelo caminho inteiro", () => {
    const NUMEROS = [
      ["529.982.247-25", "[CPF]"],
      ["12.345.678/0001-00", "[CNPJ]"],
    ] as const;
    // O que se escreve no markdown. Nada disto é interpretado como HTML: aparece na tela como texto.
    const MARCAS: [string, string][] = [
      ["a marca de abrir", "<b>"],
      ["a marca de fechar", "</b>"],
      ["a quebra de linha", "<br>"],
      ["a quebra de linha fechada", "<br />"],
      ["a marca com atributo", '<span class="a">'],
      ["o comentário", "<!-- nota -->"],
      ["a entidade escrita como texto", "&amp;nbsp;"],
      ["a marca com escape", "\\<i\\>"],
      ["duas marcas e um ponto", "</b>.<i>"],
    ];
    const BLOCOS: [string, (linhas: string[]) => string][] = [
      ["parágrafo", (linhas) => linhas.join("\n\n")],
      [
        "célula",
        (linhas) =>
          ["| Dossiê | Texto |", "|---|---|", ...linhas.map((linha) => `| CT-001 | ${linha} |`)].join("\n"),
      ],
    ];
    const sobra = (bloco: string): string =>
      bloco.replace(/\[(?:CPF|CNPJ|número)\]/g, TROCADA).replace(/[^0-9X]/g, "");

    describe.each(MARCAS)("%s", (_nome, marca) => {
      it.each(BLOCOS)("em %s", (_bloco, montar) => {
        for (const [numero, rotulo] of NUMEROS) {
          // A marca entre dois caracteres quaisquer do número.
          const linhas: string[] = [];
          for (let corte = 1; corte < numero.length; corte += 1) {
            linhas.push(`Antes ${numero.slice(0, corte)}${marca}${numero.slice(corte)} depois.`);
          }
          const markdown = montar(linhas);
          const semMascara = blocosDe(
            doServidor(<Markdown remarkPlugins={[remarkGfm]}>{markdown}</Markdown>),
          );
          const naPagina = blocosDe(respostaDaApi(markdown).corpo);
          // Sem máscara, o número está na tela com a marca no meio, como texto.
          const comMarca = semMascara.filter((bloco) => bloco.startsWith("Antes ") && /[<&]/.test(bloco));
          expect(comMarca).toHaveLength(linhas.length);
          // O que sobra de algarismo na página é o que a regra, dita de outro jeito, deixa sobrar.
          expect(naPagina.map(sobra)).toEqual(semMascara.map(algarismosQueSobram));
          // E o texto é exato: a marca do meio do número sai com ele.
          for (const bloco of naPagina.filter((texto) => texto.startsWith("Antes "))) {
            expect(bloco).toBe(`Antes ${rotulo} depois.`);
          }
        }
      });
    });
  });

  it("o tipo da coluna é decidido pelo que a página mostra: a coluna de números que saíram é de texto", () => {
    const markdown = [
      "| Dossiê | Documento | Itens |",
      "|---|---|---|",
      "| CT-001 | 52998224725 | 1.204 |",
      "| CT-002 | 12345678000100 | 310 |",
    ].join("\n");
    const { container } = render(<MarkdownPublico texto={markdown} />);
    const coluna = (n: number) => [...container.querySelectorAll(`tbody td:nth-child(${n})`)];
    expect(coluna(2).map((celula) => celula.textContent)).toEqual(["[CPF]", "[CNPJ]"]);
    for (const celula of coluna(2)) expect(celula.className).not.toMatch(/font-mono|text-right/);
    // A coluna que continua sendo de números mantém a aparência de número.
    expect(coluna(3).map((celula) => celula.textContent)).toEqual(["1.204", "310"]);
    for (const celula of coluna(3)) expect(celula.className).toMatch(/font-mono/);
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
