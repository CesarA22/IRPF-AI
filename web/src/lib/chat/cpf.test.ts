import { describe, expect, it } from "vitest";
import { CPF_PUBLICO } from "@/lib/publico/numeros";
import {
  CPF_NA_TELA,
  CPF_OCULTO,
  ocultarCpfs,
  textoLegivel,
  tituloLegivel,
  trocarCpfs,
  trocarSoOsCpfs,
} from "./cpf";

/** CPFs sintéticos, com dígito verificador válido: os mesmos dos testes da API. */
const CPF = "529.982.247-25";
const OUTRO_CPF = "111.444.777-35";
const SO_DIGITOS = CPF.replace(/\D/g, "");

/** O mesmo número com cada algarismo escrito a partir de outro zero (U+0660 é o zero arábico-índico). */
const naEscrita = (texto: string, zero: number) =>
  texto.replace(/[0-9]/g, (d) => String.fromCodePoint(zero + Number(d)));

const GRAFIAS = Object.entries({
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
});

describe("ocultarCpfs", () => {
  it("troca o CPF válido pela marca e deixa o resto da frase", () => {
    expect(ocultarCpfs(`Pendências do CPF ${CPF}, por favor.`)).toBe(
      `Pendências do CPF ${CPF_OCULTO}, por favor.`,
    );
  });

  it.each(GRAFIAS)("oculta o CPF em qualquer grafia: %s", (_, grafia) => {
    expect(ocultarCpfs(`CPF ${grafia}.`)).toBe(`CPF ${CPF_OCULTO}.`);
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
    expect(ocultarCpfs(`De ${token} e ${CPF}.`)).toBe(`De ${token} e ${CPF_OCULTO}.`);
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

describe("trocarSoOsCpfs", () => {
  const trocar = (texto: string) => trocarSoOsCpfs(texto, () => "#");

  it.each(GRAFIAS)("troca o CPF em qualquer grafia, e o resto sai como veio: %s", (_, grafia) => {
    const [antes, depois] = ["Nº 1º, § 2º: m², ½, Ⅻ, ﬁ, e\u0301, ７ e 😀 ", " (１/３ de m³)"];
    expect(trocar(`${antes}${grafia}${depois}`)).toBe(`${antes}#${depois}`);
  });

  it("troca cada CPF, até encostado em letra ou em outro", () => {
    expect(trocar(`doc${SO_DIGITOS}, ${CPF} e ${OUTRO_CPF}x²`)).toBe("doc#, # e #x²");
  });

  it("do caractere que um CPF divide com o texto, sai o que não é do CPF", () => {
    // Em um caractere só, ⒌ é "5." e ⅕ é "1", a barra da fração e "5".
    expect(trocar("529.982.247-2⒌ 1º")).toBe("#. 1º");
    expect(trocar("nº ⅕29.982.247-25")).toBe("nº 1⁄#");
    // Este não é dividido: só está encostado.
    expect(trocar("⑴529.982.247-25⑵")).toBe("⑴#⑵");
  });

  it("troca o que vem depois do protegido, no lugar certo", () => {
    const token = `<cpf:${"ab12".repeat(16)}>`;
    expect(trocar(`1º ${token} e ${CPF}, nº 2`)).toBe(`1º ${token} e #, nº 2`);
    expect(trocar(`${token}${CPF}${token}${OUTRO_CPF} m²`)).toBe(`${token}#${token}# m²`);
  });

  it("não mexe no que não é CPF nem no que é protegido", () => {
    const token = `<cpf:${"ab12".repeat(16)}>`;
    const iguais = [
      "",
      "Protocolo 529.982.247-26, 1º",
      `9${SO_DIGITOS} m²`,
      `${token}º`,
      `${SO_DIGITOS}${"a".repeat(21)} 1º`,
    ];
    expect(iguais.map(trocar)).toEqual(iguais);
  });

  it("o acento solto muda a fronteira do hash, e o resto sai como veio", () => {
    const letras = "a".repeat(21);
    expect(trocar(`Dossiê 1º ${SO_DIGITOS}${letras}\u0301, m²`)).toBe(`Dossiê 1º #${letras}\u0301, m²`);
    expect(trocar(`Dossie\u0302 1º ${SO_DIGITOS}${letras}, m²`)).toBe(
      `Dossie\u0302 1º ${SO_DIGITOS}${letras}, m²`,
    );
    expect(trocar(`${CPF}\u0301, 1º`)).toBe("#\u0301, 1º");
    expect(trocar(`1º\n${CPF}\nm²`)).toBe("1º\n#\nm²");
  });

  it("sem o caminho de volta, perde o formato do resto, e só com um CPF no texto", () => {
    // As duas partes da sílaba coreana se juntam em uma, e nenhuma delas é marca da outra.
    expect(trocar(`\u1100\u1161 ${CPF}, 1º`)).toBe("\uac00 #, 1o");
    expect(trocar("\u1100\u1161, 1º")).toBe("\u1100\u1161, 1º");
  });

  it("entrega ao substituto os onze dígitos, em ASCII", () => {
    const vistos: string[] = [];
    trocarSoOsCpfs(`${naEscrita(CPF, 0xff10)} e ${OUTRO_CPF}`, (digitos) => (vistos.push(digitos), ""));
    expect(vistos).toEqual([SO_DIGITOS, "11144477735"]);
  });
});

describe.each([
  ["trocarCpfs", trocarCpfs],
  ["trocarSoOsCpfs", trocarSoOsCpfs],
])("%s acha os mesmos CPFs que a API", (_, trocarCom) => {
  const trocar = (texto: string) => trocarCom(texto, () => "#");
  /** Com os onze dígitos no começo, são 32 caracteres: um hash, se não houver outra letra encostada. */
  const HASH = SO_DIGITOS + "a".repeat(21);

  it("entre os grupos, aceita os caracteres que ela aceita, e só mais o U+FEFF", () => {
    // Tirados dela: os espaços do Python, e o ponto, a barra e o hífen, em qualquer largura.
    const daApi = [
      ...[0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x1f, 0x20, 0x2d, 0x2e, 0x2f, 0x85, 0xa0],
      ...[0x1680, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009],
      ...[0x200a, 0x2024, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000, 0xfe52, 0xfe63, 0xff0d, 0xff0e, 0xff0f],
    ];
    const aceitos = Array.from({ length: 0x10000 }, (_, codigo) => codigo).filter((codigo) => {
      const separador = String.fromCharCode(codigo);
      return trocar(`529${separador}982${separador}247${separador}25`) === "#";
    });
    expect(aceitos).toEqual([...daApi, 0xfeff].sort((a, b) => a - b));
  });

  it.each([
    ["o acento solto", `${HASH}\u0301`],
    ["o acento junto", `${HASH}\u0301`.normalize("NFC")],
    ["o acento solto na maiúscula", `${HASH.toUpperCase()}\u0301`],
    ["i sem ponto antes", `\u0131${HASH}`],
    ["i sem ponto depois", `${HASH}\u0131`],
    ["I com ponto antes", `\u0130${HASH}`],
    ["I com ponto depois", `${HASH}\u0130`],
  ])("não toma por hash o hexadecimal com outra letra encostada: %s", (_, texto) => {
    expect(trocar(texto).normalize("NFC")).toBe(texto.normalize("NFC").replace(SO_DIGITOS, "#"));
  });

  it("não mexe no hash, mesmo com uma marca que não forma letra", () => {
    const iguais = [HASH, `-${HASH}-`, `\u0301${HASH}`, `${HASH}\u0327`, `${HASH}\u20e3`];
    expect(iguais.map(trocar)).toEqual(iguais);
  });
});

describe("tituloLegivel", () => {
  it("mostra [CPF] no lugar do token e do número em claro, e nada mais muda", () => {
    const token = `<cpf:${"ab12".repeat(16)}>`;
    expect(tituloLegivel(`1º ${token}${CPF} e ${CPF_OCULTO}, nº 2`)).toBe("1º [CPF][CPF] e [CPF], nº 2");
    expect(tituloLegivel("Lei 14.754/2023, art. 1º: m²")).toBe("Lei 14.754/2023, art. 1º: m²");
  });
});
