import { chaveDaRef, rotuloDoLabel } from "@/components/conversa/rotulos";
import type { CitacaoPublica } from "@/lib/api/tipos";

export interface FontePublica {
  ref: string;
  /** A parte da ref depois do tipo: o código ou a chave do nó. */
  chave: string;
  texto: string | null;
  proposto: boolean;
}

export interface GrupoDeFontes {
  label: string;
  /** O nome do tipo de nó, em português. */
  rotulo: string;
  fontes: FontePublica[];
}

/**
 * As fontes de uma resposta, por tipo de nó, na ordem em que cada tipo aparece. A mesma fonte
 * citada mais de uma vez entra uma vez só.
 */
export function agruparFontes(citacoes: readonly CitacaoPublica[]): GrupoDeFontes[] {
  const grupos = new Map<string, GrupoDeFontes>();
  const vistas = new Set<string>();
  for (const citacao of citacoes) {
    if (vistas.has(citacao.ref)) continue;
    vistas.add(citacao.ref);
    const grupo = grupos.get(citacao.label) ?? {
      label: citacao.label,
      rotulo: rotuloDoLabel(citacao.label),
      fontes: [],
    };
    grupo.fontes.push({
      ref: citacao.ref,
      chave: chaveDaRef(citacao.ref),
      texto: citacao.texto,
      proposto: citacao.status === "proposto",
    });
    grupos.set(citacao.label, grupo);
  }
  return [...grupos.values()];
}
