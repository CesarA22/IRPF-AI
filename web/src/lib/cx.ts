type Classe = string | false | null | undefined;

/** Junta nomes de classe, ignorando os falsos. */
export function cx(...classes: Classe[]): string {
  return classes.filter(Boolean).join(" ");
}
