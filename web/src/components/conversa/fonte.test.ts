import { describe, expect, it } from "vitest";
import type { Citacao } from "@/lib/api/tipos";
import { descreverFonte } from "./fonte";

const citacao = (parcial: Partial<Citacao> & Pick<Citacao, "ref" | "label">): Citacao => ({
  status: null,
  origem: null,
  texto: null,
  props: {},
  ...parcial,
});

describe("descreverFonte", () => {
  it("nó com nome: o nome é o título e a chave da ref vem embaixo", () => {
    const fonte = descreverFonte(
      citacao({
        ref: "TipoItem:TI-IMOVEL",
        label: "TipoItem",
        props: { codigo: "TI-IMOVEL", nome: "Imóvel", natureza: "ativo" },
      }),
    );
    expect(fonte).toMatchObject({ titulo: "Imóvel", chave: "TI-IMOVEL", mono: false });
    // Nome e código já estão no título e na chave: não se repetem.
    expect(fonte.propriedades).toEqual([
      { nome: "natureza", rotulo: "natureza", valor: "ativo", prosa: false },
    ]);
  });

  it("a descrição que a API manda nas propriedades vira o texto da fonte", () => {
    const fonte = descreverFonte(
      citacao({
        ref: "TipoItem:TI-IMOVEL",
        label: "TipoItem",
        props: {
          nome: "Imóvel",
          descricao: "Imóvel residencial, comercial, terreno ou imóvel em construção.",
        },
      }),
    );
    expect(fonte.descricao).toBe("Imóvel residencial, comercial, terreno ou imóvel em construção.");
    expect(fonte.propriedades).toEqual([]);
  });

  it("mostra [CPF] no lugar do pseudônimo, no nome, no texto e nas propriedades", () => {
    const token = `<cpf:${"ab12".repeat(16)}>`;
    const fonte = descreverFonte(
      citacao({
        ref: "ItemPatrimonial:it-1",
        label: "ItemPatrimonial",
        texto: `Conta conjunta com ${token}.`,
        props: { nome: `Conta de ${token}`, identificador: token },
      }),
    );
    expect(fonte).toMatchObject({ titulo: "Conta de [CPF]", descricao: "Conta conjunta com [CPF]." });
    expect(fonte.propriedades.map((p) => p.valor)).toEqual(["[CPF]"]);
  });

  it("com trecho da fonte, o trecho é o texto e a descrição segue como propriedade", () => {
    const fonte = descreverFonte(
      citacao({
        ref: "Trecho:T-1",
        label: "Trecho",
        texto: "Texto do dispositivo citado.",
        props: { descricao: "Resumo curto do trecho" },
      }),
    );
    expect(fonte.descricao).toBe("Texto do dispositivo citado.");
    expect(fonte.propriedades).toEqual([
      { nome: "descricao", rotulo: "descrição", valor: "Resumo curto do trecho", prosa: true },
    ]);
  });

  it("trecho que a API repete nas propriedades aparece uma vez só", () => {
    // O resolvedor de Dispositivo entrega o mesmo conteúdo em `texto` e em `props.texto`.
    const fonte = descreverFonte(
      citacao({
        ref: "Dispositivo:D-1",
        label: "Dispositivo",
        texto: "Texto do dispositivo citado.",
        props: { texto: "Texto do dispositivo citado.", artigo: "8" },
      }),
    );
    expect(fonte.descricao).toBe("Texto do dispositivo citado.");
    expect(fonte.propriedades.map((p) => p.nome)).toEqual(["artigo"]);
  });

  it("um `props.texto` diferente do trecho continua visível", () => {
    const fonte = descreverFonte(
      citacao({
        ref: "Dispositivo:D-1",
        label: "Dispositivo",
        texto: "Trecho citado.",
        props: { texto: "Texto integral, mais longo que o trecho." },
      }),
    );
    expect(fonte.propriedades.map((p) => [p.nome, p.valor])).toEqual([
      ["texto", "Texto integral, mais longo que o trecho."],
    ]);
  });

  it("consulta ao grafo: a ferramenta é o título, em mono, e o cálculo é prosa", () => {
    const fonte = descreverFonte(
      citacao({
        ref: "Consulta:1",
        label: "Consulta",
        props: {
          ferramenta: "tipos_de_ativo_e_contribuintes",
          linhas: 7,
          derivacao: "itens e dossiês distintos contados em código",
        },
      }),
    );
    expect(fonte).toMatchObject({ titulo: "tipos_de_ativo_e_contribuintes", chave: null, mono: true });
    expect(fonte.propriedades).toEqual([
      { nome: "linhas", rotulo: "linhas", valor: "7", prosa: false },
      {
        nome: "derivacao",
        rotulo: "cálculo",
        valor: "itens e dossiês distintos contados em código",
        prosa: true,
      },
    ]);
  });

  it("propriedades conhecidas ganham nome em português; as outras perdem só o sublinhado", () => {
    const fonte = descreverFonte(
      citacao({
        ref: "Dossie:SINT-CT-001",
        label: "Dossie",
        props: {
          id: "SINT-CT-001",
          exercicio: 2027,
          ano_calendario: 2026,
          pais: "BR",
          tipo_codigo: "TI-IMOVEL",
          campo_novo: "x",
        },
      }),
    );
    expect(fonte).toMatchObject({ titulo: "SINT-CT-001", chave: null, mono: true });
    expect(fonte.propriedades.map((p) => [p.rotulo, p.valor])).toEqual([
      ["exercício", "2027"],
      ["ano-calendário", "2026"],
      ["país", "BR"],
      ["tipo", "TI-IMOVEL"],
      ["campo novo", "x"],
    ]);
  });

  it("ignora valor nulo, lista e objeto, e mostra no máximo cinco propriedades", () => {
    const fonte = descreverFonte(
      citacao({
        ref: "ItemPatrimonial:IP-1",
        label: "ItemPatrimonial",
        props: { a: null, b: [1, 2], c: { d: 1 }, p1: 1, p2: 2, p3: 3, p4: 4, p5: 5, p6: 6 },
      }),
    );
    expect(fonte.propriedades.map((p) => p.nome)).toEqual(["p1", "p2", "p3", "p4", "p5"]);
  });
});
