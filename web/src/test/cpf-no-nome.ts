/**
 * Nomes de conversa com um CPF sintético: como a API o guarda e em claro, que é como ele não deveria chegar.
 * O resto do nome tem o que a busca do CPF normaliza, e que a tela deixa como veio.
 */
export const COM_CPF = [
  ["em pseudônimo", `Dossiê nº 1 de <cpf:${"ab12".repeat(16)}>, 1º lote (m²)`],
  ["em claro", "Dossiê nº 1 de 529.982.247-25, 1º lote (m²)"],
  ["em claro, com um separador invisível", "Dossiê nº 1 de 529\u0085982\u0085247\u008525, 1º lote (m²)"],
] as const;

/** O que a pessoa lê e ouve, em todos os casos. */
export const NOME_LEGIVEL = "Dossiê nº 1 de [CPF], 1º lote (m²)";

/** Nada disto pode estar na página: nem o token, nem o número. */
export const RASTRO_DO_CPF = /cpf:|ab12|529|982|247/i;
