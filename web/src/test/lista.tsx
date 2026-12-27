import type { ComponentProps } from "react";
import { ListaConversas } from "@/components/shell/lista-conversas";

const nada = () => undefined;

/** A lista de conversas sem a barra em volta: o que ela pede à barra não leva a nada. */
export function Lista(props: Partial<ComponentProps<typeof ListaConversas>>) {
  return <ListaConversas arquivadas={false} filtro="" aoNavegar={nada} aoExcluir={nada} {...props} />;
}
