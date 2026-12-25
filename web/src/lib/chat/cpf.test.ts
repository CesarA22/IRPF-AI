import { describe, expect, it } from "vitest";
import { CPF_PUBLICO } from "@/lib/publico/numeros";
import { CPF_NA_TELA, CPF_OCULTO, ocultarCpfs, textoLegivel, trocarCpfs } from "./cpf";

/** CPFs sintéticos, com dígito verificador válido: os mesmos dos testes da API. */
const CPF = "529.982.247-25";
const OUTRO_CPF = "111.444.777-35";
const SO_DIGITOS = CPF.replace(/\D/g, "");

/** O mesmo número com cada algarismo escrito a partir de outro zero (U+0660 é o zero arábico-índico). */
const naEscrita = (texto: string, zero: number) =>
  texto.replace(/[0-9]/g, (d) => String.fromCodePoint(zero + Number(d)));

describe("ocultarCpfs", () => {
  it("troca o CPF válido pela marca e deixa o resto da frase", () => {
    expect(ocultarCpfs(`Pendências do CPF ${CPF}, por favor.`)).toBe(
      `Pendências do CPF ${CPF_OCULTO}, por favor.`,
    );
  });

  it("oculta o CPF em qualquer grafia", () => {
    const grafias = {
      "só dígitos": SO_DIGITOS,
      "com espaços": "529 982 247 25",
      "largura total": naEscrita(CPF, 0xff10),
      "arábico-índico": naEscrita(CPF, 0x0660),
      devanágari: naEscrita(CPF, 0x0966),
      "só o primeiro algarismo em arábico-índico": `\u0665${CPF.slice(1)}`,
      "só o último algarismo em devanágari": `${CPF.slice(0, -1)}\u096b`,
      // Dígitos que não são decimais e que o NFKC não troca: dingbat ❺ e etíope ፭ valem 5.
      "primeiro algarismo em dingbat": `\u277a${CPF.slice(1)}`,
      "primeiro algarismo em etíope": `\u136d${CPF.slice(1)}`,
    };
    for (const [nome, grafia] of Object.entries(grafias)) {
      expect(ocultarCpfs(`CPF ${grafia}.`), nome).toBe(`CPF ${CPF_OCULTO}.`);
    }
  });

  it("oculta cada CPF de uma frase com mais de um", () => {
    expect(ocultarCpfs(`${CPF} e ${OUTRO_CPF}`)).toBe(`${CPF_OCULTO} e ${CPF_OCULTO}`);
  });

  it("número com dígito verificador errado não é CPF e fica como veio", () => {
    expect(ocultarCpfs("Protocolo 529.982.247-26.")).toBe("Protocolo 529.982.247-26.");
    expect(ocultarCpfs("111.111.111-11")).toBe("111.111.111-11");
  });

  it("onze dígitos dentro de um número maior não são CPF", () => {
    expect(ocultarCpfs(`9${SO_DIGITOS}`)).toBe(`9${SO_DIGITOS}`);
    expect(ocultarCpfs(`${SO_DIGITOS}0`)).toBe(`${SO_DIGITOS}0`);
  });

  it("não mexe no token que a API já pôs nem em um hash hexadecimal longo", () => {
    const token = `<cpf:${"ab12".repeat(16)}>`;
    const hash = `${SO_DIGITOS}${"a".repeat(21)}`;
    expect(ocultarCpfs(`De ${token} e ${hash}.`)).toBe(`De ${token} e ${hash}.`);
  });

  it("texto sem CPF sai igual", () => {
    expect(ocultarCpfs("Quais tipos de ativo existem?")).toBe("Quais tipos de ativo existem?");
    expect(ocultarCpfs("Rendimento de R$ 12.345,67 em 2026.")).toBe("Rendimento de R$ 12.345,67 em 2026.");
  });
});

describe("textoLegivel", () => {
  const TOKEN = `<cpf:${"ab12".repeat(16)}>`;

  it("mostra [CPF] no lugar do token da API e do provisório do navegador", () => {
    expect(textoLegivel(`Pendências do CPF ${TOKEN}?`)).toBe("Pendências do CPF [CPF]?");
    expect(textoLegivel(ocultarCpfs(`Pendências do CPF ${CPF}?`))).toBe("Pendências do CPF [CPF]?");
  });

  it("troca cada token de um texto com mais de um, até colados", () => {
    expect(textoLegivel(`De ${TOKEN} para ${CPF_OCULTO}, e ${TOKEN}${TOKEN}.`)).toBe(
      "De [CPF] para [CPF], e [CPF][CPF].",
    );
  });

  it("o que não é token sai igual", () => {
    const textos = [
      "Quais tipos de ativo existem?",
      "a < b e b > c",
      "<cpf:>",
      "cpf: não informado",
      "[CPF]",
    ];
    expect(textos.map(textoLegivel)).toEqual(textos);
  });

  it("é o mesmo texto do link público", () => {
    expect(CPF_NA_TELA).toBe(CPF_PUBLICO);
  });
});

describe("trocarCpfs", () => {
  it("entrega ao substituto os onze dígitos do CPF, em ASCII, qualquer que seja a grafia", () => {
    const vistos: string[] = [];
    const guardar = (digitos: string) => (vistos.push(digitos), "#");
    expect(trocarCpfs(`${CPF}, ${naEscrita(CPF, 0x0660)} e ${OUTRO_CPF}`, guardar)).toBe("#, # e #");
    expect(vistos).toEqual([SO_DIGITOS, SO_DIGITOS, "11144477735"]);
  });
});
