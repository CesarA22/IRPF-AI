import { describe, expect, it } from "vitest";
import { ErroApi } from "@/lib/api/cliente";
import { erroDaFalha, erroDoEvento, pedeOutraConversa, pedeOutroTurnoId, turnoEmAndamento } from "./erros";
import { EventoInvalido } from "./eventos";

const api = (status: number, codigo: string, tentarEmSegundos: number | null = null) =>
  new ErroApi(status, codigo, "mensagem", { tentarEmSegundos });

describe("erroDoEvento", () => {
  it("todo erro do stream pode ser reenviado com o mesmo turno", () => {
    for (const codigo of [
      "llm_indisponivel",
      "resposta_nao_gravada",
      "tempo_esgotado",
      "erro_interno",
      "novo_codigo",
    ]) {
      expect(erroDoEvento(codigo)).toEqual({ codigo, saida: "reenviar", tentarEmSegundos: null });
    }
  });
});

describe("erroDaFalha", () => {
  it.each([
    [401, "sessao_necessaria", "entrar"],
    [404, "conversa_nao_encontrada", "nenhuma"],
    [413, "payload_too_large", "nenhuma"],
    [422, "validation_error", "nenhuma"],
    [403, "csrf_invalido", "reenviar"],
    [409, "turno_divergente", "reenviar"],
    [409, "turno_em_andamento", "reenviar"],
    [500, "internal_error", "reenviar"],
    [502, "api_indisponivel", "reenviar"],
    [200, "resposta_invalida", "reenviar"],
  ])("%i %s: saída %s", (status, codigo, saida) => {
    expect(erroDaFalha(api(status, codigo))).toEqual({ codigo, saida, tentarEmSegundos: null });
  });

  it("leva a espera que a API pediu no 429", () => {
    expect(erroDaFalha(api(429, "too_many_requests", 12))).toEqual({
      codigo: "too_many_requests",
      saida: "reenviar",
      tentarEmSegundos: 12,
    });
  });

  it("stream fora do contrato vira resposta_invalida", () => {
    expect(erroDaFalha(new EventoInvalido("x"))).toMatchObject({
      codigo: "resposta_invalida",
      saida: "reenviar",
    });
  });

  it("falha que não é resposta da API (rede) não é erro do turno", () => {
    expect(erroDaFalha(new TypeError("Failed to fetch"))).toBeNull();
    expect(erroDaFalha(new DOMException("parou", "AbortError"))).toBeNull();
  });
});

describe("turnoEmAndamento e pedeOutroTurnoId", () => {
  it("só o 409 turno_em_andamento manda esperar", () => {
    expect(turnoEmAndamento(api(409, "turno_em_andamento"))).toBe(true);
    expect(turnoEmAndamento(api(409, "turno_divergente"))).toBe(false);
    expect(turnoEmAndamento(new TypeError("rede"))).toBe(false);
  });

  it("só o turno_divergente pede um turno_id novo", () => {
    expect(pedeOutroTurnoId(erroDoEvento("turno_divergente"))).toBe(true);
    expect(pedeOutroTurnoId(erroDoEvento("resposta_nao_gravada"))).toBe(false);
  });

  it("conversa_existente pode ser reenviada, e só ela pede outro id de conversa", () => {
    const recusa = (codigo: string) => {
      const erro = erroDaFalha(api(409, codigo));
      if (erro === null) throw new Error("a recusa da API é sempre um erro do turno");
      return erro;
    };
    const erro = recusa("conversa_existente");
    expect(erro).toMatchObject({ codigo: "conversa_existente", saida: "reenviar" });
    expect(pedeOutraConversa(erro)).toBe(true);
    expect(pedeOutroTurnoId(erro)).toBe(false);
    expect(pedeOutraConversa(recusa("turno_divergente"))).toBe(false);
  });
});
