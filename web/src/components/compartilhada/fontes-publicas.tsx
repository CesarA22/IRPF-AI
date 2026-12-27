import { IconeExpandir } from "@/components/ui/icones";
import { Selo } from "@/components/ui/selo";
import type { CitacaoPublica } from "@/lib/api/tipos";
import { agruparFontes, type GrupoDeFontes } from "./fontes";

function Fontes({ grupo }: { grupo: GrupoDeFontes }) {
  // A consulta ao grafo não tem chave que diga algo a quem lê: fica a contagem.
  if (grupo.label === "Consulta") {
    const total = grupo.fontes.length;
    return (
      <p className="text-xs text-fg-muted">
        {total} {total === 1 ? "consulta" : "consultas"}
      </p>
    );
  }
  return (
    <ul className="flex min-w-0 flex-1 flex-wrap gap-1.5">
      {grupo.fontes.map((fonte) => (
        <li
          key={fonte.ref}
          className={
            fonte.texto === null
              ? "inline-flex min-h-5.5 max-w-full items-center gap-1.5 rounded-xs bg-raised px-1.5"
              : "flex basis-full flex-col gap-1 py-0.5"
          }
        >
          <span className="inline-flex items-center gap-1.5">
            <span className="font-mono text-xs break-all text-fg-muted">{fonte.chave}</span>
            {fonte.proposto ? <Selo tom="aviso">proposto</Selo> : null}
          </span>
          {fonte.texto === null ? null : (
            <p className="text-sm wrap-anywhere whitespace-pre-wrap text-fg-muted">{fonte.texto}</p>
          )}
        </li>
      ))}
    </ul>
  );
}

/**
 * As fontes de uma resposta no link público: o que foi citado, por tipo de nó. Recolhido, para a
 * conversa continuar legível com dezenas de fontes; abre sem JavaScript (`details`). Do nó aparece
 * só o que o retrato público traz: a chave, o trecho citado e se o elemento ainda é proposto.
 */
export function FontesPublicas({ citacoes }: { citacoes: readonly CitacaoPublica[] }) {
  const grupos = agruparFontes(citacoes);
  const total = grupos.reduce((soma, grupo) => soma + grupo.fontes.length, 0);
  if (total === 0) return null;
  return (
    <details className="group rounded-md border border-line-subtle">
      <summary className="flex h-9 list-none items-center gap-1.5 rounded-md px-2.5 text-sm text-fg-muted transition-colors hover:text-fg [&::-webkit-details-marker]:hidden">
        <IconeExpandir className="shrink-0 text-fg-subtle transition-transform group-open:rotate-90" />
        <span>
          {total} {total === 1 ? "fonte" : "fontes"}
        </span>
      </summary>
      <div className="flex flex-col gap-3 border-t border-line-subtle px-3 py-3">
        {grupos.map((grupo) => (
          <div
            key={grupo.label}
            role="group"
            aria-label={grupo.rotulo}
            className="flex flex-col gap-1.5 sm:flex-row sm:gap-4"
          >
            <p aria-hidden className="shrink-0 text-xs text-fg-subtle sm:w-36 sm:pt-0.5">
              {grupo.rotulo}
            </p>
            <Fontes grupo={grupo} />
          </div>
        ))}
      </div>
    </details>
  );
}
