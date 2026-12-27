/** A saudação da hora, de 0 a 23. A madrugada ainda é noite. */
export function saudacaoDas(hora: number): string {
  if (hora < 5 || hora >= 18) return "Boa noite";
  return hora < 12 ? "Bom dia" : "Boa tarde";
}

/** A hora em Brasília, de 0 a 23: a do HTML, porque o servidor não sabe o fuso de quem lê. */
export function horaDeBrasilia(agora: Date): number {
  const hora = new Intl.DateTimeFormat("pt-BR", {
    hour: "2-digit",
    hourCycle: "h23",
    timeZone: "America/Sao_Paulo",
  });
  return Number(hora.format(agora));
}

/** Como se chama a pessoa: o primeiro nome, com o tratamento abreviado quando há ("Dra. Helena"). */
export function comoChamar(nome: string): string {
  return /^(?:\S+\.\s+)*\S+/.exec(nome.trim())?.[0] ?? "";
}

/** A letra que representa a pessoa, sem contar o tratamento: "H" para "Dra. Helena Prado". */
export function inicialDe(nome: string): string {
  const [letra = ""] = comoChamar(nome).split(/\s+/).at(-1) ?? "";
  return letra;
}
