import type { ControlesDoShell } from "@/components/shell/contexto";

const nada = () => undefined;

/** O que o Shell oferece às telas, quando o teste monta uma sem ele: nada acontece. */
export const controlesDoShell = (troca: Partial<ControlesDoShell> = {}): ControlesDoShell => ({
  lateralAberta: true,
  alternarLateral: nada,
  abrirMenu: nada,
  depoisDoMenu: nada,
  sairDasArquivadas: nada,
  ...troca,
});
