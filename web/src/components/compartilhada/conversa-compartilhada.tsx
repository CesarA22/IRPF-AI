import "server-only";
import { Autoria } from "@/components/conversa/autoria";
import type { Compartilhado, MensagemPublica } from "@/lib/api/tipos";
import { cx } from "@/lib/cx";
import { FontesPublicas } from "./fontes-publicas";
import { MarkdownPublico } from "./markdown-publico";
import { MolduraPublica } from "./moldura";

/** O que a API põe no lugar da pergunta que não tem termo de assunto para mostrar. */
export const PERGUNTA_OMITIDA = "(pergunta omitida no link público)";

/** A data vale para quem lê no Brasil, onde quer que o servidor rode. */
const DATA = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeZone: "America/Sao_Paulo" });

function Pergunta({ mensagem }: { mensagem: MensagemPublica }) {
  return (
    <div className="flex flex-col items-end">
      <h2 className="sr-only">{mensagem.resumida ? "Pergunta (resumida)" : "Pergunta"}</h2>
      <p
        className={cx(
          "max-w-[85%] rounded-lg bg-raised px-4 py-2.5 text-md break-words whitespace-pre-wrap",
          mensagem.conteudo === PERGUNTA_OMITIDA ? "text-fg-subtle" : "text-fg",
        )}
      >
        {mensagem.conteudo}
      </p>
    </div>
  );
}

function Resposta({ mensagem }: { mensagem: MensagemPublica }) {
  return (
    <article aria-label="Resposta do assistente" className="flex flex-col gap-4">
      <Autoria />
      <MarkdownPublico texto={mensagem.conteudo} />
      <FontesPublicas citacoes={mensagem.citacoes} />
    </article>
  );
}

/**
 * A conversa de um link público: só leitura. Mostra o retrato que a API congelou ao compartilhar,
 * como ele veio (perguntas resumidas, `[nome]`, `[CPF]`, `[CNPJ]` e `[número]` no lugar de nome,
 * documento e número longo). Não tem campo de pergunta, barra lateral nem dado da conta, e não
 * busca nada no navegador.
 *
 * Só roda no servidor (`server-only`): o markdown de cada resposta ainda não foi conferido quando
 * chega aqui, e só o `MarkdownPublico` pode lê-lo.
 */
export function ConversaCompartilhada({ conversa }: { conversa: Compartilhado }) {
  return (
    <MolduraPublica rotulo="Somente leitura">
      <div className="mx-auto flex w-full max-w-reading flex-col gap-8 px-4 pt-8 pb-16 md:px-6">
        <header className="flex flex-col gap-2 border-b border-line-subtle pb-6">
          <h1 className="text-xl font-semibold tracking-tight break-words text-fg-strong">
            {conversa.titulo}
          </h1>
          <p className="text-sm text-fg-subtle">
            Conversa compartilhada em{" "}
            <time dateTime={conversa.compartilhado_em}>
              {DATA.format(new Date(conversa.compartilhado_em))}
            </time>
          </p>
          <p className="text-sm text-fg-muted">
            Esta é uma cópia da conversa como ela estava ao ser compartilhada. As perguntas aparecem
            resumidas, e nomes, documentos e números longos foram ocultados.
          </p>
        </header>
        {conversa.mensagens.length === 0 ? (
          <p className="text-md text-fg-muted">Esta conversa não tem mensagens.</p>
        ) : (
          conversa.mensagens.map((mensagem, n) =>
            mensagem.papel === "user" ? (
              <Pergunta key={n} mensagem={mensagem} />
            ) : (
              <Resposta key={n} mensagem={mensagem} />
            ),
          )
        )}
      </div>
    </MolduraPublica>
  );
}
