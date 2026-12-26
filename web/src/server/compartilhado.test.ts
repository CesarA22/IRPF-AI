// @vitest-environment node
import { describe, expect, it, vi } from "vitest";
import { CPF_PUBLICO } from "@/lib/publico/numeros";
import { compartilhadoDe, lerCompartilhado } from "./compartilhado";

const API = "http://api.interna:8000";
const TOKEN = "link_publico_de_exemplo_somente_leitura_001";
const CPF = "529.982.247-25";
const PSEUDONIMO = `<cpf:${"ab".repeat(32)}>`;

const CONVERSA = {
  titulo: "Tipos de ativo por contribuinte",
  compartilhado_em: "2026-12-22T13:12:00Z",
  mensagens: [
    {
      papel: "user",
      conteudo: "Pergunta sobre tipos, ativo",
      resumida: true,
      criada_em: "2026-12-22T13:05:00Z",
      citacoes: [],
    },
    {
      papel: "assistant",
      conteudo: "- 1º: “Imóvel” (TI-IMOVEL), do titular [nome] [nome].",
      resumida: false,
      criada_em: "2026-12-22T13:05:03Z",
      citacoes: [{ ref: "TipoItem:TI-IMOVEL", label: "TipoItem", texto: null, status: "aprovado" }],
    },
  ],
};

const pedido = (headers: Record<string, string> = {}) => new Headers(headers);

function apiFalsa(resposta: () => Response | Promise<Response> = () => Response.json(CONVERSA)) {
  const buscar = vi.fn<typeof fetch>(async () => resposta());
  const recebido = () => {
    const [url, init] = buscar.mock.calls[0]!;
    return { url: String(url), init: init!, headers: Object.fromEntries(new Headers(init!.headers)) };
  };
  return { buscar, recebido };
}

const ler = (token: string, buscar: typeof fetch, headers?: Record<string, string>) =>
  lerCompartilhado(token, { apiUrl: API, pedido: pedido(headers), fetch: buscar });

describe("lerCompartilhado", () => {
  it("busca o link na API sem cookie: nada da sessão de quem abre vai junto", async () => {
    const { buscar, recebido } = apiFalsa();
    const leitura = await ler(TOKEN, buscar, {
      cookie: "tema=escuro; irpf_sessao=abc",
      authorization: "Bearer segredo",
      "x-csrf-token": "csrf",
      "x-real-ip": "203.0.113.7",
      "x-forwarded-for": "1.2.3.4, 9.9.9.9",
    });

    expect(leitura).toEqual({ estado: "ok", conversa: CONVERSA });
    const { url, init, headers } = recebido();
    expect(url).toBe(`${API}/v1/compartilhados/${TOKEN}`);
    expect(headers).toEqual({
      accept: "application/json",
      "x-forwarded-for": "203.0.113.7",
      "x-real-ip": "203.0.113.7",
    });
    expect(init.cache).toBe("no-store");
    expect(init.redirect).toBe("manual");
    expect(init.signal).toBeInstanceOf(AbortSignal);
    expect(init.method).toBeUndefined();
  });

  it.each([
    ["vazio", ""],
    ["curto", "abc"],
    ["com 42 caracteres", TOKEN.slice(1)],
    ["com 44 caracteres", `${TOKEN}A`],
    ["com ponto", `${TOKEN.slice(1)}.`],
    ["com barra", `${TOKEN.slice(1)}/`],
    ["com barra codificada", `${TOKEN.slice(3)}%2F`],
    ["com interrogação", `${TOKEN.slice(1)}?`],
    ["com quebra de linha no fim", `${TOKEN}\n`],
    ["com espaço", `${TOKEN.slice(1)} `],
    ["com letra acentuada", `${TOKEN.slice(1)}é`],
    ["que sobe de pasta", "../conversas/a1f0c3d2e4b5a6978877f6e5d4c3b2a1"],
    ["que aponta outra rota", "..%2F..%2Fv1%2Fsessao"],
  ])("token %s não sai daqui: link não encontrado, sem pedido à API", async (_nome, token) => {
    const { buscar } = apiFalsa();
    expect(await ler(token, buscar)).toEqual({ estado: "nao_encontrado" });
    expect(buscar).not.toHaveBeenCalled();
  });

  it("o 404 da API e o token fora do formato dão o mesmo resultado", async () => {
    const naoEncontrado = () =>
      Response.json(
        {
          error: {
            code: "compartilhamento_nao_encontrado",
            message: "Link não encontrado.",
            request_id: "r1",
          },
        },
        { status: 404 },
      );
    const revogado = await ler(TOKEN, apiFalsa(naoEncontrado).buscar);
    const malformado = await ler("abc", apiFalsa().buscar);
    expect(revogado).toEqual({ estado: "nao_encontrado" });
    expect(revogado).toEqual(malformado);
  });

  it.each([
    ["500", () => new Response("erro", { status: 500 })],
    ["401", () => Response.json({ error: { code: "sessao_necessaria" } }, { status: 401 })],
    ["429", () => new Response(null, { status: 429 })],
    [
      "redirecionamento",
      () => new Response(null, { status: 302, headers: { location: "https://exemplo.invalid/" } }),
    ],
    ["204", () => new Response(null, { status: 204 })],
    ["200 que não é JSON", () => new Response("<html></html>", { status: 200 })],
    ["200 fora do contrato", () => Response.json({ titulo: "Sem mensagens" })],
    [
      "falha de rede",
      () => {
        throw new TypeError("fetch failed");
      },
    ],
    [
      "prazo estourado",
      () => {
        throw new DOMException("The operation timed out.", "TimeoutError");
      },
    ],
  ])("%s: indisponível, e não “não encontrado”", async (_nome, resposta) => {
    expect(await ler(TOKEN, apiFalsa(resposta).buscar)).toEqual({ estado: "indisponivel" });
  });

  it("sem o endereço da API, indisponível", async () => {
    const { buscar } = apiFalsa();
    expect(await lerCompartilhado(TOKEN, { apiUrl: undefined, pedido: pedido(), fetch: buscar })).toEqual({
      estado: "indisponivel",
    });
    expect(buscar).not.toHaveBeenCalled();
  });
});

describe("compartilhadoDe", () => {
  it("só passa o que é do contrato público: campo a mais não chega à página", () => {
    const comSobras = {
      ...CONVERSA,
      id: "a1f0c3d2e4b5a6978877f6e5d4c3b2a1",
      custo_usd: 0.0123,
      request_id: "req-1",
      mensagens: CONVERSA.mensagens.map((m) => ({
        ...m,
        id: 17,
        turno_id: "0a1b2c3d4e5f60718293a4b5c6d7e8f9",
        request_id: "req-1",
        cypher: "MATCH (n) RETURN n",
        verificacao: [{ camada: 1, regra: "citacao_existe", ok: true }],
        confianca: 0.9,
        citacoes: m.citacoes.map((c) => ({
          ...c,
          origem: "manual",
          props: { nome: "Imóvel", cypher: "MATCH (n)" },
        })),
      })),
    };
    expect(compartilhadoDe(comSobras)).toEqual(CONVERSA);
  });

  it("campos opcionais ausentes ganham o padrão do contrato", () => {
    const enxuta = {
      ...CONVERSA,
      mensagens: [
        {
          papel: "assistant",
          conteudo: "Resposta.",
          criada_em: "2026-12-22T13:05:03Z",
          citacoes: [{ ref: "Dossie:CT-001", label: "Dossie" }],
        },
      ],
    };
    expect(compartilhadoDe(enxuta)?.mensagens[0]).toEqual({
      papel: "assistant",
      conteudo: "Resposta.",
      resumida: false,
      criada_em: "2026-12-22T13:05:03Z",
      citacoes: [{ ref: "Dossie:CT-001", label: "Dossie", texto: null, status: null }],
    });
  });

  it.each([
    ["não é objeto", "texto"],
    ["nulo", null],
    ["lista", [CONVERSA]],
    ["sem título", { ...CONVERSA, titulo: undefined }],
    ["data inválida", { ...CONVERSA, compartilhado_em: "ontem" }],
    ["mensagens que não são lista", { ...CONVERSA, mensagens: {} }],
    ["papel desconhecido", { ...CONVERSA, mensagens: [{ ...CONVERSA.mensagens[0], papel: "system" }] }],
    ["conteúdo que não é texto", { ...CONVERSA, mensagens: [{ ...CONVERSA.mensagens[0], conteudo: 7 }] }],
    ["mensagem sem data", { ...CONVERSA, mensagens: [{ ...CONVERSA.mensagens[0], criada_em: null }] }],
    [
      "citações que não são lista",
      { ...CONVERSA, mensagens: [{ ...CONVERSA.mensagens[1], citacoes: null }] },
    ],
    [
      "citação sem ref",
      { ...CONVERSA, mensagens: [{ ...CONVERSA.mensagens[1], citacoes: [{ label: "Dossie" }] }] },
    ],
  ])("fora do contrato (%s): null", (_nome, bruto) => {
    expect(compartilhadoDe(bruto)).toBeNull();
  });

  it("o texto sem CPF segue exatamente como a API mandou", () => {
    const lida = compartilhadoDe(CONVERSA);
    expect(lida).toEqual(CONVERSA);
    // Nada de normalização: o ordinal e as aspas continuam os mesmos.
    expect(lida?.mensagens[1]?.conteudo).toBe(CONVERSA.mensagens[1]?.conteudo);
  });

  it("CPF que escapar da API no título, na pergunta ou nas fontes não chega à página: vira [CPF]", () => {
    const comCpf = {
      titulo: `Dossiê do CPF ${CPF}`,
      compartilhado_em: CONVERSA.compartilhado_em,
      mensagens: [
        {
          papel: "user",
          conteudo: `O que declarou ${PSEUDONIMO} (CPF ${CPF}, ou ${CPF.replace(/\D/g, "")})?`,
          resumida: true,
          criada_em: "2026-12-22T13:05:00Z",
          citacoes: [],
        },
        {
          papel: "assistant",
          conteudo: "O titular declarou 1 imóvel.",
          criada_em: "2026-12-22T13:05:03Z",
          citacoes: [
            { ref: `Documento:${PSEUDONIMO}`, label: "Documento", texto: `Informe de ${CPF}`, status: null },
            { ref: "Pessoa:1", label: `Pessoa ${CPF}`, texto: null, status: null },
          ],
        },
      ],
    };
    const lida = compartilhadoDe(comCpf);
    const tudo = JSON.stringify(lida);
    expect(tudo).not.toMatch(/529|<cpf:/);
    expect(lida?.titulo).toBe(`Dossiê do CPF ${CPF_PUBLICO}`);
    expect(lida?.mensagens[0]?.conteudo).toBe(
      `O que declarou ${CPF_PUBLICO} (CPF ${CPF_PUBLICO}, ou ${CPF_PUBLICO})?`,
    );
    expect(lida?.mensagens[1]?.citacoes[0]).toMatchObject({
      ref: `Documento:${CPF_PUBLICO}`,
      texto: `Informe de ${CPF_PUBLICO}`,
    });
    // Todo texto que vai ao HTML como veio passa pela barreira, inclusive o rótulo do nó.
    expect(lida?.mensagens[1]?.citacoes[1]?.label).toBe(`Pessoa ${CPF_PUBLICO}`);
  });

  it("CNPJ, número longo e CPF com dígito verificador errado também saem; valor em reais fica", () => {
    const lida = compartilhadoDe({
      titulo: "Fonte pagadora 12.345.678/0001-00",
      compartilhado_em: CONVERSA.compartilhado_em,
      mensagens: [
        {
          papel: "user",
          conteudo:
            "Pergunta sobre o protocolo 529  982  247  26\ne o processo 0001234-56.2026.8.26.0100, de R$ 1.234.567,89",
          resumida: true,
          criada_em: "2026-12-22T13:05:00Z",
          citacoes: [],
        },
        {
          papel: "assistant",
          conteudo: "Consta no dossiê.",
          criada_em: "2026-12-22T13:05:03Z",
          citacoes: [
            {
              ref: "Darf:85810000001-2 34560385202-6",
              label: "CNPJ 12345678000100",
              texto: "CPF 52998224725 2024 e valor de R$ 1.234.567,89",
              status: null,
            },
          ],
        },
      ],
    });
    expect(lida?.titulo).toBe("Fonte pagadora [CNPJ]");
    expect(lida?.mensagens[0]?.conteudo).toBe(
      "Pergunta sobre o protocolo [CPF]\ne o processo [número], de R$ 1.234.567,89",
    );
    expect(lida?.mensagens[1]?.citacoes[0]).toEqual({
      ref: "Darf:[número]",
      label: "CNPJ [CNPJ]",
      texto: "CPF [número] e valor de R$ 1.234.567,89",
      status: null,
    });
  });

  it("na pergunta, que é texto simples, a quebra de linha liga os algarismos", () => {
    const lida = compartilhadoDe({
      ...CONVERSA,
      mensagens: [
        {
          papel: "user",
          conteudo: "- 2024\n- 2025\n- 2026",
          resumida: true,
          criada_em: "2026-12-22T13:05:00Z",
          citacoes: [],
        },
      ],
    });
    expect(lida?.mensagens[0]?.conteudo).toBe("- [número]");
  });

  it("no texto simples, a marca de HTML e qualquer sinal aparecem como foram escritos, e não escondem o número", () => {
    const lida = compartilhadoDe({
      titulo: "Dossiê de <b>529</b>.982.247-25",
      compartilhado_em: CONVERSA.compartilhado_em,
      mensagens: [
        {
          papel: "user",
          conteudo: "E o CPF 529\\<br\\>982&nbsp;247&#45;25, ou (529) 982:247=25?",
          resumida: true,
          criada_em: "2026-12-22T13:05:00Z",
          citacoes: [],
        },
        {
          papel: "assistant",
          conteudo: "Consta no dossiê.",
          criada_em: "2026-12-22T13:05:03Z",
          citacoes: [
            {
              ref: "Documento:<i>12</i>.345.678/0001-00",
              label: "Fonte <!-- nota -->12345678000100",
              texto: 'Informe <span title="529.982.247-25">do titular</span>',
              status: null,
            },
          ],
        },
      ],
    });
    expect(lida?.titulo).toBe("Dossiê de <b>[CPF]");
    expect(lida?.mensagens[0]?.conteudo).toBe("E o CPF [CPF], ou ([CPF]?");
    expect(lida?.mensagens[1]?.citacoes[0]).toEqual({
      ref: "Documento:<i>[CNPJ]",
      label: "Fonte <!-- nota -->[CNPJ]",
      texto: 'Informe <span title="[CPF]">do titular</span>',
      status: null,
    });
  });

  it("no texto simples, a codificação de URL e a entidade não escondem o número", () => {
    const lida = compartilhadoDe({
      titulo: "Dossiê de 529.982.247%25",
      compartilhado_em: CONVERSA.compartilhado_em,
      mensagens: [
        {
          papel: "user",
          conteudo: "E o CPF 529%2E982%2E247%2D25, ou 529%C2%A0982%C2%A0247%C2%A025?",
          resumida: true,
          criada_em: "2026-12-22T13:05:00Z",
          citacoes: [],
        },
        {
          papel: "assistant",
          conteudo: "Consta no dossiê.",
          criada_em: "2026-12-22T13:05:03Z",
          citacoes: [
            {
              ref: `Documento:${PSEUDONIMO.replace(":", "%3A")}`,
              label: "Fonte 12.345.678%2F0001-00",
              texto: "Informe de 529%2E982%2E247%2525, de 100%25 do total em 2024",
              status: null,
            },
          ],
        },
      ],
    });
    expect(lida?.titulo).toBe("Dossiê de [CPF]");
    expect(lida?.mensagens[0]?.conteudo).toBe("E o CPF [CPF], ou [CPF]?");
    expect(lida?.mensagens[1]?.citacoes[0]).toEqual({
      ref: "Documento:[CPF]",
      label: "Fonte [CNPJ]",
      texto: "Informe de [CPF], de 100%25 do total em 2024",
      status: null,
    });
  });

  it("no texto simples, o pseudônimo partido por emoji, por marca ou pelo sinal de substituição sai inteiro", () => {
    const hex = "5a3c".repeat(16);
    for (const partido of [
      `cpf:${hex.slice(0, 2)} \u{1f539} ${hex.slice(2)}`,
      `cpf:${hex.slice(0, 4)} \u{1f539} ${hex.slice(4)}`,
      `c\ufffdpf:${hex}`,
      `c&#1;pf:${hex}`,
      `**cpf**: ${hex}`,
      `c<b>pf</b>:${hex}`,
    ]) {
      const lida = compartilhadoDe({
        titulo: `Titular ${partido}`,
        compartilhado_em: CONVERSA.compartilhado_em,
        mensagens: [
          {
            papel: "user",
            conteudo: `E o titular ${partido}, consta?`,
            resumida: true,
            criada_em: "2026-12-22T13:05:00Z",
            citacoes: [],
          },
        ],
      });
      const negrito = partido.startsWith("**") ? "**" : "";
      expect(lida?.titulo, partido).toBe(`Titular ${negrito}[CPF]`);
      expect(lida?.mensagens[0]?.conteudo, partido).toBe(`E o titular ${negrito}[CPF], consta?`);
    }
  });

  it("o markdown da resposta sai daqui como a API mandou: é conferido uma vez só, depois de interpretado", () => {
    // Trocar um pedaço agora partiria o número: o negrito esconde daqui que os grupos são um
    // número só, e o que sobrasse ficaria na tela ao lado do rótulo.
    for (const conteudo of [
      "Fonte **12**.345.678/0001-00 no informe.",
      "Titular **529.982.247**-25 2024 2025 2026 no dossiê.",
      `O titular ${PSEUDONIMO} (CPF ${CPF}) declarou 1 imóvel.`,
      "- 2024\n- 2025\n- 2026",
    ]) {
      const lida = compartilhadoDe({
        ...CONVERSA,
        mensagens: [{ papel: "assistant", conteudo, criada_em: "2026-12-22T13:05:03Z", citacoes: [] }],
      });
      expect(lida?.mensagens[0]?.conteudo).toBe(conteudo);
    }
  });
});
