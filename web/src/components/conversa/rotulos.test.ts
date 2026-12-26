import { describe, expect, it } from "vitest";
import { avancar, novoTurno, type AcaoDoTurno, type Turno } from "@/lib/chat/turno";
import { mensagemDoEnvio, mensagemDoErro, rotuloDoAndamento } from "./rotulos";

const pendente = () =>
  novoTurno({
    turnoId: "0a1b2c3d4e5f60718293a4b5c6d7e8f9",
    conversaId: null,
    pergunta: "Pergunta?",
    ordem: 1,
    inicio: "2026-12-22T17:30:00.000Z",
  });
const depois = (...acoes: AcaoDoTurno[]): Turno => acoes.reduce(avancar, pendente());
const status = (stage: string): AcaoDoTurno => ({
  tipo: "evento",
  evento: { type: "status", stage, route: null },
});
const falhou = (codigo: string, saida: "reenviar" | "entrar" | "nenhuma", espera: number | null = null) =>
  depois({ tipo: "falhou", erro: { codigo, saida, tentarEmSegundos: espera } });

describe("rotuloDoAndamento", () => {
  it("antes de a API dizer algo: enviando, ou tentando de novo no reenvio", () => {
    expect(rotuloDoAndamento(pendente())).toBe("Enviando a pergunta");
    const reenvio = depois({ tipo: "interrompido", motivo: "conexao" }, { tipo: "reenviado" });
    expect(rotuloDoAndamento(reenvio)).toBe("Tentando de novo");
  });

  it("cada etapa que a API informa tem nome próprio", () => {
    expect(rotuloDoAndamento(depois(status("roteando")))).toBe("Entendendo a pergunta");
    expect(rotuloDoAndamento(depois(status("consultando_grafo")))).toBe("Consultando o grafo");
    expect(rotuloDoAndamento(depois(status("verificando")))).toBe("Verificando as fontes");
    expect(rotuloDoAndamento(depois(status("gerando")))).toBe("Redigindo a explicação");
  });

  it("etapa que a tela não conhece não aparece com o nome técnico", () => {
    for (const etapa of ["reordenando_v2", "constructor", "__proto__"]) {
      expect(rotuloDoAndamento(depois(status(etapa)))).toBe("Preparando a resposta");
    }
  });

  it("com a verificação concluída, a resposta está chegando", () => {
    const recebendo = depois(status("verificando"), {
      tipo: "evento",
      evento: { type: "citations", citations: [] },
    });
    expect(rotuloDoAndamento(recebendo)).toBe("Recebendo a resposta");
  });
});

describe("mensagemDoErro", () => {
  it("erro que não se resolve repetindo não manda tentar de novo", () => {
    expect(mensagemDoErro("conversa_nao_encontrada")).toBe(
      "Esta conversa não existe mais. A pergunta não foi enviada.",
    );
    for (const codigo of ["validation_error", "payload_too_large"]) {
      expect(mensagemDoErro(codigo)).toBe(
        "A pergunta não pôde ser enviada como está. Revise o texto e envie de novo.",
      );
    }
  });

  it("os outros mandam tentar de novo", () => {
    for (const codigo of ["llm_indisponivel", "tempo_esgotado", "erro_interno", null]) {
      expect(mensagemDoErro(codigo)).toMatch(/tente de novo/i);
    }
  });
});

describe("mensagemDoEnvio", () => {
  it("não há o que dizer enquanto o turno anda", () => {
    expect(mensagemDoEnvio(pendente())).toBeNull();
    expect(mensagemDoEnvio(depois(status("verificando")))).toBeNull();
  });

  it("conexão perdida: a pergunta continua no campo", () => {
    expect(mensagemDoEnvio(depois({ tipo: "interrompido", motivo: "conexao" }))).toBe(
      "Sem conexão com o servidor. A pergunta continua aqui: envie de novo.",
    );
  });

  it("limite de pedidos: diz quanto esperar", () => {
    expect(mensagemDoEnvio(falhou("limite_excedido", "reenviar", 30))).toBe(
      "Muitas perguntas em pouco tempo. Envie de novo em 30 s.",
    );
  });

  it("pedido que a API não aceita como está: pede para revisar o texto", () => {
    expect(mensagemDoEnvio(falhou("pergunta_longa", "nenhuma"))).toBe(
      "A pergunta não pôde ser enviada como está. Revise o texto e envie de novo.",
    );
  });

  it("serviço de IA fora do ar tem a mensagem dele; o resto cai no genérico", () => {
    expect(mensagemDoEnvio(falhou("llm_indisponivel", "reenviar"))).toMatch(
      /serviço de IA está indisponível/,
    );
    expect(mensagemDoEnvio(falhou("servico_indisponivel", "reenviar"))).toBe(
      "Não foi possível enviar a pergunta. Envie de novo.",
    );
  });

  it("sessão vencida não ganha mensagem: a tela vai ao login", () => {
    expect(mensagemDoEnvio(falhou("sessao_expirada", "entrar"))).toBeNull();
  });
});
