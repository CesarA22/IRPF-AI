/**
 * Os padrões das consultas do TanStack Query. Os testes usam os mesmos: com os da biblioteca, a tela
 * reler ao montar e ao voltar à aba esconderia uma releitura que o app deixou de pedir.
 */
export const PADROES_DAS_CONSULTAS = { staleTime: 30_000, refetchOnWindowFocus: false } as const;
