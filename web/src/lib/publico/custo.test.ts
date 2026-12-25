import { describe, expect, it, vi } from "vitest";

/**
 * O custo da máscara depois de o código esquentar, em texto comum.
 *
 * O V8 pode adiar uma conta feita antes de um laço para dentro dele, quando o resultado só serve a um
 * ramo que quase nunca roda. Foi assim que a procura do fim de comentário passou a percorrer o texto
 * inteiro a cada caractere: 60 mil caracteres em 5 s, e não em 25 ms. Com o código frio, ou no meio dos
 * outros testes da máscara, o efeito pode não aparecer. Por isso este arquivo é separado (cada um roda em
 * um processo novo), e cada caso carrega o módulo de novo, com a otimização do zero.
 */
const FRASE = "O dossiê SINT-CT-006 tem 12 ativos e 3 passivos em 2025. ";
const CODIGO = "SINT-CT-006 ";
const PALAVRAS = "o titular informou a renda e o banco confirmou depois ";
const MARCAS = "valor <b>12</b>, a&nbsp;b, 27%2C5 e <!-- nota --> ";

const comTamanho = (parte: string, tamanho: number) => parte.repeat(Math.ceil(tamanho / parte.length));

/** Com este tamanho, o custo normal fica longe do limite, e o que cresce com o quadrado passa muito dele. */
const TAMANHO = 240_000;
const LIMITE_MS = 2_000;

describe("o custo da máscara com o código quente", () => {
  it.each([
    ["frases", [FRASE]],
    ["códigos", [CODIGO]],
    ["palavras sem algarismo", [PALAVRAS]],
    ["texto com marcas e depois frases", [MARCAS, FRASE]],
  ])(
    "continua linear em texto comum, depois de aquecer com %s",
    { timeout: 120_000 },
    async (_caso, partes) => {
      vi.resetModules();
      const { semNumero } = await import("./numeros");
      // A primeira chamada tem o que trocar. Sem ela, o efeito some em parte dos processos.
      expect(semNumero("aquecimento 529.982.247-25 cpf:abcdabcd")).toBe("aquecimento [número]");
      for (const tamanho of [7_000, 14_000, 28_000, 57_000]) {
        for (const parte of partes) semNumero(comTamanho(parte, tamanho));
      }

      for (const parte of [CODIGO, FRASE, PALAVRAS]) {
        const texto = comTamanho(parte, TAMANHO);
        let tempo = Infinity;
        // Uma pausa da máquina não é custo: acima do limite, mede mais uma vez.
        for (let vez = 0; vez < 2 && tempo >= LIMITE_MS; vez += 1) {
          const comeco = performance.now();
          expect(semNumero(texto) === texto).toBe(true);
          tempo = performance.now() - comeco;
        }
        expect(tempo, parte).toBeLessThan(LIMITE_MS);
      }
    },
  );
});
