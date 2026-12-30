import { describe, expect, it } from "vitest";
import politica from "@/test/politica-de-senha.casos.json";
import { recusaDaSenha, reduzir } from "./senha";

interface Caso {
  id: string;
  entrada: string;
  usuario?: string;
  nome?: string;
  temporaria?: string;
  atual?: string;
  reduzida: string | null;
  uteis: number | null;
  codigo: string | null;
}
const casos = politica.casos as Caso[];

describe("a política de senha, nos casos que a API também confere", () => {
  it.each(casos.map((caso) => [caso.id, caso] as const))("%s", (_id, caso) => {
    const { usuario = politica.padrao.usuario, nome = politica.padrao.nome, temporaria, atual } = caso;
    // A senha comum só a API reconhece.
    const daTela = caso.codigo === "senha_comum" ? null : caso.codigo;
    expect(recusaDaSenha(caso.entrada, { usuario, nome, temporaria, atual })).toBe(daTela);
    if (caso.reduzida === null) return;
    expect(reduzir(caso.entrada)).toBe(caso.reduzida);
    expect([...reduzir(caso.entrada)]).toHaveLength(caso.uteis!);
  });

  it("a senha de antes que só tem espaço ou separador não está contida na nova", () => {
    const conta = politica.padrao;
    for (const antes of ["", " ", "...", "\u200b"]) {
      expect(recusaDaSenha("gato azul no telhado velho", { ...conta, temporaria: antes })).toBeNull();
      expect(recusaDaSenha("gato azul no telhado velho", { ...conta, atual: antes })).toBeNull();
    }
  });
});
