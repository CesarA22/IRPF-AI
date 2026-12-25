import { describe, expect, it } from "vitest";
import {
  CNPJ_PUBLICO,
  comRotulos,
  CPF_PUBLICO,
  emBranco,
  faixasDeNumero,
  limparLinha,
  NUMERO_PUBLICO,
  semNumero,
  temNumero,
  temRotulo,
} from "./numeros";
import { algarismosQueSobram, revelado, TROCADA } from "@/test/retrato-publico";

const CPF = "529.982.247-25";

describe("semNumero: o que não pode aparecer em uma página pública", () => {
  it("o texto sem número longo volta o mesmo, caractere por caractere", () => {
    for (const texto of [
      "",
      "1o: CT-004 ([nome] [nome] (sintético)), com score ponderado igual a 5,0000.",
      "R$ 11.215.400,00 em “Conta bancária” — ½ do total; ﬁm.",
      "R$ 1.234.567,89 e R$ 2.998.224,72 em 31/12/2026.",
      "Lei 14.754/2023, art. 3º, e IN RFB nº 2.255/2025, de 01/01/2026 a 31/12/2026.",
      "hash 9f2c9f2c9f2c9f2c9f2c9f2c9f2c9f2c, anos 2024, 2025 e 2026",
      "R$ 1.234.567,89 (2024) e R$ 2.345.678,90 (2025), ou 12,5% (2024) e 13,5% (2025).",
    ]) {
      expect(semNumero(texto)).toBe(texto);
      expect(faixasDeNumero(texto)).toEqual([]);
      expect(temNumero(texto)).toBe(false);
    }
  });

  it("troca só o número, e deixa o resto do texto como veio", () => {
    expect(semNumero(`Informe de ${CPF}, ½ do total — “ok”.`)).toBe(
      `Informe de ${CPF_PUBLICO}, ½ do total — “ok”.`,
    );
    expect(semNumero(`${CPF} e 52998224725`)).toBe(`${CPF_PUBLICO} e ${CPF_PUBLICO}`);
  });

  it("o rótulo vem do número de dígitos: 11 é CPF, 14 é CNPJ, o resto a partir de 12 é número", () => {
    expect(semNumero("a 1234567890 b")).toBe("a 1234567890 b");
    expect(semNumero("a 12345678901 b")).toBe(`a ${CPF_PUBLICO} b`);
    expect(semNumero("a 123456789012 b")).toBe(`a ${NUMERO_PUBLICO} b`);
    expect(semNumero("a 1234567890123 b")).toBe(`a ${NUMERO_PUBLICO} b`);
    expect(semNumero("a 12345678901234 b")).toBe(`a ${CNPJ_PUBLICO} b`);
    expect(semNumero("a 123456789012345 b")).toBe(`a ${NUMERO_PUBLICO} b`);
    expect(semNumero("a 12.345.678/0001-00 b")).toBe(`a ${CNPJ_PUBLICO} b`);
    expect(semNumero(`a ${"1".repeat(48)} b`)).toBe(`a ${NUMERO_PUBLICO} b`);
  });

  it("não confere dígito verificador: o CPF digitado errado também sai", () => {
    expect(semNumero("Protocolo 529.982.247-26.")).toBe(`Protocolo ${CPF_PUBLICO}.`);
    expect(semNumero("Contato pelo 11 98765-4321.")).toBe(`Contato pelo ${CPF_PUBLICO}.`);
    expect(semNumero("Contato pelo (11) 98765-4321.")).toBe(`Contato pelo (${CPF_PUBLICO}.`);
    expect(semNumero("a 111.111.111-11 b")).toBe(`a ${CPF_PUBLICO} b`);
  });

  it("a unidade é a sequência inteira: o CPF colado a outro número sai junto, sem sobrar pedaço", () => {
    expect(semNumero("CPF 52998224725 2024 consta")).toBe(`CPF ${NUMERO_PUBLICO} consta`);
    expect(semNumero("CPF 529.982.247-25 - 2025 consta")).toBe(`CPF ${NUMERO_PUBLICO} consta`);
    expect(semNumero("em 2024 52998224725")).toBe(`em ${NUMERO_PUBLICO}`);
    expect(semNumero("DARF 85810000001-2 34560385202-6 12220000000-3 00000001234-5.")).toBe(
      `DARF ${NUMERO_PUBLICO}.`,
    );
    expect(semNumero("Processo 0001234-56.2026.8.26.0100.")).toBe(`Processo ${NUMERO_PUBLICO}.`);
  });

  it.each([
    ["espaço", " "],
    ["ponto", "."],
    ["hífen", "-"],
    ["barra", "/"],
    ["barra invertida", "\\"],
    ["sublinhado", "_"],
    ["nada", ""],
    ["ponto e espaço", ". "],
    ["espaço, hífen e espaço", " - "],
    ["três pontos", "..."],
    // As marcas do markdown, que ficam na tela quando ele não as lê como formatação.
    ["asterisco", "*"],
    ["dois asteriscos e ponto", "**."],
    ["til", "~"],
    ["dois tis e ponto", "~~."],
    ["crase", "`"],
    ["crase e ponto", "`."],
    // Qualquer sinal que não seja letra, algarismo nem vírgula: não há lista.
    ["dois-pontos", ":"],
    ["ponto e vírgula", ";"],
    ["aspas", '"'],
    ["apóstrofo", "'"],
    ["parênteses", ")("],
    ["colchetes", "]["],
    ["chaves", "}{"],
    ["sinal de mais", "+"],
    ["igual", "="],
    ["cerquilha", "#"],
    ["barra vertical", "|"],
    ["e comercial", "&"],
    ["arroba", "@"],
    ["por cento", "%"],
    ["cifrão", "$"],
    ["exclamação e interrogação", "!?"],
    ["sinal de maior e de menor", "><"],
    ["circunflexo", "^"],
    ["seta", "\u2192"],
    ["estrela", "\u2605"],
    ["sinal de grau", "\u00b0"],
    ["parágrafo", "\u00a7"],
    ["aspas curvas", "\u201c\u201d"],
    ["símbolo de fora do plano básico", "\u{1d11e}"],
    ["dois símbolos de fora do plano básico", "\u{1d11e}\u{1d11e}"],
    ["apóstrofo modificador", "\u02bc"],
    ["marca de som prolongado", "\u30fc"],
    ["três sinais diferentes", " =("],
  ])("liga os algarismos separados por %s", (_caso, separador) => {
    const escrito = ["529", "982", "247", "25"].join(separador);
    expect(semNumero(`antes ${escrito} depois`)).toBe(`antes ${CPF_PUBLICO} depois`);
  });

  it("só cortam a sequência a letra, a vírgula e mais de três separadores seguidos", () => {
    for (const texto of [
      // Mais de três separadores.
      "1234567 ---- 8901",
      "1234567----8901",
      "1234567 -- 8901",
      "1234567. - .8901",
      "1234567 . - . 8901",
      "1234567 ** 8901",
      "1234567**.*8901",
      "1234567~~~~8901",
      "1234567````8901",
      "1234567 = (8901",
      "1234567 (+) 8901",
      "1234567 | | 8901",
      // A vírgula.
      "1234567, 8901",
      "1234567,8901",
      "1234567 ,8901",
      "1234567\uff0c8901",
      // A letra, de qualquer alfabeto.
      "1234567 e 8901",
      "1234567x8901",
      "1234567 \u00e9 8901",
      "1234567\u00ba8901",
      "1234567\u21168901",
      "1234567 \u0436 8901",
      "1234567\u4e008901",
      "1234567\u{1d4b3}8901",
      "1234567\u{10330}8901",
    ]) {
      expect(semNumero(texto), texto).toBe(texto);
    }
  });

  it("o que não ocupa lugar na tela não conta no limite de três separadores", () => {
    for (const invisivel of [
      "\u0001",
      "\u009f",
      "\u200b",
      "\u00ad",
      "\u0301",
      "\u20e3",
      "\ufeff",
      "\ufe0f",
    ]) {
      const escrito = `1234567.-.${invisivel}8901`;
      expect(semNumero(escrito), JSON.stringify(invisivel)).toBe(CPF_PUBLICO);
      expect(semNumero(`1234567${invisivel}.${invisivel}-${invisivel}.${invisivel}8901`)).toBe(CPF_PUBLICO);
    }
  });

  it("a tabulação e a quebra de linha contam como separador no limite de três", () => {
    for (const espaco of ["\t", "\n", "\r", "\v", "\f", " "]) {
      expect(semNumero(`1234567.-${espaco}8901`), JSON.stringify(espaco)).toBe(CPF_PUBLICO);
      const quatro = `1234567.-.${espaco}8901`;
      expect(semNumero(quatro), JSON.stringify(espaco)).toBe(quatro);
    }
  });

  it("uma sequência de espaços é lida como um espaço só, de qualquer tipo e tamanho", () => {
    for (const espacos of [
      "  ",
      "     ",
      "\t",
      "\t\t",
      " \t ",
      "\u00a0",
      "\u00a0\u00a0",
      " \u00a0 ",
      "\u2009",
      "\u2009\u2009\u2009\u2009",
      "\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a",
      "\u202f",
      "\u205f",
      "\u3000",
      "\u1680",
      "\n",
      "\r\n",
      " \n ",
      "\u2028",
      " \u200b ",
      "\u3164\u3164",
      "\u2800 \u2800",
      // Os espaços que a compatibilidade Unicode não troca pelo espaço comum.
      "\u1680\u1680\u1680\u1680",
      "\u2028\u2029\u2028\u2029",
      "\v\f\v\f",
      "\u115f\u1160\u115f\u1160",
    ]) {
      const escrito = ["529", "982", "247", "25"].join(espacos);
      expect(semNumero(`antes ${escrito} depois`), JSON.stringify(espacos)).toBe(
        `antes ${CPF_PUBLICO} depois`,
      );
    }
    // Com pontuação no meio, os espaços em volta dela contam um de cada lado.
    expect(semNumero("antes 529   .   982   -   247   /   25 depois")).toBe(`antes ${CPF_PUBLICO} depois`);
    expect(semNumero("antes 1234567  -  -  8901 depois")).toBe("antes 1234567  -  -  8901 depois");
  });

  it("a quebra de linha é um espaço: liga o que está antes ao que está depois", () => {
    expect(semNumero("- 2024\n- 2025\n- 2026")).toBe(`- ${NUMERO_PUBLICO}`);
    expect(semNumero("parcela 529.982.\n247-25")).toBe(`parcela ${CPF_PUBLICO}`);
    for (const quebra of ["\r", "\r\n", "\u2028", "\u2029", "\v", "\f"]) {
      expect(semNumero(`1234567${quebra}8901`), JSON.stringify(quebra)).toBe(CPF_PUBLICO);
    }
  });

  it("a marca do markdown que sobra na tela não esconde o número", () => {
    expect(semNumero("Fonte 12**.345**.678/0001-00 paga")).toBe(`Fonte ${CNPJ_PUBLICO} paga`);
    expect(semNumero("Fonte 12~~.345~~.678/0001-00 paga")).toBe(`Fonte ${CNPJ_PUBLICO} paga`);
    expect(semNumero("Fonte 12`.345.678/0001-00 paga")).toBe(`Fonte ${CNPJ_PUBLICO} paga`);
    expect(semNumero("Titular 529.982.247-**25 **2024 do dossiê")).toBe(
      `Titular ${NUMERO_PUBLICO} do dossiê`,
    );
    // A marca em volta do número não é parte dele: fica onde estava.
    expect(semNumero("**529.982.247-25**")).toBe(`**${CPF_PUBLICO}**`);
    // A conta com 11 algarismos ou mais sai também: é o custo aceito no retrato público.
    expect(semNumero("Total de 123456 * 789012 no cálculo")).toBe(`Total de ${NUMERO_PUBLICO} no cálculo`);
    expect(semNumero("Total de 12 * 1.234,56 no cálculo")).toBe("Total de 12 * 1.234,56 no cálculo");
  });

  it.each([
    ["algarismos de largura inteira", "\uff15\uff12\uff19.982.247-25"],
    [
      "tudo em largura inteira, sem nenhum caractere ASCII",
      "\uff15\uff12\uff19\uff0e\uff19\uff18\uff12\uff0e\uff12\uff14\uff17\uff0d\uff12\uff15",
    ],
    ["algarismos arábico-índicos", "\u0665\u0662\u0669.982.247-25"],
    ["algarismos sobrescritos", "\u2075\u00b2\u2079.982.247-25"],
    ["algarismos em círculo", "\u2464\u2461\u2468.982.247-25"],
    ["espaço de largura zero", "529\u200b.982.247-25"],
    ["junção de largura zero e marca de direção", "529\u200d.982\u200e.247\u2060-25"],
    ["hífen invisível", "529.982.247-\u00ad25"],
    ["marca combinante", "5\u030129.982.247-25"],
    ["seletor de variação", "5\ufe0f29.982.247-25"],
    ["travessão", "529.982.247\u201425"],
    ["hífen que não quebra", "529.982.247\u201125"],
    ["sinal de menos", "529.982.247\u221225"],
    ["ponto mediano", "529\u00b7982\u00b7247-25"],
    ["marcador de lista no lugar do ponto", "529\u2022982\u2022247-25"],
    ["reticências", "529\u2026982\u2026247\u202625"],
    ["barra de fração e barra de divisão", "529\u2044982\u2215247-25"],
    ["barra invertida e sublinhado de largura inteira", "529\uff3c982\uff3f247-25"],
    ["marca de ordem de bytes", "529.\ufeff982.247-25"],
    ["caractere de controle", "529\u0001.982.247\u009f-25"],
    ["preenchimento coreano, que ocupa lugar e não mostra nada", "529\u3164982\u3164247\u316425"],
    ["braille vazio", "529\u2800982\u2800247\u280025"],
    ["acento solto, que a normalização lê como espaço", "529\u00b4982\u00b4247\u00b425"],
    ["asterisco, til e crase de largura inteira", "529\uff0a982\uff5e247\uff4025"],
    ["asterisco de operador, baixo, pesado e arábico", "5\u22172\u204e9\u2731982\u066d247-25"],
    ["til de operador e traço ondulado", "529\u223c982\u2053247-25"],
    ["crase modificadora e apóstrofo invertido", "529\u02cb982\u2035247-25"],
  ])("acha o número escrito com %s", (_caso, escrito) => {
    expect(semNumero(`antes ${escrito} depois`)).toBe(`antes ${CPF_PUBLICO} depois`);
  });

  it("troca o pseudônimo do CPF, com ou sem os delimitadores", () => {
    const hex = "9f2c".repeat(16);
    expect(semNumero(`Titular <cpf:${hex}> do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semNumero(`Titular <cpf:oculto> do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semNumero(`Titular cpf:${hex} do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semNumero(`Titular \uff1c\uff43\uff50\uff46\uff1a${hex}\uff1e do dossiê`)).toBe(
      `Titular ${CPF_PUBLICO} do dossiê`,
    );
    // No markdown os delimitadores podem vir como entidade: saem junto, e não sobra "<[CPF]>".
    expect(semNumero(`Titular &lt;cpf:${hex}&gt; do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semNumero(`| CT-001 | \\<cpf:${hex}\\> |`)).toBe(`| CT-001 | \\${CPF_PUBLICO} |`);
    expect(semNumero("Titular CPF:9F2C9F2C9F2C do dossiê")).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    // A sigla em uma frase comum não é pseudônimo.
    expect(semNumero("Informe o cpf: ele é obrigatório.")).toBe("Informe o cpf: ele é obrigatório.");
  });

  it("o miolo do pseudônimo pode vir com espaço, hífen ou outro sinal, como o número", () => {
    const partes = ["5a3c", "5a3c", "5a3c", "5a3c"];
    for (const entre of [" ", "-", " - ", "\n", "*", "\u200b", "/"]) {
      const miolo = partes.join(entre);
      expect(semNumero(`Titular cpf:${miolo} consta.`), entre).toBe(`Titular ${CPF_PUBLICO} consta.`);
      expect(semNumero(`Titular <cpf: ${miolo}> consta.`), entre).toBe(`Titular ${CPF_PUBLICO} consta.`);
    }
    for (const comeco of ["CPF : ", "cpf:", "cpf:**", "cpf: _", "Cpf:\n", "cpf\t: "]) {
      for (const hex of ["5a3c", "cafe"]) {
        expect(semNumero(`Titular ${comeco}${hex} consta.`), comeco).toBe(`Titular ${CPF_PUBLICO} consta.`);
      }
    }
    // Quatro sinais, vírgula ou letra que não é hexadecimal cortam o miolo.
    for (const texto of [
      "Titular cpf:5a3----c5a consta.",
      "Titular cpf:5a3,c5a consta.",
      "Titular cpf:5a3xc5a consta.",
      "Titular cpf:5a3 consta.",
      "Titular cpf:----5a3c consta.",
      "Titular cpf:, 5a3c consta.",
      "Titular cpf----:5a3c consta.",
      "Titular cp----f:5a3c consta.",
      "Titular c----pf:5a3c consta.",
      "Titular c,pf:5a3c consta.",
      "Titular c1pf:5a3c consta.",
      "Titular cpf 5a3c consta.",
      "CPF: de acordo com 3 fontes",
      "O CPF: dado do titular",
      "O CPF: baga de teste",
    ]) {
      expect(semNumero(texto), texto).toBe(texto);
    }
  });

  it("as partes do pseudônimo se ligam por até três sinais, no prefixo e no miolo", () => {
    const PARTES = [..."cpf:abcdef"];
    const sinais = ["-", " ", ".", "*", '"', "\u{1f539}", "é"];
    // A cada vez, os sinais entram em um ponto só, de "c" e "p" até os dois últimos hexadecimais.
    for (let em = 1; em < PARTES.length; em += 1) {
      const com = (meio: string) =>
        `Titular ${PARTES.slice(0, em).join("")}${meio}${PARTES.slice(em).join("")} consta.`;
      for (const sinal of sinais) {
        const onde = `${em}: ${JSON.stringify(sinal)}`;
        for (const quantos of [1, 2, 3]) {
          // Dois espaços seguidos são um só na tela: o espaço vai sozinho ou entre outros sinais.
          const meio = sinal === " " ? " - ".slice(0, quantos) : sinal.repeat(quantos);
          expect(semNumero(com(meio)), onde).toBe(`Titular ${CPF_PUBLICO} consta.`);
          expect(semNumero(`<${com(meio).slice(8, -8)}>`), onde).toBe(CPF_PUBLICO);
        }
        const quatro = com(sinal === " " ? " - -" : sinal.repeat(4));
        // Com quatro, só o que sobra inteiro depois do corte ainda é um miolo: aqui, nada é.
        if (em <= 7 && sinal !== ".") expect(semNumero(quatro), onde).toBe(quatro);
      }
    }
    // O sinal entre o "<" e o prefixo também conta, e o quarto deixa o "<" de fora.
    expect(semNumero("<---cpf:oculto> consta.")).toBe(`${CPF_PUBLICO} consta.`);
    expect(semNumero("<----cpf:oculto> consta.")).toBe("<----cpf:oculto> consta.");
  });

  it("o limite de sinais do pseudônimo conta caracteres, e não as duas metades de um emoji", () => {
    const hex = "5a3c".repeat(16);
    for (const corte of [1, 2, 3, 4, 5, 32, 63]) {
      const partido = (meio: string) =>
        `Titular cpf:${hex.slice(0, corte)}${meio}${hex.slice(corte)} consta.`;
      for (const meio of [" \u{1f539} ", "\u{1f539}\u{1f539}\u{1f539}", "\u{1f539}-\u{1f539}", " - "]) {
        expect(semNumero(partido(meio)), `${corte} ${meio}`).toBe(`Titular ${CPF_PUBLICO} consta.`);
      }
    }
    // Quatro emojis são quatro sinais. Só letras, para nenhum algarismo ligar os dois lados.
    const quatro = `Titular cpf:abc${"\u{1f539}".repeat(4)}def consta.`;
    expect(semNumero(quatro)).toBe(quatro);
  });

  it("a palavra colada no fim não segura o miolo na tela", () => {
    const hex = "9f2c".repeat(16);
    for (const palavra of ["x", "o titular", "xyz9", "_", "\ufffdx", "\u200bx", "é"]) {
      expect(semNumero(`Titular cpf:${hex}${palavra} consta.`), palavra).toBe(
        `Titular ${CPF_PUBLICO}${palavra} consta.`,
      );
    }
    // Em grupos, sai até o último que termina sem letra: o resto é o começo de uma palavra.
    expect(semNumero("Titular cpf:abcd abcd abcdx consta.")).toBe(`Titular ${CPF_PUBLICO} abcdx consta.`);
    // Oito seguidos já não são palavra; sete ainda podem ser.
    expect(semNumero("Titular cpf:abcdefabx consta.")).toBe(`Titular ${CPF_PUBLICO}x consta.`);
    expect(semNumero("Titular cpf:abcdefax consta.")).toBe("Titular cpf:abcdefax consta.");
    expect(semNumero("O CPF: acabado de sair")).toBe("O CPF: acabado de sair");
  });

  it("dois pseudônimos seguidos, com qualquer coisa entre eles, saem os dois", () => {
    const um = "9f2c".repeat(8);
    const outro = "5a3d".repeat(8);
    const ENTRE = [
      "",
      "x",
      " ",
      ", ",
      "-",
      "/",
      "\u{1f539}",
      "\ufffd",
      "\u200b",
      "<i>",
      "</b>",
      "&nbsp;",
      " e ",
      "c",
    ];
    const PREFIXOS = ["cpf:", "<cpf:", "CPF: ", "c\ufffdpf:", "c.p.f.:", "c<b>pf</b>:", "cpf&#58;"];
    for (const entre of ENTRE) {
      for (const prefixo of PREFIXOS) {
        for (const curto of [4, 8, 32]) {
          // Quatro hexadecimais com uma letra colada são o começo de uma palavra.
          if (curto === 4 && entre === "x") continue;
          const texto = `Titulares cpf:${um.slice(0, curto)}${entre}${prefixo}${outro} constam.`;
          const saida = semNumero(texto);
          expect(saida, JSON.stringify(texto)).not.toContain("9f2c");
          expect(saida, JSON.stringify(texto)).not.toContain("5a3d");
          expect(saida, JSON.stringify(texto)).toMatch(/^Titulares \[(?:CPF|número)\].* constam\.$/);
        }
      }
    }
  });

  it("a sigla PF de uma lista comum não é o pseudônimo", () => {
    for (const texto of [
      "c) PF: 27,5%; d) PJ: 34%",
      "a) MEI: isento; b) PJ: 2024; c) PF: de acordo com a tabela",
      "doc. PF: declaração de 2024",
      "CC/PF: abc",
    ]) {
      expect(semNumero(texto), texto).toBe(texto);
    }
  });

  it("o pseudônimo feito só de algarismos sai inteiro, como pseudônimo", () => {
    expect(semNumero("Titular <cpf:12345678901234567890> do dossiê")).toBe(
      `Titular ${CPF_PUBLICO} do dossiê`,
    );
    expect(semNumero("Titular cpf:12345678901234 do dossiê")).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
  });

  describe("o que já chega trocado vale por algarismo", () => {
    it.each([
      ["o resto de um CNPJ depois do rótulo", "Fonte 12.[número] paga", `Fonte ${NUMERO_PUBLICO} paga`],
      [
        "o resto de um CPF antes do rótulo",
        "Titular 529.982.247-[CNPJ] no dossiê",
        `Titular ${NUMERO_PUBLICO} no dossiê`,
      ],
      ["um ano depois do rótulo", "Titular [CPF] 2024 no dossiê", `Titular ${NUMERO_PUBLICO} no dossiê`],
      ["um ano antes do rótulo", "Em 2024 [CPF] consta", `Em ${NUMERO_PUBLICO} consta`],
      [
        "um só algarismo colado ao rótulo",
        "Titular [CNPJ]7 no dossiê",
        `Titular ${NUMERO_PUBLICO} no dossiê`,
      ],
      ["um CPF inteiro ao lado do rótulo", "a 529.982.247-25 [CPF] b", `a ${NUMERO_PUBLICO} b`],
      ["um CNPJ inteiro ao lado do rótulo", "a [número] 12.345.678/0001-00 b", `a ${NUMERO_PUBLICO} b`],
      ["algarismos dos dois lados", "a 1-[CPF]-2 b", `a ${NUMERO_PUBLICO} b`],
      ["três separadores entre o rótulo e o algarismo", "a [CPF] - 2 b", `a ${NUMERO_PUBLICO} b`],
      ["dois rótulos e um algarismo no fim", "a [CPF] [CNPJ] 2 b", `a ${NUMERO_PUBLICO} b`],
      ["o rótulo em minúsculas", "a [cpf] 2024 b", `a ${NUMERO_PUBLICO} b`],
      ["o rótulo sem acento", "a [numero] 2024 b", `a ${NUMERO_PUBLICO} b`],
      ["o rótulo com o acento separado da letra", "a [nu\u0301mero] 2024 b", `a ${NUMERO_PUBLICO} b`],
      ["a marca do markdown entre o algarismo e o rótulo", "a 12**.[número] b", `a ${NUMERO_PUBLICO} b`],
      [
        "um ano depois do pseudônimo",
        "Titular <cpf:ab12> 2024 no dossiê",
        `Titular ${NUMERO_PUBLICO} no dossiê`,
      ],
      [
        "um ano antes do pseudônimo sem delimitadores",
        "Em 2024 cpf:9f2c9f2c9f2c consta",
        `Em ${NUMERO_PUBLICO} consta`,
      ],
      [
        "algarismos depois do pseudônimo com delimitadores",
        "Titular <cpf:12345678901234> 5678 do dossiê",
        `Titular ${NUMERO_PUBLICO} do dossiê`,
      ],
      [
        "a contagem depois de dois-pontos",
        "Titular [CPF]: 3 documentos",
        `Titular ${NUMERO_PUBLICO} documentos`,
      ],
      ["o ano entre parênteses", "Titular [CPF] (2024)", `Titular ${NUMERO_PUBLICO})`],
    ])("%s: sai tudo junto, como número", (_caso, texto, esperado) => {
      expect(semNumero(texto)).toBe(esperado);
    });

    it("o rótulo sem algarismo ligado fica como está", () => {
      for (const texto of [
        "Titular [CPF], fonte [CNPJ] e processo [número].",
        "Titulares [CPF] [CPF] e [CNPJ]-[número]",
        "Titular [CPF], em 2024",
        "Titular [CPF], com 3 documentos",
        "Titular [CPF] em 2024",
        "Titular [CPF] - - 2024",
        "Titular [CPF]----2024",
        "[nome] 2024 e [CPF",
        "CPF] 2024, [CPF 2024] e [ CPF ] 2024",
        "[CPFS] 2024 e [CNPJ ativo] 2024",
      ]) {
        expect(semNumero(texto), texto).toBe(texto);
        expect(temNumero(texto), texto).toBe(false);
      }
    });

    it("o pseudônimo sem algarismo ligado vira o rótulo do CPF, e o rótulo ao lado dele fica", () => {
      expect(semNumero("Titular <cpf:ab12> [CNPJ] no dossiê")).toBe(
        `Titular ${CPF_PUBLICO} [CNPJ] no dossiê`,
      );
      expect(semNumero("<cpf:ab12> <cpf:cd34>")).toBe(`${CPF_PUBLICO} ${CPF_PUBLICO}`);
      expect(semNumero("<cpf:ab12><cpf:cd34>")).toBe(`${CPF_PUBLICO}${CPF_PUBLICO}`);
      expect(semNumero("a <cpf:ab&cd> b")).toBe(`a ${CPF_PUBLICO} b`);
      // Cada sequência é uma: o pseudônimo que saiu com um algarismo não volta na seguinte.
      expect(semNumero("Titular <cpf:ab12> 2024 e <cpf:cd34>, em 2025")).toBe(
        `Titular ${NUMERO_PUBLICO} e ${CPF_PUBLICO}, em 2025`,
      );
    });

    it("os dois-pontos e o miolo depois do rótulo completam outro pseudônimo, que sai", () => {
      expect(semNumero("Titular [CPF]:abcdabcd consta.")).toBe(`Titular [${CPF_PUBLICO} consta.`);
      expect(semNumero("Titular [CPF]: de acordo")).toBe("Titular [CPF]: de acordo");
    });

    it("a faixa cobre do primeiro algarismo ao fim do rótulo, no texto recebido", () => {
      const texto = "ab 12.[número] cd";
      expect(faixasDeNumero(texto)).toEqual([{ de: 3, ate: 14, rotulo: NUMERO_PUBLICO }]);
      const invertido = "ab [CPF]\u2009\u200925 cd";
      expect(faixasDeNumero(invertido)).toEqual([{ de: 3, ate: 12, rotulo: NUMERO_PUBLICO }]);
    });

    it("aplicar a regra de novo ao que ela devolveu não muda nada", () => {
      for (const texto of [
        "CPF 529.982.247-25 2024 consta",
        "Titular 529.982.247-25, em 2024",
        "Titular 529.982.247-25 e 12.345.678/0001-00, processo 0001234-56.2026.8.26.0100.",
        "Titular <cpf:ab12> 2024 e <cpf:cd34>, 2025",
        "Fonte 12**.345**.678/0001-00 paga em 2024 - 2025",
        "1234567 ---- 8901 52998224725",
      ]) {
        const uma = semNumero(texto);
        expect(semNumero(uma), texto).toBe(uma);
      }
    });
  });

  it("as faixas apontam para o texto recebido, mesmo quando a leitura muda o tamanho", () => {
    const texto = `ﬁcha ㈱ ${CPF} fim`;
    const [faixa] = faixasDeNumero(texto);
    expect(faixa && texto.slice(faixa.de, faixa.ate)).toBe(CPF);
    expect(faixa?.rotulo).toBe(CPF_PUBLICO);

    const espacado = "ﬁcha ㈱ 529 \u00a0\t 982\u200b\u200b  247 \u2009 25\u200b fim";
    const [outra, ...resto] = faixasDeNumero(espacado);
    expect(resto).toEqual([]);
    expect(outra && espacado.slice(outra.de, outra.ate)).toBe("529 \u00a0\t 982\u200b\u200b  247 \u2009 25");
    expect(semNumero(espacado)).toBe(`ﬁcha ㈱ ${CPF_PUBLICO}\u200b fim`);

    // Um caractere que a leitura abre em vários sai inteiro.
    expect(semNumero("a 1234567890\u00bd b")).toBe(`a ${NUMERO_PUBLICO} b`);
    expect(semNumero("a \u32511234567890 b")).toBe(`a ${NUMERO_PUBLICO} b`);
  });

  it("comRotulos põe cada rótulo no lugar da faixa dele", () => {
    expect(comRotulos("abc", [])).toBe("abc");
    expect(
      comRotulos("0123456789", [
        { de: 0, ate: 2, rotulo: "[a]" },
        { de: 5, ate: 6, rotulo: "[b]" },
      ]),
    ).toBe("[a]234[b]6789");
  });

  it("emBranco: o texto que não mostra nada", () => {
    for (const texto of ["", " ", "\n\t ", "\u200b", " \u00a0\u200b\u3164\ufeff "]) {
      expect(emBranco(texto), JSON.stringify(texto)).toBe(true);
    }
    for (const texto of ["a", " 1 ", "\u200b.", "-"]) expect(emBranco(texto), texto).toBe(false);
  });
});

describe("a marca de HTML escrita como texto é transparente", () => {
  it.each([
    ["a marca de abrir e a de fechar", "<b>529</b>.982.247-25", `<b>${CPF_PUBLICO}`],
    ["a quebra de linha, aberta e fechada", "529<br>982<br/>247<br />25", CPF_PUBLICO],
    ["a marca com atributos", '529<span class="a" id=x>982</span>247-25', CPF_PUBLICO],
    ["a marca em maiúsculas", "529<BR>982<Br>247<bR>25", CPF_PUBLICO],
    ["a marca com a barra de escape", "529\\<br\\>982\\<br\\>247\\<br\\>25", CPF_PUBLICO],
    ["o comentário", "529<!-- a -->982<!-- b > c < d -->247<!---->25", CPF_PUBLICO],
    ["o comentário que começa com o sinal de fechar", "529<!--> - - -->982.247-25", CPF_PUBLICO],
    ["o comentário com a barra de escape", "529\\<!-- a --\\>982.247-25", CPF_PUBLICO],
    ["a entidade com nome", "529&nbsp;982&period;247&hyphen;25", CPF_PUBLICO],
    ["a entidade com número", "529&#46;982&#x2E;247&#45;25", CPF_PUBLICO],
    ["a entidade com a barra de escape", "529\\&nbsp;982\\&nbsp;247\\&nbsp;25", CPF_PUBLICO],
    ["várias marcas seguidas", "529</b></i><u><s>982<b><i>247</i></b><br><br><br><br>25", CPF_PUBLICO],
    ["marcas e separadores", "529 <b>.</b> 982 <i>-</i> 247<u> / </u>25", CPF_PUBLICO],
    ["o CNPJ", '<span class="a">12</span>.345.<i>678</i>/0001-00', `<span class="a">${CNPJ_PUBLICO}`],
    ["a marca muito longa", `529<span title="${"nota ".repeat(400)}">982.247-25`, CPF_PUBLICO],
    ["a marca que atravessa a quebra de linha", '529<span\n class="a">982.247-25', CPF_PUBLICO],
  ])("%s não corta o número", (_caso, escrito, esperado) => {
    expect(semNumero(`antes ${escrito} depois`)).toBe(`antes ${esperado} depois`);
  });

  it("a marca não conta no limite de três separadores, e o separador de fora dela conta", () => {
    expect(semNumero("1234567.-.<b>8901")).toBe(CPF_PUBLICO);
    expect(semNumero("1234567<b>.</b>-<i>.</i>8901")).toBe(CPF_PUBLICO);
    for (const texto of [
      "1234567.-.<b>.8901",
      "1234567<b>.</b>-<i>.</i><u>.</u>8901",
      "1234567 <b> . </b> 8901",
    ]) {
      expect(semNumero(texto), texto).toBe(texto);
    }
    // A barra de escape logo antes da marca faz parte dela; a que está solta é um separador.
    expect(semNumero("1234567.-.\\<b>8901")).toBe(CPF_PUBLICO);
    expect(semNumero("1234567.-.\\ <b>8901")).toBe("1234567.-.\\ <b>8901");
  });

  it("o algarismo escrito dentro da marca aparece na tela, e conta", () => {
    expect(semNumero('Veja <span title="529.982.247-25">o titular</span> do dossiê')).toBe(
      `Veja <span title="${CPF_PUBLICO}">o titular</span> do dossiê`,
    );
    expect(semNumero("O CPF 529<982>247<b>25 consta")).toBe(`O CPF ${CPF_PUBLICO} consta`);
    expect(semNumero("O CPF 529<982>247<25> consta")).toBe(`O CPF ${CPF_PUBLICO}> consta`);
    expect(semNumero("O CPF 529<b>982<247-25 x> consta")).toBe(`O CPF ${CPF_PUBLICO} x> consta`);
    expect(semNumero('Lote 1 <span title="529.982.247-25">2</span> fechado')).toBe(
      `Lote ${NUMERO_PUBLICO}</span> fechado`,
    );
    // Na tela são 13 algarismos; aberta a entidade, são os 11 do CPF, no mesmo trecho.
    expect(semNumero("O CPF 529&#57;82&#50;4725 consta")).toBe(`O CPF ${CPF_PUBLICO} consta`);
    // O custo aceito: o número curto ao lado de uma marca com algarismo soma com ele.
    expect(semNumero("Lote 12345 <img width=678901> fechado")).toBe(`Lote ${CPF_PUBLICO}> fechado`);
    expect(semNumero("Lote 1234567890<h2>x")).toBe(`Lote ${CPF_PUBLICO}>x`);
  });

  it("o rótulo conta os algarismos de fora das marcas quando eles bastam", () => {
    expect(semNumero("529<h2>.982.247-25")).toBe(CPF_PUBLICO);
    expect(semNumero("529&#46;982&#46;247&#45;25")).toBe(CPF_PUBLICO);
    expect(semNumero("12<h1>.345.678/0001-00")).toBe(CNPJ_PUBLICO);
    expect(semNumero("12<34>5678901234")).toBe(NUMERO_PUBLICO);
    // A conta é de cada sequência: a anterior, que ficou, não entra.
    expect(semNumero("lote 12345 e 529<982>247<b>25")).toBe(`lote 12345 e ${CPF_PUBLICO}`);
    // Sem 11 fora das marcas, valem todos.
    expect(semNumero("529<982>247<b>25")).toBe(CPF_PUBLICO);
    expect(semNumero('<a title="12.345.678/0001-00">')).toBe(`<a title="${CNPJ_PUBLICO}">`);
    expect(semNumero("1234<678>90123<45>6")).toBe(NUMERO_PUBLICO);
  });

  it("o que não é marca não é transparente", () => {
    for (const texto of [
      // O sinal de menor com espaço depois, o que não fecha e o par vazio.
      "Se 1234567 < 8 e 9012 > 5.",
      "1234567 < x > 8901",
      "1234567 <ab 8901",
      "1234567 <> 8901",
      "1234567 <a <b 8901",
      // O comentário que não fecha e a entidade sem ponto e vírgula, ou longa demais.
      "1234567 <!-- a 8901",
      "1234567 &ab 8901",
      `1234567&${"a".repeat(33)};8901`,
      "1234567 &a b; 8901",
      // O que parece pseudônimo e não fecha como um não é pseudônimo nem marca.
      "1234567 <cpf:xy 8901",
      // Sem número longo, o HTML fica como veio.
      "<h2>Resumo de 2024</h2>",
      "<td colspan=2>R$ 1.234,56</td>",
      "Use <b>negrito</b> e <br> em 2024, com <h2>título</h2>.",
    ]) {
      expect(semNumero(texto), texto).toBe(texto);
    }
    // Os sinais da marca, sozinhos, são separadores como os outros.
    expect(semNumero("1234567<>8901")).toBe(CPF_PUBLICO);
    expect(semNumero("1234567 & 8901")).toBe(CPF_PUBLICO);
    expect(semNumero("1 <!-- 23456789012")).toBe(`1 <!-- ${CPF_PUBLICO}`);
    // Aberta, a entidade é o sinal de menor, que liga o algarismo ao pseudônimo.
    expect(semNumero("12345&lt;cpf:0123456789ab")).toBe(NUMERO_PUBLICO);
    expect(semNumero("12345 e &lt;cpf:0123456789ab")).toBe(`12345 e &lt;${CPF_PUBLICO}`);
  });

  it("a marca é transparente também para o pseudônimo: no prefixo, no miolo e em volta", () => {
    for (const [texto, esperado] of [
      ["Titular cpf:abcd<i>abcdabcd</i> consta.", `Titular ${CPF_PUBLICO}</i> consta.`],
      ["Titular c<b>pf</b>:abcdabcd consta.", `Titular ${CPF_PUBLICO} consta.`],
      ["Titular cpf:<i>abcdabcd</i> consta.", `Titular ${CPF_PUBLICO}</i> consta.`],
      // O "b" da marca também é um hexadecimal: sai junto, e sobra só o sinal dela.
      ["Titular cpf:<b>abcdabcd</b> consta.", `Titular ${CPF_PUBLICO}> consta.`],
      ["Titular cpf:ab<!-- nota longa, com xyz -->cdab consta.", `Titular ${CPF_PUBLICO} consta.`],
      ["Titular cpf:ab<!-- x > y -->cdab consta.", `Titular ${CPF_PUBLICO} consta.`],
      ["Titular cpf:ab&naoexiste;cdab consta.", `Titular ${CPF_PUBLICO} consta.`],
      // Lida, a marca gasta os três sinais; saltada, sobra lugar para o de depois dela.
      ["Titular cpf:ab</>-cdab consta.", `Titular ${CPF_PUBLICO} consta.`],
      ["Titular <cpf:ab<i>xyz</i>cd> consta.", `Titular ${CPF_PUBLICO} consta.`],
      ["Titular <c<b>pf</b>:oculto> consta.", `Titular ${CPF_PUBLICO} consta.`],
      ['Titular c<a title="x">pf:9f2c<b></b>9f2c consta.', `Titular ${CPF_PUBLICO} consta.`],
      // Cada marca é lida dos dois jeitos: no mesmo texto, uma tem o pseudônimo dentro e outra o parte.
      ["Titular <!-- cpf:9f2c<i>9f2c9f2c</i> --> consta.", `Titular <!-- ${CPF_PUBLICO}</i> --> consta.`],
      // Três sinais depois do "<" ainda ligam: é a forma com delimitador, que vai até o ">".
      ["Titular <!--c<i>pf</i>:abcdabcd--> consta.", `Titular ${CPF_PUBLICO} consta.`],
      ["Titular <!-- c<!-- x -->pf:abcdabcd consta.", `Titular <!-- ${CPF_PUBLICO} consta.`],
      // O "<!--" acaba no "-->" ou, como marca comum, no primeiro ">".
      ["Titular c<!-- x>pf:abcdabcd --> consta.", `Titular ${CPF_PUBLICO} --> consta.`],
      ['<p title="cpf:abcd">abcd<i>abcd</i></p>', `<p title="${CPF_PUBLICO}</i></p>`],
      ["Titular cpf:ab---\\<i>cdab consta.", `Titular ${CPF_PUBLICO} consta.`],
      // A marca pode ter o pseudônimo dentro, e o que vem depois dela não o desfaz.
      ["Titular <x cpf:abcdabcd> consta.", `Titular <x ${CPF_PUBLICO}> consta.`],
      ["Titular cpf:abcdabcd<i>xyz</i> consta.", `Titular ${CPF_PUBLICO}<i>xyz</i> consta.`],
      // Os sinais de fora da marca contam, e o quarto corta.
      ["Titular cpf:abc-<i>--</i>-def consta.", "Titular cpf:abc-<i>--</i>-def consta."],
      ["Titular cpf:abc-<i>-</i>-def consta.", `Titular ${CPF_PUBLICO} consta.`],
      // Sem a marca, "abc" e "xyz" são uma palavra só: não é miolo.
      ["Titular cpf:abc<i>xyz</i> consta.", "Titular cpf:abc<i>xyz</i> consta."],
    ] as const) {
      expect(semNumero(texto), texto).toBe(esperado);
    }
  });

  it("o pseudônimo continua sendo pseudônimo, dentro e ao lado da marca", () => {
    expect(semNumero("Titular <b><cpf:ab12></b>, do dossiê")).toBe(
      `Titular <b>${CPF_PUBLICO}</b>, do dossiê`,
    );
    // O "b" de `</b>` é um hexadecimal: sai junto, e sobra só o sinal da marca.
    expect(semNumero("Titular <b>&lt;cpf:ab12&gt;</b>, do dossiê")).toBe(
      `Titular <b>${CPF_PUBLICO}>, do dossiê`,
    );
    expect(semNumero("Titular <i>&lt;cpf:ab12&gt;</i>, do dossiê")).toBe(
      `Titular <i>${CPF_PUBLICO}</i>, do dossiê`,
    );
    expect(semNumero('<a href="cpf:0123456789ab">x</a>')).toBe(`<a href="${CPF_PUBLICO}">x</a>`);
    expect(semNumero("<CPF:AB12> e &LT;CPF:AB12&GT;")).toBe(`${CPF_PUBLICO} e ${CPF_PUBLICO}`);
    // O algarismo ligado ao pseudônimo através da marca é o resto do mesmo número.
    expect(semNumero("Titular <cpf:ab12><b>2024</b> no dossiê")).toBe(
      `Titular ${NUMERO_PUBLICO}</b> no dossiê`,
    );
    expect(semNumero('Titular <span title="[CPF]">7</span>')).toBe(
      `Titular <span title="${NUMERO_PUBLICO}</span>`,
    );
    // O miolo completo termina no delimitador; o que ainda não veio pode estar depois dele.
    expect(semNumero("Titular <cpf:abcdabcd> abcd consta.")).toBe(`Titular ${CPF_PUBLICO} abcd consta.`);
    expect(semNumero("Titular <cpf:abcdabcd><i>abcd</i>")).toBe(`Titular ${CPF_PUBLICO}<i>abcd</i>`);
    expect(semNumero("Titular <cpf:> abcdabcd consta.")).toBe(`Titular ${CPF_PUBLICO} consta.`);
    expect(semNumero("Titular <cpf:ab>cdab consta.")).toBe(`Titular ${CPF_PUBLICO} consta.`);
    // O delimitador do pseudônimo não sobra ao lado do rótulo.
    expect(semNumero("1234 <cpf:0123456789ab> 5678")).toBe(NUMERO_PUBLICO);
    expect(semNumero("a.<cpf:0123456789ab>.b")).toBe(`a.${CPF_PUBLICO}.b`);
  });
});

describe("o que está codificado é lido fechado e aberto, e sai o que qualquer leitura achar", () => {
  /** O texto em codificação de URL, com a codificação aplicada de novo a cada camada. */
  const emUrl = (texto: string, camadas = 1): string => {
    let codificado = [...new TextEncoder().encode(texto)]
      .map((byte) => `%${byte.toString(16).toUpperCase().padStart(2, "0")}`)
      .join("");
    for (let camada = 1; camada < camadas; camada += 1) codificado = codificado.replaceAll("%", "%25");
    return codificado;
  };
  const partido = (separador: string): string => ["529", "982", "247", "25"].join(separador);

  it.each([
    ["o por cento no lugar do hífen, que com os dois dígitos do fim parece um byte", "529.982.247%25"],
    ["o ponto e o hífen", "529%2E982%2E247%2D25"],
    ["o ponto e o hífen em minúsculas", "529%2e982%2e247%2d25"],
    ["o espaço", partido("%20")],
    ["o espaço que não quebra, de dois bytes", partido("%C2%A0")],
    ["a largura zero, de três bytes", partido("%E2%80%8B")],
    ["a marca de ordem de bytes, que não tem algarismo", partido("%EF%BB%BF")],
    ["o símbolo de quatro bytes", partido(emUrl("\u{1d11e}"))],
    ["o byte solto, que não forma caractere", partido("%A0")],
    ["a forma longa demais, que não é UTF-8 válido", partido("%C0%AE")],
    ["a marca de HTML em codificação de URL", partido("%3Cb%3E")],
    ["o ponto codificado duas vezes", partido("%252E")],
    ["o ponto codificado quatro vezes", partido("%2525252E")],
    ["o espaço que não quebra codificado três vezes", partido(emUrl("\u00a0", 3))],
    ["o por cento codificado, que só a leitura do meio mostra", "529%2E982%2E247%2525"],
    ["os algarismos do começo codificados", `${emUrl("529")}.982.247-25`],
    ["o número inteiro codificado", emUrl(CPF)],
    ["o número inteiro codificado três vezes", emUrl(CPF, 3)],
    ["algarismos de largura inteira codificados", `${emUrl("\uff15\uff12\uff19")}.982.247-25`],
    ["o byte escrito em largura inteira", partido("\uff05\uff12\uff25")],
    ["um invisível no meio do byte", partido("%2\u200bE")],
    ["o por cento como entidade", partido("&#37;2E")],
    ["o por cento como entidade com nome", partido("&percnt;2E")],
    ["a letra do byte como entidade", partido("%2&#69;")],
    ["a entidade em codificação de URL", partido("%26%2346%3B")],
    ["a entidade escrita duas vezes", partido("&amp;#46;")],
    ["os algarismos do começo como entidade", "&#53;&#50;&#57;.982.247-25"],
    ["o caractere que não existe", partido("&#x110000;")],
  ])("%s", (_caso, escrito) => {
    expect(semNumero(`antes ${escrito} depois`)).toBe(`antes ${CPF_PUBLICO} depois`);
    expect(temNumero(escrito)).toBe(true);
  });

  it("o por cento em qualquer ponto do número sem pontuação", () => {
    for (const numero of ["52998224725", "12345678000100"]) {
      for (let corte = 1; corte < numero.length; corte += 1) {
        const escrito = `${numero.slice(0, corte)}%${numero.slice(corte)}`;
        const saida = semNumero(`antes ${escrito} depois`);
        // O rótulo conta os algarismos de fora do byte quando eles bastam: no CNPJ, sobram 12.
        if (numero.length === 11) expect(saida, escrito).toBe(`antes ${CPF_PUBLICO} depois`);
        else expect(saida, escrito).toMatch(/^antes \[(?:CNPJ|número)\] depois$/);
      }
    }
  });

  it("o CNPJ e o número de outro tamanho mantêm o rótulo deles", () => {
    expect(semNumero("Empresa 12.345.678%2F0001-00 consta")).toBe(`Empresa ${CNPJ_PUBLICO} consta`);
    expect(semNumero("Empresa 12%2E345%2E678%252F0001%2D00 consta")).toBe(`Empresa ${CNPJ_PUBLICO} consta`);
    expect(semNumero("CPF 529%2E982%2E247%2D25%202024 consta")).toBe(`CPF ${NUMERO_PUBLICO} consta`);
  });

  it("no meio de um endereço sai só o número", () => {
    expect(semNumero("Consulte https://example.com/?cpf=529%2E982%2E247%2D25&ano=2024 no recibo.")).toBe(
      `Consulte https://example.com/?cpf=${CPF_PUBLICO}&ano=2024 no recibo.`,
    );
    // O algarismo do byte ao lado conta, e o trecho começa nele.
    expect(semNumero("Consulte https%3A%2F%2Fexample.com%2F529.982.247%25 no recibo.")).toBe(
      `Consulte https%3A%2F%2Fexample.com%${NUMERO_PUBLICO} no recibo.`,
    );
  });

  it("o por cento que é sinal, junto de separadores codificados, não esconde o número", () => {
    // Nenhuma leitura junta os 11 dígitos, mas todos estão na tela: o byte é transparente, e os
    // algarismos dele contam. Por isso o total passa de 11.
    expect(semNumero("antes 529%2E982%2E247%25 depois")).toBe(`antes ${NUMERO_PUBLICO} depois`);
    expect(semNumero("antes 529%98%2E2.247-25 depois")).toBe(`antes ${NUMERO_PUBLICO} depois`);
  });

  it("o por cento com um algarismo só não é byte: é separador, e conta no limite de três", () => {
    expect(semNumero("1234567890..%1")).toBe(CPF_PUBLICO);
    expect(semNumero("1234567890...%1")).toBe("1234567890...%1");
    // Com os dois é byte: não conta, e os algarismos dele somam.
    expect(semNumero("123456789...%10")).toBe(CPF_PUBLICO);
  });

  it("o caractere de vários bytes é aberto inteiro: algarismo, espaço ou invisível", () => {
    // Algarismo matemático em negrito, de quatro bytes. Fechado, o texto tem algarismos demais
    // para um CPF: o rótulo vem da leitura aberta, a única em que são 11.
    expect(semNumero("529982247%F0%9D%9F%90%F0%9D%9F%93")).toBe(CPF_PUBLICO);
    expect(semNumero("529982247%EF%BC%92%EF%BC%95")).toBe(CPF_PUBLICO);
    // Invisível de dois, três e quatro bytes no meio do prefixo do pseudônimo.
    for (const invisivel of ["\u00ad", "\u200b", "\u{e0001}"]) {
      expect(semNumero(`c${emUrl(invisivel)}pf:abcdefab`), emUrl(invisivel)).toBe(CPF_PUBLICO);
    }
  });

  it("a entidade é aberta em decimal, em hexadecimal e pelo nome", () => {
    for (const doisPontos of ["&#58;", "&#0058;", "&#x3a;", "&#X3A;", "&#x00003A;", "&colon;"]) {
      expect(semNumero(`Titular cpf${doisPontos}abcdefab`), doisPontos).toBe(`Titular ${CPF_PUBLICO}`);
    }
    // Como o HTML, sem o ponto e vírgula: o código em qualquer caso, e o nome só dos antigos.
    for (const escrito of ["529&nbsp982&nbsp247&nbsp25", "529&middot;982&middot247&middot25"]) {
      expect(semNumero(`antes ${escrito} depois`), escrito).toBe(`antes ${CPF_PUBLICO} depois`);
    }
    for (const escrito of ["cpf&#58abcdefab", "cpf&#00000000000058;abcdefab", "529&nbsp982;247&nbsp25"]) {
      expect(semNumero(escrito), escrito).toBe(CPF_PUBLICO);
    }
    for (const texto of ["529&period982&period247&period25", "cpf&notit;abcdefab", "R&NBSP;D"]) {
      expect(semNumero(texto), texto).toBe(texto);
    }
    // `&ampcolon;` não é um nome, mas começa por `&amp`, que abre: o que sobra é `&colon;`.
    expect(semNumero("Titular cpf&ampcolon;9f2c9f2c")).toBe(`Titular ${CPF_PUBLICO}`);
    // O caractere invisível não aparece, mas separa o código do que vem depois dele.
    for (const escrito of ["cpf&#58\u200b9f2c9f2c", "cpf&#x3a\u200babcdefab", "cpf&amp;#58\u200b9f2c9f2c"]) {
      expect(semNumero(escrito), escrito).toBe(CPF_PUBLICO);
    }
    // Nome que não existe fica como está, e não vira nada.
    for (const texto of ["cpf&naoexiste;abcdefab", "cpf&#x110000;abcdefab", "cpf&#;abcdefab"]) {
      expect(semNumero(texto)).toBe(texto);
    }
  });

  it("o pseudônimo codificado sai, mesmo sem algarismo nenhum à vista", () => {
    const hex = "9f2c".repeat(16);
    for (const escrito of [
      `cpf%3A${hex}`,
      `%3Ccpf%3A${hex}%3E`,
      `%253Ccpf%253A${hex}%253E`,
      emUrl(`<cpf:${hex}>`),
      `c%E2%80%8Bpf:${hex}`,
      `cpf&#58;${hex}`,
      `cpf&colon;${hex}`,
      `&lt;cpf&#58;${hex}&gt;`,
      "%3Ccpf%3Aoculto%3E",
      // Só letras: nem o byte nem a entidade têm algarismo que chame a leitura.
      "c%EF%BB%BFpf:abcdefab",
      "cpf&colon;abcdefab",
      "c&ZeroWidthSpace;pf:abcdefab",
      "&lt;cpf&colon;abcdef&gt;",
    ]) {
      expect(semNumero(`Titular ${escrito} consta`), escrito).toBe(`Titular ${CPF_PUBLICO} consta`);
    }
  });

  it("o rótulo codificado vale por algarismo, como o que está à vista", () => {
    expect(semNumero("Titular %5BCPF%5D 2024 consta")).toBe(`Titular ${NUMERO_PUBLICO} consta`);
    expect(semNumero("Titular %5BCPF%5D, em 2024")).toBe("Titular %5BCPF%5D, em 2024");
    for (const texto of ["a [CPF] b", "%5BCNPJ%5D", "%255Bn%25C3%25BAmero%255D", "&#91;CPF&#93;", "[numero]"])
      expect(temRotulo(texto), texto).toBe(true);
    for (const texto of ["[cpf]", "[Cnpj]", "[NUMERO]", "%5bcpf%5d"])
      expect(temRotulo(texto), texto).toBe(true);
    for (const texto of ["", "CPF", "%5BCPF", "[nome]", "%5Bnome%5D 2024"])
      expect(temRotulo(texto), texto).toBe(false);
    // Além do limite de leituras não dá para dizer que não tem.
    expect(temRotulo(emUrl("a", 31))).toBe(false);
    expect(temRotulo(emUrl("a", 32))).toBe(true);
  });

  it("o texto codificado sem número longo fica como veio, sem abrir nada", () => {
    for (const texto of [
      "Alíquota de 15%, de 27,5% e de 100%2026 em 31/12/2026.",
      "Busca por lei%2014.754 e por a%2Cb em 2024",
      "https://example.com/declara%C3%A7%C3%A3o-2024?a=1&ano=2025",
      "100%25 do total em 2024",
      "R&D; e AT&T em 2024, com &naoexiste; e &nbsp; no texto",
      "50%/50%, %zz, %2 e % em 2024",
      "&#; &#x; &; &#99999999; e &#x1234567;",
    ]) {
      expect(semNumero(texto), texto).toBe(texto);
      expect(temNumero(texto), texto).toBe(false);
    }
    // O custo aceito: a vírgula codificada é marca, e não corta como a vírgula à vista.
    expect(semNumero("antes 1234567%2C8901 depois")).toBe(`antes ${CPF_PUBLICO} depois`);
  });

  it("a faixa aponta para o texto recebido, com o caractere codificado inteiro", () => {
    for (const escrito of [
      "529%2E982%2E247%2D25",
      `529${emUrl("\u00a0", 3)}982.247-25`,
      "529&amp;#46;982\u200b.247-25",
      `${emUrl("5")}29.982.247-2${emUrl("5")}`,
    ]) {
      const texto = `ﬁcha ㈱ ${escrito} fim`;
      expect(faixasDeNumero(texto), escrito).toEqual([
        { de: 7, ate: 7 + escrito.length, rotulo: CPF_PUBLICO },
      ]);
    }
  });

  it("onde as leituras se cruzam sai um trecho só, com o rótulo do mais largo", () => {
    // Aberto, o %41 é a letra A, que separa o CPF do ano; na tela são algarismos, e o trecho é maior.
    expect(semNumero("antes 529.982.247-25%41 2024 depois")).toBe(`antes ${NUMERO_PUBLICO} depois`);
    // Dois números que nenhuma leitura liga continuam sendo dois.
    expect(semNumero("529%2E982%2E247%2D25 e 12.345.678%2F0001-00")).toBe(`${CPF_PUBLICO} e ${CNPJ_PUBLICO}`);
  });

  it("codificado mais vezes do que se lê, o texto sai inteiro", () => {
    for (let camadas = 1; camadas <= 31; camadas += 1) {
      const texto = `antes 529${emUrl(".", camadas)}982.247-25 depois`;
      expect(semNumero(texto), `${camadas}`).toBe(`antes ${CPF_PUBLICO} depois`);
    }
    for (const camadas of [32, 33, 200]) {
      expect(semNumero(`antes 529${emUrl(".", camadas)}982.247-25 depois`), `${camadas}`).toBe(
        NUMERO_PUBLICO,
      );
      // Não importa o que há ali: ninguém leu até o fim.
      expect(semNumero(`antes ${emUrl("a", camadas)} depois`), `${camadas}`).toBe(NUMERO_PUBLICO);
      expect(temNumero(emUrl("a", camadas)), `${camadas}`).toBe(true);
    }
  });
});

describe("a regra é reaplicada ao resultado até não achar mais nada", () => {
  // Cada nível abre uma marca que só fecha quando o número de dentro sai: o rótulo tira o `<` do
  // meio dela, e o algarismo de fora passa a estar ligado ao rótulo.
  const aninhado = (niveis: number): string =>
    `${Array.from({ length: niveis }, (_, n) => `${n + 1}<a `).join("")}529<982.247-25>${">".repeat(niveis)}`;

  it("o rótulo que entrou liga o que está ao lado dele", () => {
    expect(comRotulos(aninhado(1), faixasDeNumero(aninhado(1)))).toBe(`1<a ${CPF_PUBLICO}>>`);
    expect(semNumero(aninhado(1))).toBe(`${NUMERO_PUBLICO}>>`);
    expect(semNumero(`antes ${aninhado(4)} depois`)).toBe(`antes ${NUMERO_PUBLICO}>>>>> depois`);
  });

  it("se cada volta deixa outra por fazer, o texto sai inteiro", () => {
    expect(semNumero(`antes ${aninhado(5)} depois`)).toBe(NUMERO_PUBLICO);
    expect(semNumero(`antes ${aninhado(40)} depois`)).toBe(NUMERO_PUBLICO);
  });

  it("o que a tela mostra antes do texto conta para a sequência, em qualquer volta", () => {
    expect(limparLinha("titular do dossiê", "7. ")).toEqual({ texto: "titular do dossiê", semAntes: false });
    expect(limparLinha("982.247-25 consta", "529. ")).toEqual({
      texto: `${CPF_PUBLICO} consta`,
      semAntes: true,
    });
    expect(limparLinha("titular 529.982.247-25", "7. ")).toEqual({
      texto: `titular ${CPF_PUBLICO}`,
      semAntes: false,
    });
    // Só o que está antes forma o número longo: o texto fica como veio.
    expect(limparLinha("titular", "5. 2. 9. 9. 8. 2. 2. 4. 7. 2. 5. ")).toEqual({
      texto: "titular",
      semAntes: true,
    });
    // Só na segunda volta o número da lista se liga ao rótulo.
    expect(limparLinha("<a 529<982.247-25>", "7. ")).toEqual({ texto: `${NUMERO_PUBLICO}>`, semAntes: true });
    expect(limparLinha(aninhado(5), "x ")).toEqual({ texto: NUMERO_PUBLICO, semAntes: true });
    expect(limparLinha(aninhado(5))).toEqual({ texto: NUMERO_PUBLICO, semAntes: false });
  });
});

// Sorteio que se repete: o mesmo teste, as mesmas cadeias.
function sorteador(semente: number): () => number {
  let estado = semente;
  return () => {
    estado = (estado + 0x6d2b79f5) | 0;
    let t = Math.imul(estado ^ (estado >>> 15), 1 | estado);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe("a regra, dita de outro jeito, em textos sorteados", () => {
  const ALGARISMOS = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "529", "982", "24725", "2024"];
  const SINAIS = [" ", " ", ".", "-", "/", "(", ")", ":", "=", "+", "*", '"', "!", ";", "#", "\\", "  "];
  const CORTES = [",", "a", "b", " e ", "x"];
  const MARCAS = [
    "<b>",
    "</b>",
    "<br>",
    "<br />",
    '<a title="',
    '">',
    "<",
    ">",
    "< ",
    "<!--",
    "-->",
    "<!-- x -->",
    "&nbsp;",
    "&#46;",
    "&",
    "\\<i>",
    "<12>",
    "<h2>",
  ];
  const sobra = (texto: string): string =>
    texto.replace(/\[(?:CPF|CNPJ|número)\]/g, TROCADA).replace(/[^0-9X]/g, "");

  it.each([
    ["só algarismos e sinais", [ALGARISMOS, SINAIS], 11],
    ["com letra e vírgula", [ALGARISMOS, ALGARISMOS, SINAIS, SINAIS, CORTES], 23],
    ["com marcas de HTML", [ALGARISMOS, ALGARISMOS, SINAIS, MARCAS], 37],
    ["com tudo", [ALGARISMOS, ALGARISMOS, ALGARISMOS, SINAIS, SINAIS, MARCAS, MARCAS, CORTES], 53],
  ] as const)("%s", (_nome, fontes, semente) => {
    const sorteio = sorteador(semente);
    const um = <T>(lista: readonly T[]): T => lista[Math.floor(sorteio() * lista.length)] as T;
    let trocadas = 0;
    let inteiras = 0;
    for (let n = 0; n < 6000; n += 1) {
      const pedacos = Array.from({ length: 3 + Math.floor(sorteio() * 22) }, () => um(um(fontes)));
      const texto = pedacos.join("");
      // "&", "#" e um número lado a lado, por acaso, são uma entidade: há outra leitura, e esta
      // segunda opinião só vê a da tela. O sorteio com codificação, logo abaixo, cobre esse texto.
      if (/&#(?!46;)[0-9]/.test(texto)) continue;
      const esperado = algarismosQueSobram(texto);
      const obtido = sobra(comRotulos(texto, faixasDeNumero(texto)));
      if (obtido !== esperado) expect(obtido, JSON.stringify(texto)).toBe(esperado);
      const estavel = semNumero(texto);
      if (temNumero(estavel)) expect(estavel, JSON.stringify(texto)).toBe(semNumero(estavel));
      const tem = temNumero(texto);
      if (tem !== esperado.includes(TROCADA)) expect(tem, JSON.stringify(texto)).toBe(!tem);
      if (tem) trocadas += 1;
      else inteiras += 1;
    }
    // O sorteio cobre os dois lados: o texto em que algo sai e o texto que fica como veio.
    expect(trocadas).toBeGreaterThan(500);
    expect(inteiras).toBeGreaterThan(500);
  });
});

describe("a regra contra a segunda opinião, em textos codificados sorteados", () => {
  const ALGARISMOS = ["5", "29", "529", "982", "247", "25", "2024", "12345678"];
  const SINAIS = [" ", ".", "-", "/", ":", "%", "&", ";", "<", ">", "\u200b"];
  const CORTES = [",", "a", " e ", "E", "%2C", "%41", "&comma;"];
  const CODIGOS = [
    ...["%2E", "%2D", "%20", "%2f", "%25", "%252E", "%25252D", "%C2%A0", "%25C2%25A0", "%E2%80%8B"],
    ...["%EF%BB%BF", "%35", "%EF%BC%95", "%A0", "%C0%AE", "%3Cb%3E", "%26%2346%3B", "%2", "%\u200b2E"],
    ...["&#46;", "&#x2D;", "&#53;", "&nbsp;", "&percnt;", "&#37;2E", "&amp;#46;", "&naoexiste;"],
    // Sem o ponto e vírgula, o que vem depois pode continuar o código ou o nome.
    ...["&#46", "&#x2e", "&nbsp", "&middot", "&amp", "&amp#46", "&notit;"],
    // O que não é caractere: o controle em código, e o sinal que o markdown põe no lugar dele.
    ...["&#1;", "&#127;", "&#xFDD0;", "\ufffd", "%EF%BF%BD", "%FF"],
  ];
  const PSEUDONIMOS = [
    ...["cpf:", "<cpf:", "cpf%3A", "%3Ccpf%3A", "c%E2%80%8Bpf&#58;", "c%EF%BB%BFpf:", "&lt;cpf&colon;"],
    ...["cpf: ", "< cpf :", "cpf&#58", "&ltcpf&#x3a", "5a3c-", "5a3c "],
    ...["abcdefab", "9f2c9f2c", "abc", ">", "%3E", "&gt;"],
    ...["c\ufffdpf:", "c&#1;pf:", "c.p.f.:", "c<b>pf</b>:", "cpf\u{1f539}:", "\u{1f539}", " \u{1f539} "],
    ...["<i>", "</i>", "<!-- x -->", "ab", '"'],
  ];

  it.each([
    ["algarismos e codificação", [ALGARISMOS, ALGARISMOS, SINAIS, CODIGOS, CORTES], 101],
    ["algarismos, codificação e pseudônimo", [ALGARISMOS, SINAIS, CODIGOS, PSEUDONIMOS, PSEUDONIMOS], 103],
  ] as const)("%s", (_nome, fontes, semente) => {
    const sorteio = sorteador(semente);
    const um = <T>(lista: readonly T[]): T => lista[Math.floor(sorteio() * lista.length)] as T;
    const conta = { sai: 0, fica: 0, inteiro: 0 };
    for (let n = 0; n < 2500; n += 1) {
      const texto = Array.from({ length: 2 + Math.floor(sorteio() * 9) }, () => um(um(fontes))).join("");
      const saida = semNumero(texto);
      // Nada do que a página mostra revela o que a regra proíbe, em nenhuma leitura.
      const sobra = revelado(saida);
      if (sobra !== null) expect(sobra, `${JSON.stringify(texto)} -> ${JSON.stringify(saida)}`).toBeNull();
      // E só sai o que alguma leitura do texto recebido mostrava.
      const mostrava = revelado(texto) !== null;
      if (saida === NUMERO_PUBLICO && !mostrava) conta.inteiro += 1;
      else if (temNumero(texto) !== mostrava) expect(temNumero(texto), JSON.stringify(texto)).toBe(mostrava);
      if (mostrava) conta.sai += 1;
      else if (saida !== texto) expect(saida === NUMERO_PUBLICO, JSON.stringify(texto)).toBe(true);
      else conta.fica += 1;
    }
    // O sorteio cobre os dois lados, e quase nunca passa do limite de leituras.
    expect(conta.sai).toBeGreaterThan(300);
    expect(conta.fica).toBeGreaterThan(300);
    expect(conta.inteiro).toBeLessThan(25);
  });
});

describe("o pseudônimo inteiro sai, não importa o que venha colado antes ou depois", () => {
  const INTEIROS = ["cpf:", "<cpf:", "CPF: ", "c.p.f.:", "c\ufffdpf:", "cpf\u{1f539}:"];
  const COM_MARCA = ["c&#1;pf:", "c<b>pf</b>:", "c<!-- x -->pf:", "cpf%3A", "cpf&#58;", "cp%66:", "&#99;pf:"];
  const EM_VOLTA = [
    ...["", " ", ", ", ".", "-", ":", "%", "&", "&#", "&#x", ";", "<", ">", "[", "[CPF]", "\\", "\u{1f539}"],
    ...[
      "\ufffd",
      "\ue000",
      "\u200b",
      "x",
      "o titular ",
      "é",
      "a",
      " e ",
      "c",
      "cp",
      "cpf",
      "abcdefab",
      "9f2c",
    ],
    ...[
      "2024",
      "529.982",
      "<b>",
      "</b>",
      "<!--",
      "-->",
      "&nbsp;",
      "&amp",
      "&notit;",
      "%2",
      "%2E",
      "%25",
      "%EF%BF%BD",
    ],
  ];

  it("em textos sorteados, com dois ou três pseudônimos", () => {
    const sorteio = sorteador(20261225);
    const um = <T>(lista: readonly T[]): T => lista[Math.floor(sorteio() * lista.length)] as T;
    const hexadecimais = (quantos: number) =>
      Array.from({ length: quantos }, () => um([..."0123456789abcdef"])).join("");
    for (let n = 0; n < 1500; n += 1) {
      const miolos = Array.from({ length: 2 + Math.floor(sorteio() * 2) }, () =>
        hexadecimais(um([8, 12, 32, 64])),
      );
      const entre = um(["", "", " ", "-", " \u{1f539} ", "<i>", "</i>", "<!-- x -->", "&nbsp;", "\ufffd"]);
      const texto = miolos
        .map((miolo) => {
          const emGrupos = miolo.match(/.{8}|.+$/g) ?? [];
          const antes = `${um(EM_VOLTA)}${um(EM_VOLTA)}`;
          // "%2" e "&#x" antes do "c" formam outro código com ele: o prefixo que precisa ser aberto
          // já não tem o "c". O que está inteiro à vista tem.
          const fundeComC = /(?:%[0-9a-f]|&#x?[0-9a-f]*)$/.test(antes);
          const prefixo = um(fundeComC ? INTEIROS : [...INTEIROS, ...COM_MARCA]);
          return `${antes}${prefixo}${emGrupos.join(entre)}${um(EM_VOLTA)}`;
        })
        .join("");
      const saida = semNumero(texto);
      for (const miolo of miolos) {
        for (let i = 0; i + 8 <= miolo.length; i += 4) {
          const pedaco = miolo.slice(i, i + 8);
          if (saida.includes(pedaco))
            expect(saida, `${JSON.stringify(texto)}: ${pedaco}`).not.toContain(pedaco);
        }
      }
    }
  });
});

describe("o que não mostra nada na tela não esconde nada", () => {
  const CONTROLES = Array.from({ length: 160 }, (_, codigo) => String.fromCharCode(codigo)).filter(
    (sinal) => /\p{Cc}/u.test(sinal) && !/[\t\n\v\f\r\x85]/.test(sinal),
  );
  /** Substituição, uso privado, código que não é caractere, sem caractere e metade de um par. */
  const SEM_CARACTERE = ["\ufffd", "\ue000", "\u{10fffd}", "\ufdd0", "\uffff", "\u0378", "\ud83d", "\udd39"];

  it("no prefixo e no miolo do pseudônimo, um ou muitos", () => {
    expect(CONTROLES).toHaveLength(59);
    for (const sinal of [...CONTROLES, ...SEM_CARACTERE, "\u200b", "\u00ad", "\u0301"]) {
      const codigo = `U+${sinal.codePointAt(0)?.toString(16)}`;
      for (const cinco of [sinal, sinal.repeat(5)]) {
        expect(semNumero(`<c${cinco}pf:abcdefabcdefabcd>`), codigo).toBe(CPF_PUBLICO);
        expect(
          semNumero(`Titular c${cinco}p${cinco}f${cinco}:${cinco}abcd${cinco}efab consta.`),
          codigo,
        ).toBe(`Titular ${CPF_PUBLICO} consta.`);
        expect(temNumero(`${sinal}cpf${sinal}:abcdefab`), codigo).toBe(true);
      }
    }
  });

  it("entre os algarismos do número, um ou muitos, sem contar no limite de separadores", () => {
    for (const sinal of [...CONTROLES, ...SEM_CARACTERE]) {
      const codigo = `U+${sinal.codePointAt(0)?.toString(16)}`;
      for (const cinco of [sinal, sinal.repeat(5)]) {
        expect(semNumero(`O CPF 529${cinco}982${cinco}247${cinco}25 consta.`), codigo).toBe(
          `O CPF ${CPF_PUBLICO} consta.`,
        );
        expect(semNumero(`529 .${cinco} 982.247-25`), codigo).toBe(CPF_PUBLICO);
      }
    }
  });

  it("escrito em código ou em codificação de URL, também", () => {
    for (const codigo of [
      ...["&#0;", "&#1;", "&#127;", "&#x9d;", "&#xD800;", "&#xFDD0;", "&#xE000;", "&#xFFFD;", "&#x110000;"],
      ...["%EF%BF%BD", "%FF", "%00", "%7F", "%C0%80", "%ED%A0%80", "%EE%80%80", "%25EF%25BF%25BD"],
    ]) {
      expect(semNumero(`c${codigo}pf:abcdefab`), codigo).toBe(CPF_PUBLICO);
      expect(semNumero(`https://example.org/c${codigo}pf:abcdefab`), codigo).toBe(
        `https://example.org/${CPF_PUBLICO}`,
      );
      expect(semNumero(`cpf:abcd${codigo.repeat(5)}efab`), codigo).toBe(CPF_PUBLICO);
    }
  });
});

describe("o custo da leitura", () => {
  it("cresce com o tamanho do texto, e não com o quadrado dele", { timeout: 60000 }, () => {
    for (const texto of [
      "1 ".repeat(150000),
      "1\u00a0".repeat(100000),
      `1${"a  ".repeat(100000)}`,
      "1<!--".repeat(60000),
      `1${"<!--".repeat(150000)}-->`,
      "1<a".repeat(80000),
      `1${"<!>".repeat(80000)}x`,
      `1${"<b>".repeat(80000)}`,
      "<cpf:".repeat(50000),
      "&lt;cpf:".repeat(15000),
      "1&abcdefghij".repeat(20000),
      `1${"[CPF".repeat(60000)}`,
      // O que se abre: muitos códigos lado a lado, um dentro do outro, e entidade que não se abre.
      "1%2E".repeat(40000),
      `1${"%25".repeat(40000)}2E`,
      `1%${"25".repeat(20000)}2E`,
      `1${"%EF%BB%BF".repeat(15000)}`,
      `1${"&amp;".repeat(30000)}#46;`,
      "1&naoexiste;".repeat(10000),
      // O pseudônimo que quase é: o prefixo sem fim, e o miolo comprido com uma letra no fim.
      "c-p-f-:".repeat(20000),
      "<---c".repeat(30000),
      `cpf:${"a".repeat(150000)}x`,
      `cpf:${"a-/".repeat(50000)}x`,
      `cpf:${"<b>".repeat(30000)}`,
      `${"<cpf:<!--".repeat(15000)}-->${"x".repeat(100000)}`,
      `${"c<!--".repeat(15000)}-->${"pf:".repeat(15000)}`,
      `1${"<cpf:abc".repeat(12000)}>`,
      "\ufffd".repeat(100000),
    ]) {
      const antes = performance.now();
      expect(semNumero(texto).length).toBeGreaterThan(0);
      // Com a leitura quadrática, a primeira cadeia levava dez segundos. Linear, nenhuma leva um.
      expect(performance.now() - antes, texto.slice(0, 24)).toBeLessThan(5000);
    }
  });
});
