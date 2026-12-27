import { Simbolo } from "@/components/ui/marca";

/** Quem responde, com o símbolo ao lado do nome. Vem no alto de cada resposta, no app e no link público. */
export function Autoria() {
  return (
    <h2 className="flex items-baseline gap-1.5 text-xs font-medium text-fg-muted">
      <Simbolo className="h-2.25" />
      <span>
        IRPF AI<span className="sr-only"> respondeu</span>
      </span>
    </h2>
  );
}
