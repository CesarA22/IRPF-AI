export type GrupoDeData = "hoje" | "ontem" | "7dias" | "30dias" | "anteriores";

export const ROTULO_DO_GRUPO: Record<GrupoDeData, string> = {
  hoje: "Hoje",
  ontem: "Ontem",
  "7dias": "Últimos 7 dias",
  "30dias": "Últimos 30 dias",
  anteriores: "Anteriores",
};

const ORDEM: GrupoDeData[] = ["hoje", "ontem", "7dias", "30dias", "anteriores"];
const DIA_MS = 24 * 60 * 60 * 1000;

function inicioDoDia(data: Date): number {
  return new Date(data.getFullYear(), data.getMonth(), data.getDate()).getTime();
}

/** Grupo pelo dia do calendário local (não por janelas de 24 h). */
export function grupoDaData(iso: string, agora: Date): GrupoDeData {
  // Math.round absorve o dia de 23 ou 25 horas da troca de horário de verão.
  const dias = Math.round((inicioDoDia(agora) - inicioDoDia(new Date(iso))) / DIA_MS);
  if (dias <= 0) return "hoje";
  if (dias === 1) return "ontem";
  if (dias <= 7) return "7dias";
  if (dias <= 30) return "30dias";
  return "anteriores";
}

/** Agrupa mantendo a ordem recebida (a API já entrega por `atualizada_em` decrescente). */
export function agruparPorData<T extends { atualizada_em: string }>(
  itens: readonly T[],
  agora: Date,
): { grupo: GrupoDeData; itens: T[] }[] {
  const porGrupo = new Map<GrupoDeData, T[]>();
  for (const item of itens) {
    const grupo = grupoDaData(item.atualizada_em, agora);
    porGrupo.set(grupo, [...(porGrupo.get(grupo) ?? []), item]);
  }
  return ORDEM.flatMap((grupo) => {
    const doGrupo = porGrupo.get(grupo);
    return doGrupo ? [{ grupo, itens: doGrupo }] : [];
  });
}
