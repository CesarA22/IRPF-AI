import type { ReactNode } from "react";
import { Estado } from "@/components/ui/estado";
import { Marca } from "@/components/ui/marca";
import { Selo } from "@/components/ui/selo";

/**
 * A moldura das páginas do link público: a marca e o conteúdo. Sem barra lateral, sem conta e sem
 * caminho para dentro do app: quem abre o link pode não ter acesso a mais nada.
 */
export function MolduraPublica({ rotulo, children }: { rotulo?: string; children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-line-subtle px-4 md:px-6">
        <Marca />
        {rotulo ? <Selo>{rotulo}</Selo> : null}
      </header>
      <main className="flex min-h-0 flex-1 flex-col">{children}</main>
    </div>
  );
}

/**
 * Link inexistente, revogado, de conversa excluída ou com o endereço errado: a mesma página, de
 * propósito. Ela não diz qual é o caso, nem se o link já existiu.
 */
export function LinkNaoEncontrado() {
  return (
    <MolduraPublica>
      <Estado titulo="Link não encontrado" descricao="Este link não existe ou não está mais disponível." />
    </MolduraPublica>
  );
}

/**
 * A API não respondeu: é passageiro, e a saída é tentar de novo neste mesmo endereço. O token já
 * passou pela validação de formato (fora dele, a página é a de link não encontrado).
 */
export function LinkIndisponivel({ token }: { token: string }) {
  return (
    <MolduraPublica>
      <Estado
        titulo="Não foi possível abrir a conversa"
        descricao="O serviço não respondeu agora. Tente de novo em instantes."
      >
        {/* Link comum, e não navegação do app: a página é pedida de novo ao servidor. */}
        <a
          href={`/c/${token}`}
          className="inline-flex h-8 items-center rounded-sm border border-line bg-raised px-3 text-base font-medium text-fg transition-colors hover:bg-hover"
        >
          Tentar de novo
        </a>
      </Estado>
    </MolduraPublica>
  );
}
