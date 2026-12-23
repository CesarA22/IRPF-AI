import { describe, expect, it } from "vitest";
import {
  CNPJ_PUBLICO,
  comRotulos,
  CPF_PUBLICO,
  emBranco,
  faixasDeNumero,
  NUMERO_PUBLICO,
  semNumero,
  temNumero,
} from "./numeros";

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
      "Contato pelo (11) 98765-4321.",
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
  ])("liga os algarismos separados por %s", (_caso, separador) => {
    const escrito = ["529", "982", "247", "25"].join(separador);
    expect(semNumero(`antes ${escrito} depois`)).toBe(`antes ${CPF_PUBLICO} depois`);
  });

  it("mais de três separadores seguidos, ou outro caractere, cortam a sequência", () => {
    for (const texto of [
      "1234567 ---- 8901",
      "1234567----8901",
      "1234567 -- 8901",
      "1234567. - .8901",
      "1234567 . - . 8901",
      "1234567, 8901",
      "1234567,8901",
      "1234567: 8901",
      "1234567 e 8901",
      "1234567 | 8901",
      "1234567 (8901)",
      "1234567+8901",
    ]) {
      expect(semNumero(texto)).toBe(texto);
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

  it("no markdown ainda não interpretado, a quebra de linha separa: pode ser outro bloco", () => {
    const lista = "- 2024\n- 2025\n- 2026";
    expect(semNumero(lista, { corrido: false })).toBe(lista);
    expect(semNumero(lista)).toBe(`- ${NUMERO_PUBLICO}`);
    const partido = "parcela 529.982.\n247-25";
    expect(semNumero(partido, { corrido: false })).toBe(partido);
    expect(semNumero(partido)).toBe(`parcela ${CPF_PUBLICO}`);
    // Na mesma linha, o markdown cru é lido como qualquer texto.
    expect(semNumero(`a  529  982  247  25\nb`, { corrido: false })).toBe(`a  ${CPF_PUBLICO}\nb`);
    for (const quebra of ["\r", "\r\n", "\u2028", "\u2029", "\v", "\f"]) {
      const texto = `1234567${quebra}8901`;
      expect(semNumero(texto, { corrido: false }), JSON.stringify(quebra)).toBe(texto);
    }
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
    // A sigla em uma frase comum não é pseudônimo.
    expect(semNumero("Informe o cpf: ele é obrigatório.")).toBe("Informe o cpf: ele é obrigatório.");
  });

  it("pseudônimo e número no mesmo lugar saem como um trecho só", () => {
    expect(semNumero("Titular cpf:12345678901234 5678 do dossiê")).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semNumero("Titular <cpf:12345678901234567890> do dossiê")).toBe(
      `Titular ${CPF_PUBLICO} do dossiê`,
    );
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
