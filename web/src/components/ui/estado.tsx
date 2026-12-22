import type { ReactNode } from "react";

/** Estado de página inteira (erro, não encontrado): título, explicação e uma saída. */
export function Estado({
  titulo,
  descricao,
  children,
}: {
  titulo: string;
  descricao: string;
  children?: ReactNode;
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 py-12 text-center">
      <h1 className="text-lg font-semibold text-fg-strong">{titulo}</h1>
      <p className="mt-1 max-w-form text-base text-fg-muted">{descricao}</p>
      {children ? <div className="mt-5 flex items-center gap-2">{children}</div> : null}
    </div>
  );
}
