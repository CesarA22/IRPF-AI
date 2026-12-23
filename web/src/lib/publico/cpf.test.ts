import { describe, expect, it } from "vitest";
import { CPF_PUBLICO, faixasDeCpf, semCpf } from "./cpf";

const CPF = "529.982.247-25";

describe("semCpf: o que não pode aparecer em uma página pública", () => {
  it("o texto sem CPF volta o mesmo, caractere por caractere", () => {
    for (const texto of [
      "",
      "1o: CT-004 ([nome] [nome] (sintético)), com score ponderado igual a 5,0000.",
      "R$ 11.215.400,00 em “Conta bancária” — ½ do total; ﬁm.",
      "Protocolo 529.982.247-26 e hash 9f2c9f2c9f2c9f2c9f2c9f2c9f2c9f2c.",
    ]) {
      expect(semCpf(texto)).toBe(texto);
      expect(faixasDeCpf(texto)).toEqual([]);
    }
  });

  it("troca só o CPF, e deixa o resto do texto como veio", () => {
    expect(semCpf(`Informe de ${CPF}, ½ do total — “ok”.`)).toBe(
      `Informe de ${CPF_PUBLICO}, ½ do total — “ok”.`,
    );
    expect(semCpf(`${CPF} e 52998224725`)).toBe(`${CPF_PUBLICO} e ${CPF_PUBLICO}`);
  });

  it.each([
    ["algarismos de largura inteira", "\uff15\uff12\uff19.982.247-25"],
    [
      "tudo em largura inteira, sem nenhum caractere ASCII",
      "\uff15\uff12\uff19\uff0e\uff19\uff18\uff12\uff0e\uff12\uff14\uff17\uff0d\uff12\uff15",
    ],
    ["algarismos arábico-índicos", "\u0665\u0662\u0669.982.247-25"],
    ["espaço de largura zero", "529\u200b.982.247-25"],
    ["hífen invisível", "529.982.247-\u00ad25"],
    ["marca combinante", "5\u030129.982.247-25"],
    ["travessão", "529.982.247\u201425"],
    ["espaço que não quebra", "529\u00a0982\u00a0247\u00a025"],
    ["tabulação no lugar do espaço", "529\t982\t247\t25"],
    ["marca de ordem de bytes", "529.\ufeff982.247-25"],
    ["caractere de controle", "529\u0001.982.247\u009f-25"],
    ["preenchimento coreano, que ocupa lugar e não mostra nada", "529\u3164982\u3164247\u316425"],
    ["braille vazio", "529\u2800982\u2800247\u280025"],
  ])("acha o CPF escrito com %s", (_caso, escrito) => {
    expect(semCpf(`antes ${escrito} depois`)).toBe(`antes ${CPF_PUBLICO} depois`);
  });

  it("quebra de linha e tabulação continuam valendo como espaço, e não somem", () => {
    // Um separador por grupo, como na API: ponto e quebra de linha são dois, e isto não é um CPF.
    for (const texto of ["parcela 529.\n982.247-25", "parcela 529.\t982.247-25"]) {
      expect(semCpf(texto)).toBe(texto);
    }
  });

  it("troca o pseudônimo do CPF, com ou sem os delimitadores", () => {
    const hex = "9f2c".repeat(16);
    expect(semCpf(`Titular <cpf:${hex}> do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semCpf(`Titular <cpf:oculto> do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semCpf(`Titular cpf:${hex} do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    // No markdown os delimitadores podem vir como entidade: saem junto, e não sobra "<[CPF]>".
    expect(semCpf(`Titular &lt;cpf:${hex}&gt; do dossiê`)).toBe(`Titular ${CPF_PUBLICO} do dossiê`);
    expect(semCpf(`| CT-001 | \\<cpf:${hex}\\> |`)).toBe(`| CT-001 | \\${CPF_PUBLICO} |`);
    // A sigla em uma frase comum não é pseudônimo.
    expect(semCpf("Informe o cpf: ele é obrigatório.")).toBe("Informe o cpf: ele é obrigatório.");
  });

  it("as faixas apontam para o texto original, mesmo quando a normalização muda o tamanho", () => {
    const texto = `ﬁcha ㈱ ${CPF} fim`;
    const [faixa] = faixasDeCpf(texto);
    expect(faixa && texto.slice(faixa[0], faixa[1])).toBe(CPF);
  });
});
