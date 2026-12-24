import { describe, expect, it } from "vitest";
import { TOKEN_COMPARTILHADO } from "../../mocks/dados.ts";
import { compartilhadoDe } from "@/server/compartilhado";
import { handlers, servidor } from "@/test/servidor";

const ler = (token: string) => fetch(`/api/v1/compartilhados/${token}`);
const OUTRO_TOKEN = TOKEN_COMPARTILHADO.replace("001", "002");

describe("o mock do link público segue a API (#59)", () => {
  it("abre sem sessão, com os cabeçalhos da API; as outras rotas continuam pedindo login", async () => {
    servidor.use(...handlers("cookie"));
    const resposta = await ler(TOKEN_COMPARTILHADO);
    expect(resposta.status).toBe(200);
    expect(resposta.headers.get("cache-control")).toBe("no-store");
    expect(resposta.headers.get("x-robots-tag")).toBe("noindex, nofollow");
    expect(resposta.headers.get("content-type")).toBe("application/json");
    expect((await fetch("/api/v1/conversas")).status).toBe(401);
  });

  it("traz só os campos do contrato público, sem nada interno", async () => {
    const conversa = await (await ler(TOKEN_COMPARTILHADO)).json();
    expect(Object.keys(conversa).sort()).toEqual(["compartilhado_em", "mensagens", "titulo"]);
    for (const mensagem of conversa.mensagens) {
      expect(Object.keys(mensagem).sort()).toEqual([
        "citacoes",
        "conteudo",
        "criada_em",
        "papel",
        "resumida",
      ]);
      for (const citacao of mensagem.citacoes) {
        expect(Object.keys(citacao).sort()).toEqual(["label", "ref", "status", "texto"]);
      }
    }
    // A leitura do web aceita o retrato inteiro, sem tirar nem trocar nada.
    expect(compartilhadoDe(conversa)).toEqual(conversa);
  });

  it("a pergunta sai resumida e o nome do titular sai como [nome], como na API", async () => {
    const { mensagens } = await (await ler(TOKEN_COMPARTILHADO)).json();
    const perguntas = mensagens.filter((m: { papel: string }) => m.papel === "user");
    expect(perguntas.map((m: { conteudo: string; resumida: boolean }) => [m.conteudo, m.resumida])).toEqual([
      ["Pergunta sobre dossiês, mais, complexos", true],
      ["Pergunta sobre tipos, ativo, contribuintes", true],
    ]);
    const texto = JSON.stringify(mensagens);
    expect(texto).toContain("CT-004 ([nome] [nome] (sintético))");
    expect(texto).toContain("| [nome] [nome] (sintética) |");
    expect(texto).not.toMatch(/Duarte|Barros|Almeida|Castro|<cpf:/);
    // O que não é nome continua: os códigos, os valores e o status de cada fonte.
    expect(texto).toContain("R$ 11.215.400,00");
    expect(texto).toContain(
      '"ref":"TipoItem:TI-CRIPTOATIVO","label":"TipoItem","texto":null,"status":"proposto"',
    );
  });

  it("token desconhecido ou fora do formato: o mesmo 404, com ou sem sessão", async () => {
    servidor.use(...handlers("cookie"));
    const corpos = [];
    for (const token of [OUTRO_TOKEN, "abc", `${TOKEN_COMPARTILHADO}A`, `${TOKEN_COMPARTILHADO.slice(1)}.`]) {
      const resposta = await ler(token);
      expect(resposta.status).toBe(404);
      expect(resposta.headers.get("cache-control")).toBeNull();
      corpos.push(await resposta.text());
    }
    expect(new Set(corpos).size).toBe(1);
    expect(JSON.parse(corpos[0] ?? "")).toMatchObject({
      error: { code: "compartilhamento_nao_encontrado", message: "Link não encontrado." },
    });
  });
});
