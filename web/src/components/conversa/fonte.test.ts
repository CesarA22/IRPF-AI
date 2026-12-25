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

/** Rótulo e valor de cada propriedade, na ordem do painel. O espaço do `R$ 1,00` não quebra. */
const lista = (fonte: ReturnType<typeof descreverFonte>) =>
  fonte.propriedades.map((p) => [p.rotulo, p.valor.replaceAll("\u00a0", " ")]);

// Os formatos abaixo são os que a API de development devolve para cada tipo de nó.
describe("descreverFonte", () => {
  describe("o título é o nome do nó, e a chave vem embaixo", () => {
    it.each([
      ["TipoItem:TI-IMOVEL", "TipoItem", { codigo: "TI-IMOVEL", nome: "Imóvel" }, "Imóvel", "TI-IMOVEL"],
      ["SecaoDeclaracao:7", "SecaoDeclaracao", { numero: 7, nome: "Exterior" }, "Exterior", "nº 7"],
      [
        "Fonte:rfb:manual-receita-federal",
        "Fonte",
        { id: "rfb:manual-receita-federal", titulo: "Manual da Receita Federal" },
        "Manual da Receita Federal",
        "rfb:manual-receita-federal",
      ],
      [
        "Dispositivo:rfb:preenchimento:manual-mir/resumo#total-do-imposto-pago",
        "Dispositivo",
        {
          id: "rfb:preenchimento:manual-mir/resumo#total-do-imposto-pago",
          referencia: "(-) Total do Imposto Pago",
        },
        "(-) Total do Imposto Pago",
        "rfb:preenchimento:manual-mir/resumo#total-do-imposto-pago",
      ],
      [
        "ItemPatrimonial:SINT-CT-001/apartamento-sp",
        "ItemPatrimonial",
        { id: "SINT-CT-001/apartamento-sp", identificador: "Apartamento residencial em São Paulo/SP" },
        "Apartamento residencial em São Paulo/SP",
        "SINT-CT-001/apartamento-sp",
      ],
      [
        "PessoaJuridica:11222333000181",
        "PessoaJuridica",
        { cnpj: "11222333000181", nome: "Banco Aurora S.A. (sintético)" },
        "Banco Aurora S.A. (sintético)",
        "11.222.333/0001-81",
      ],
      [
        "PessoaJuridica:12ABC34501DE35",
        "PessoaJuridica",
        { cnpj: "12ABC34501DE35", nome: "Aurora Nova S.A. (sintético)" },
        "Aurora Nova S.A. (sintético)",
        "12.ABC.345/01DE-35",
      ],
      [
        "Interpretacao:esc:darf",
        "Interpretacao",
        { id: "esc:darf", referencia: "DARF pago em atraso" },
        "DARF pago em atraso",
        "esc:darf",
      ],
    ])("%s", (ref, label, props, titulo, chave) => {
      const fonte = descreverFonte(citacao({ ref, label, props }));
      expect(fonte).toMatchObject({ titulo, chave, mono: false });
      // O que já está no título e na chave não se repete.
      expect(fonte.propriedades).toEqual([]);
    });

    it("consulta ao grafo: o nome da ferramenta em português, com o original embaixo", () => {
      const consulta = (ferramenta: string | null) =>
        descreverFonte(citacao({ ref: "Consulta:1", label: "Consulta", props: { ferramenta, linhas: 1 } }));
      expect(consulta("base_da_verificacao")).toMatchObject({
        titulo: "Base da verificação",
        chave: "base_da_verificacao",
        mono: false,
      });
      expect(consulta("ferramenta_nova").titulo).toBe("Ferramenta nova");
      expect(consulta(null)).toMatchObject({ titulo: "nº 1", chave: null, mono: true });
    });

    it("nó sem nome próprio: o que ele registra é o título", () => {
      const saldo = descreverFonte(
        citacao({
          ref: "Saldo:SINT-CT-006/acoes-boreal-z/saldo/2026-12-31/declaracao",
          label: "Saldo",
          props: {
            valor: 915400,
            fonte_dado: "declaracao",
            base: "custo",
            id: "SINT-CT-006/acoes-boreal-z/saldo/2026-12-31/declaracao",
            moeda: "BRL",
            data: "2026-12-31",
          },
        }),
      );
      expect(saldo.titulo).toBe("R$\u00a0915.400,00");
      expect(saldo.chave).toBe("SINT-CT-006/acoes-boreal-z/saldo/2026-12-31/declaracao");
      expect(lista(saldo)).toEqual([
        ["data", "31/12/2026"],
        ["base", "custo"],
        ["fonte do dado", "declaração"],
      ]);

      const movimento = descreverFonte(
        citacao({
          ref: "Movimento:SINT-CT-004/mutuo-irmao/movimento/1",
          label: "Movimento",
          props: { data: "2026-02-01", valor: 80000.5, tipo: "emprestimo", moeda: "USD" },
        }),
      );
      expect(movimento.titulo).toBe("Empréstimo");
      expect(lista(movimento)).toEqual([
        ["data", "01/02/2026"],
        ["valor", "US$ 80.000,50"],
      ]);

      const fato = descreverFonte(
        citacao({
          ref: "FatoFiscal:SINT-CT-004/fato/darf-renda-variavel",
          label: "FatoFiscal",
          props: {
            natureza: "imposto_pago_darf",
            data_pagamento: "2026-04-30",
            codigo: "6015",
            fonte_dado: "ecac",
            valor: 4380,
            periodo: "2026-03",
          },
        }),
      );
      expect(fato.titulo).toBe("Imposto pago em DARF");
      expect(lista(fato)).toEqual([
        ["código", "6015"],
        ["período", "03/2026"],
        ["valor", "R$ 4.380,00"],
        ["pagamento", "30/04/2026"],
        ["fonte do dado", "e-CAC"],
      ]);
    });

    it("dinheiro sai com duas casas, como na resposta; quantidade, exata; moeda desconhecida, à parte", () => {
      const saldo = (props: Citacao["props"]) =>
        descreverFonte(citacao({ ref: "Saldo:S-1", label: "Saldo", props }));
      const cripto = saldo({ valor: 1234.5, quantidade: 0.12345678 });
      expect(cripto.titulo).toBe("R$\u00a01.234,50");
      expect(lista(cripto)).toEqual([["quantidade", "0,12345678"]]);
      // O navegador recusa um código de moeda fora do padrão, e a tela não pode cair por isso.
      const estranha = saldo({ valor: 1234.5, moeda: "real" });
      expect(estranha.titulo).toBe("1.234,50");
      expect(lista(estranha)).toEqual([["moeda", "real"]]);
      // Sem o valor, sobra a chave, e a moeda aparece.
      expect(lista(saldo({ valor: null, moeda: "USD" }))).toEqual([["moeda", "USD"]]);
    });

    it("documento: o tipo é o título, e do hash só aparece o começo", () => {
      const hash = "9f".repeat(32);
      const fonte = descreverFonte(
        citacao({
          ref: `Documento:${hash}`,
          label: "Documento",
          props: { hash, tipo_codigo: "TD-ESCRITURA", ano_calendario: 2026 },
        }),
      );
      expect(fonte).toMatchObject({ titulo: "TD-ESCRITURA", chave: "9f9f9f9f9f9f…" });
      expect(lista(fonte)).toEqual([["ano-calendário", "2026"]]);
    });

    it("contribuinte: o rótulo é o título, e do pseudônimo só aparece o começo", () => {
      const id = "ab12".repeat(16);
      const props = { id_pseudonimo: id, rotulo: "Alfa Andrade (sintético)" };
      const com = descreverFonte(citacao({ ref: `PessoaFisica:${id}`, label: "PessoaFisica", props }));
      expect(com).toMatchObject({ titulo: "Alfa Andrade (sintético)", chave: "ab12ab12ab12…" });
      expect(com.propriedades).toEqual([]);
      const sem = descreverFonte(citacao({ ref: `PessoaFisica:${id}`, label: "PessoaFisica" }));
      expect(sem).toMatchObject({ titulo: "ab12ab12ab12…", chave: null, mono: true });
    });

    it("sem nome nenhum, a chave é o título, em mono", () => {
      const fonte = descreverFonte(
        citacao({
          ref: "Dossie:SINT-CT-001",
          label: "Dossie",
          props: { exercicio: 2027, id: "SINT-CT-001", ano_calendario: 2026 },
        }),
      );
      expect(fonte).toMatchObject({ titulo: "SINT-CT-001", chave: null, mono: true });
      expect(lista(fonte)).toEqual([
        ["exercício", "2027"],
        ["ano-calendário", "2026"],
      ]);
    });

    it("tipo de nó que a tela não conhece usa o `nome`, se houver", () => {
      const novo = (props: Citacao["props"]) =>
        descreverFonte(citacao({ ref: "Novo:N-1", label: "Novo", props }));
      expect(novo({ nome: "Nó novo", id: "N-1" })).toMatchObject({ titulo: "Nó novo", chave: "N-1" });
      expect(novo({ id: "N-1" })).toMatchObject({ titulo: "N-1", chave: null });
    });
  });

  describe("o texto da fonte", () => {
    const REGRA = "Imóvel residencial, comercial, terreno ou imóvel em construção.";

    it("é o trecho citado; sem trecho, a descrição ou a explicação que vem nas propriedades", () => {
      const de = (texto: string | null, props: Citacao["props"]) =>
        descreverFonte(citacao({ ref: "Apontamento:A-1", label: "Apontamento", texto, props }));
      expect(de(null, { descricao: REGRA })).toMatchObject({ descricao: REGRA, propriedades: [] });
      expect(de(null, { explicacao: REGRA })).toMatchObject({ descricao: REGRA, propriedades: [] });
      const comTrecho = de("Trecho citado.", { descricao: REGRA });
      expect(comTrecho.descricao).toBe("Trecho citado.");
      expect(lista(comTrecho)).toEqual([["descrição", REGRA]]);
    });

    it("trecho que a API repete nas propriedades aparece uma vez só; o que é diferente continua", () => {
      const de = (texto: string) =>
        descreverFonte(
          citacao({
            ref: "Dispositivo:D-1",
            label: "Dispositivo",
            texto: "Trecho citado.",
            props: { texto },
          }),
        );
      expect(de("Trecho citado.").propriedades).toEqual([]);
      expect(lista(de("Texto integral."))).toEqual([["texto", "Texto integral."]]);
    });
  });

  describe("as propriedades", () => {
    it("saem sempre na mesma ordem, com nome e valor em português", () => {
      const props = {
        situacao: "vigente",
        tipo: "manual_oficial",
        id: "rfb:manual-receita-federal",
        autoridade: 2,
        titulo: "Manual da Receita Federal",
        versao: "IRPF 2026 (exercício 2026, ano-calendário 2025)",
      };
      const ref = "Fonte:rfb:manual-receita-federal";
      const esperado = [
        ["tipo", "manual oficial"],
        ["situação", "vigente"],
        ["precedência", "2 (Receita)"],
        ["versão", "IRPF 2026 (exercício 2026, ano-calendário 2025)"],
      ];
      expect(lista(descreverFonte(citacao({ ref, label: "Fonte", props })))).toEqual(esperado);
      const aoContrario = Object.fromEntries(Object.entries(props).reverse());
      expect(lista(descreverFonte(citacao({ ref, label: "Fonte", props: aoContrario })))).toEqual(esperado);
    });

    it("distingue código, palavra e texto corrido", () => {
      const fonte = descreverFonte(
        citacao({
          ref: "Verificacao:V08",
          label: "Verificacao",
          props: {
            nome: "Informes × fontes pagadoras",
            tipo: "consistencia",
            regra: "CNPJ, rendimento e imposto retido do informe precisam bater.",
            pais: "BR",
            em_escopo: false,
            linhas: 1234,
            derivacao: "contados em código a partir de `usos`",
          },
        }),
      );
      expect(fonte.propriedades.map((p) => [p.rotulo, p.valor, p.forma])).toEqual([
        ["tipo", "consistência", "palavra"],
        ["país", "BR", "codigo"],
        ["em escopo", "não", "palavra"],
        ["linhas", "1.234", "codigo"],
        ["cálculo", "contados em código a partir de usos", "prosa"],
        ["regra", "CNPJ, rendimento e imposto retido do informe precisam bater.", "prosa"],
      ]);
    });

    it("só o campo de vocabulário é traduzido e só o de data vira data; o texto livre sai como veio", () => {
      const item = (props: Citacao["props"]) =>
        descreverFonte(
          citacao({ ref: "ItemPatrimonial:I-1", label: "ItemPatrimonial", origem: "llm", props }),
        );
      const LIVRES = ["llm", "consistencia", "2026-03", "2026-03-31", "conta_corrente", "conta `principal`"];
      for (const livre of LIVRES) {
        const fonte = item({ identificador: livre, periodo: "2026-03", data: "2026-03-31", versao: livre });
        expect(fonte.titulo).toBe(livre);
        expect(lista(fonte)).toEqual([
          ["período", "03/2026"],
          ["data", "31/03/2026"],
          ["origem", "IA"],
          ["versão", livre],
        ]);
      }
      // Valor novo em campo de vocabulário só perde os sublinhados, e o de data não é traduzido.
      expect(lista(item({ situacao: "em_revisao", periodo: "llm" }))).toEqual([
        ["situação", "em revisao"],
        ["período", "llm"],
        ["origem", "IA"],
      ]);
    });

    it("a que a tela não conhece vai para o fim, com o nome sem os sublinhados; nulo, lista e objeto não aparecem", () => {
      const fonte = descreverFonte(
        citacao({
          ref: "Dispositivo:D-1",
          label: "Dispositivo",
          props: {
            campo_novo: "valor_novo",
            a: null,
            b: [1, 2],
            c: { d: 1 },
            autoridade: 4,
            ano_fim: 2026,
          },
        }),
      );
      expect(lista(fonte)).toEqual([
        ["vigência até", "2026"],
        ["precedência", "4"],
        ["campo novo", "valor_novo"],
      ]);
    });

    it("um nó com muitas propriedades não enche o painel: aparecem oito", () => {
      const props = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`p${i}`, i]));
      const fonte = descreverFonte(citacao({ ref: "Novo:N-1", label: "Novo", props }));
      expect(fonte.propriedades.map((p) => p.nome)).toEqual(["p0", "p1", "p2", "p3", "p4", "p5", "p6", "p7"]);
    });
  });

  it("a chave sai sem o pseudônimo em todo tipo de nó, com nome ou sem", () => {
    const token = `<cpf:${"ab12".repeat(16)}>`;
    const labels = ["Consulta", "SecaoDeclaracao", "PessoaJuridica", "PessoaFisica", "Documento", "Novo"];
    const comNome = { nome: "Nome", ferramenta: `de ${token}`, rotulo: "Nome", tipo_codigo: "TD-X" };
    for (const label of labels) {
      for (const props of [{}, comNome] as Citacao["props"][]) {
        const fonte = descreverFonte(citacao({ ref: `${label}:${token}`, label, props }));
        expect(JSON.stringify(fonte)).toContain("[CPF]");
        expect(JSON.stringify(fonte)).not.toMatch(/cpf:|ab12/);
      }
    }
  });

  it("mostra [CPF] no lugar do pseudônimo, na chave, no nome, no texto e nas propriedades", () => {
    const token = `<cpf:${"ab12".repeat(16)}>`;
    const fonte = descreverFonte(
      citacao({
        ref: `ItemPatrimonial:conta-de-${token}`,
        label: "ItemPatrimonial",
        texto: `Conta conjunta com ${token}.`,
        props: { identificador: `Conta de ${token}`, base: token, versao: `Titular ${token}` },
      }),
    );
    expect(fonte).toMatchObject({
      titulo: "Conta de [CPF]",
      chave: "conta-de-[CPF]",
      descricao: "Conta conjunta com [CPF].",
    });
    expect(lista(fonte)).toEqual([
      ["base", "[CPF]"],
      ["versão", "Titular [CPF]"],
    ]);
  });
});
