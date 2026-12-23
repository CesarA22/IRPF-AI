// @vitest-environment node
import { describe, expect, it } from "vitest";
import { criarPseudonimizador } from "../../mocks/pseudonimo.ts";

/** CPFs sintéticos, com dígito verificador válido: os mesmos dos testes da API. */
const CPF = "529.982.247-25";
const OUTRO_CPF = "111.444.777-35";
const TOKEN = /^<cpf:[0-9a-f]{64}>$/;

/** O mesmo número com cada algarismo escrito a partir de outro zero (U+0660 é o zero arábico-índico). */
const naEscrita = (texto: string, zero: number) =>
  texto.replace(/[0-9]/g, (d) => String.fromCodePoint(zero + Number(d)));

describe("pseudonimização do mock, como a da API", () => {
  it("troca o CPF válido por um token e deixa o resto da frase", () => {
    const pseudonimizar = criarPseudonimizador();
    const saida = pseudonimizar(`Pendências do CPF ${CPF}, por favor.`);
    expect(saida).toMatch(/^Pendências do CPF <cpf:[0-9a-f]{64}>, por favor\.$/);
  });

  it("o mesmo CPF dá o mesmo token em qualquer grafia", () => {
    const pseudonimizar = criarPseudonimizador();
    const token = pseudonimizar(CPF);
    expect(token).toMatch(TOKEN);
    const grafias = {
      "só dígitos": CPF.replace(/\D/g, ""),
      "com espaços": "529 982 247 25",
      "largura total": naEscrita(CPF, 0xff10),
      "arábico-índico": naEscrita(CPF, 0x0660),
      "arábico-índico estendido": naEscrita(CPF, 0x06f0),
      devanágari: naEscrita(CPF, 0x0966),
      "só o primeiro algarismo em arábico-índico": `\u0665${CPF.slice(1)}`,
      "só o último algarismo em devanágari": `${CPF.slice(0, -1)}\u096b`,
      // Dígitos que não são decimais e que o NFKC não troca: dingbat ❺ e etíope ፭ valem 5.
      "primeiro algarismo em dingbat": `\u277a${CPF.slice(1)}`,
      "primeiro algarismo em etíope": `\u136d${CPF.slice(1)}`,
    };
    for (const [nome, grafia] of Object.entries(grafias)) {
      expect(pseudonimizar(grafia), nome).toBe(token);
    }
  });

  it("CPFs diferentes dão tokens diferentes, e instâncias diferentes não combinam", () => {
    const pseudonimizar = criarPseudonimizador();
    expect(pseudonimizar(OUTRO_CPF)).toMatch(TOKEN);
    expect(pseudonimizar(OUTRO_CPF)).not.toBe(pseudonimizar(CPF));
    expect(criarPseudonimizador()(CPF)).not.toBe(pseudonimizar(CPF));
  });

  it("número com dígito verificador errado e sequência repetida não são CPF", () => {
    const pseudonimizar = criarPseudonimizador();
    expect(pseudonimizar("Protocolo 529.982.247-26")).toBe("Protocolo 529.982.247-26");
    expect(pseudonimizar("111.111.111-11")).toBe("111.111.111-11");
    expect(pseudonimizar("Exercício 2027, 14 seções")).toBe("Exercício 2027, 14 seções");
  });

  it("aplicar de novo não muda nada: o token e os hashes longos ficam como estão", () => {
    const pseudonimizar = criarPseudonimizador();
    const uma = pseudonimizar(`CPF ${CPF} e id a1f0c3d2e4b5a6978877f6e5d4c3b2a1`);
    expect(pseudonimizar(uma)).toBe(uma);
    expect(uma).toContain("a1f0c3d2e4b5a6978877f6e5d4c3b2a1");
  });

  it("texto sem dígito de outra escrita só passa pela normalização de compatibilidade", () => {
    const pseudonimizar = criarPseudonimizador();
    expect(pseudonimizar("Declaração de ajuste anual")).toBe("Declaração de ajuste anual");
    expect(pseudonimizar("m² e nº")).toBe("m2 e no");
  });
});
