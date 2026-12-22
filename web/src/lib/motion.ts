/**
 * Movimento (web/DESIGN.md, seção 6). Espelha os tokens de src/styles/theme.css para o Motion,
 * que trabalha em segundos. Só existem três durações.
 */
export const duracao = { rapida: 0.15, base: 0.2, lenta: 0.25 } as const;

export const curva = {
  padrao: [0.2, 0, 0, 1],
  saida: [0.4, 0, 1, 1],
} as const satisfies Record<string, readonly [number, number, number, number]>;

export const transicao = {
  rapida: { duration: duracao.rapida, ease: curva.padrao },
  base: { duration: duracao.base, ease: curva.padrao },
  /** Mudança de layout: lista que reordena, painel que abre. */
  layout: { duration: duracao.lenta, ease: curva.padrao },
  saida: { duration: duracao.rapida, ease: curva.saida },
} as const;
