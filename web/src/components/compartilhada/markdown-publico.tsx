import "server-only";
import { Children, type ComponentProps, type CSSProperties, type ReactNode } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Celula } from "@/components/conversa/celula";
import { TextoComCodigos } from "@/components/conversa/texto-com-codigos";
import { Selo } from "@/components/ui/selo";
import { cx } from "@/lib/cx";
import { rehypeSemNumero } from "./sem-numero";
import { rehypeTabelas, type TipoDeCelula } from "./tabelas";

/** O texto corrido com os códigos do grafo em mono, como na conversa. */
function comCodigos(children: ReactNode): ReactNode {
  return Children.map(children, (filho) =>
    typeof filho === "string" ? <TextoComCodigos texto={filho} /> : filho,
  );
}

/** O que o agente escreve, em itálico, depois da afirmação que depende de elemento proposto. */
const MARCA_DE_PROPOSTO = "(proposto)";

const TITULO = "text-base font-semibold text-fg-strong";
const SUBTITULO = "text-sm font-semibold text-fg-strong";

const ALINHAMENTO = { left: "text-left", right: "text-right", center: "text-center" } as const;

const CELULA: Record<TipoDeCelula, string> = {
  numero: "font-mono whitespace-nowrap text-fg",
  codigo: "whitespace-nowrap text-fg-muted",
  status: "whitespace-nowrap",
  texto: "text-fg-muted",
  "texto-longo": "min-w-36 text-fg-muted",
};

interface DaCelula {
  "data-tipo"?: TipoDeCelula;
  style?: CSSProperties;
  align?: string;
}

/**
 * O alinhamento pedido no markdown chega como estilo em linha, que a política de conteúdo da
 * página bloqueia: aqui ele vira classe. Sem pedido, número vai à direita.
 */
function alinhamento({ style, align, "data-tipo": tipo }: DaCelula): string {
  const pedido = style?.textAlign ?? align;
  if (pedido === "left" || pedido === "right" || pedido === "center") return ALINHAMENTO[pedido];
  return tipo === "numero" ? "text-right" : "text-left";
}

/** Só endereço da web vira link. O resto (script, dados, caminho do próprio app) fica como texto. */
function Link({ href, children }: ComponentProps<"a">) {
  if (!href || !/^https?:\/\//i.test(href)) return <>{children}</>;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="rounded-xs text-accent underline underline-offset-2 hover:text-accent-strong"
    >
      {children}
    </a>
  );
}

const COMPONENTES: Components = {
  p: ({ children, node }) => {
    // O parágrafo todo em itálico é uma nota da resposta (a de proposto): sai discreta, como na conversa.
    const partes = node?.children ?? [];
    const nota = partes.length === 1 && partes[0]?.type === "element" && partes[0].tagName === "em";
    return <p className={nota ? "text-sm text-fg-subtle *:not-italic" : undefined}>{comCodigos(children)}</p>;
  },
  // A página já tem o título (h1) e o de cada mensagem (h2): os da resposta descem de nível.
  h1: ({ children }) => <h3 className={TITULO}>{comCodigos(children)}</h3>,
  h2: ({ children }) => <h3 className={TITULO}>{comCodigos(children)}</h3>,
  h3: ({ children }) => <h3 className={TITULO}>{comCodigos(children)}</h3>,
  h4: ({ children }) => <h4 className={SUBTITULO}>{comCodigos(children)}</h4>,
  h5: ({ children }) => <h4 className={SUBTITULO}>{comCodigos(children)}</h4>,
  h6: ({ children }) => <h4 className={SUBTITULO}>{comCodigos(children)}</h4>,
  ul: ({ children }) => (
    <ul className="flex flex-col gap-2 *:relative *:pl-4 *:before:absolute *:before:top-[0.6875rem] *:before:left-0 *:before:size-1 *:before:rounded-full *:before:bg-fg-disabled">
      {children}
    </ul>
  ),
  ol: ({ children, start }) => (
    <ol start={start} className="flex list-decimal flex-col gap-2 pl-6 marker:text-fg-subtle">
      {children}
    </ol>
  ),
  li: ({ children }) => <li>{comCodigos(children)}</li>,
  // A caixa de uma lista de tarefas (`- [x]`). A página é só leitura e não tem campo nenhum: o
  // estado vai escrito, como em todo selo.
  input: ({ checked }) => (
    <Selo tom={checked ? "sucesso" : "neutro"} className="mr-1.5 align-[0.0625rem]">
      {checked ? "feito" : "a fazer"}
    </Selo>
  ),
  strong: ({ children }) => <strong className="font-semibold text-fg-strong">{comCodigos(children)}</strong>,
  em: ({ children }) =>
    // É assim que a resposta marca a afirmação ainda não aprovada: aqui ela ganha o selo da conversa.
    children === MARCA_DE_PROPOSTO ? (
      <Selo tom="aviso" className="ml-0.5 align-[0.0625rem]">
        proposto
      </Selo>
    ) : (
      <em>{comCodigos(children)}</em>
    ),
  del: ({ children }) => <del>{comCodigos(children)}</del>,
  a: Link,
  // Imagem de fora não é carregada: fica o texto alternativo.
  img: ({ alt }) => (alt ? <span>{alt}</span> : null),
  blockquote: ({ children }) => (
    <blockquote className="flex flex-col gap-3 border-l-2 border-line pl-3 text-fg-muted">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="border-line-subtle" />,
  code: ({ children }) => (
    <code className="rounded-xs bg-raised px-1 py-0.5 font-mono text-[0.92em]">{children}</code>
  ),
  pre: ({ children }) => (
    <pre
      tabIndex={0}
      className="overflow-x-auto rounded-md border border-line-subtle bg-sunken p-3 text-sm *:bg-transparent *:p-0"
    >
      {children}
    </pre>
  ),
  table: ({ children, ...resto }) => (
    <div
      role="region"
      aria-label={(resto as { "data-titulo"?: string })["data-titulo"] ?? "Tabela"}
      tabIndex={0}
      className="overflow-x-auto rounded-md border border-line-subtle"
    >
      <table className="w-full border-collapse text-sm">{children}</table>
    </div>
  ),
  thead: ({ children }) => (
    <thead className="bg-raised text-xs text-fg-subtle *:border-b *:border-line-subtle">{children}</thead>
  ),
  tbody: ({ children }) => (
    <tbody className="*:border-b *:border-line-subtle *:last:border-b-0">{children}</tbody>
  ),
  tr: ({ children }) => <tr>{children}</tr>,
  th: ({ children, ...resto }) => (
    <th
      scope="col"
      className={cx(
        "h-8 px-2 font-medium whitespace-nowrap first:pl-3 last:pr-3",
        alinhamento(resto as DaCelula),
      )}
    >
      {children}
    </th>
  ),
  td: ({ children, ...resto }) => {
    const celula = resto as DaCelula;
    const tipo = celula["data-tipo"] ?? "texto";
    return (
      <td
        className={cx(
          "px-2 py-1.5 align-top first:pl-3 first:text-fg last:pr-3",
          CELULA[tipo],
          alinhamento(celula),
        )}
      >
        {tipo === "status" && typeof children === "string" ? (
          <Celula tipo="status" valor={children} />
        ) : (
          comCodigos(children)
        )}
      </td>
    );
  },
};

/** A ordem importa: o número sai da árvore antes de qualquer passo ler o texto dela. */
const PASSOS = [rehypeSemNumero, rehypeTabelas];

/**
 * A resposta do link público: o markdown que a API guardou, com listas e tabelas. HTML dentro do
 * texto não é interpretado (aparece como texto), imagem não é carregada e só endereço da web vira
 * link, que abre em outra aba sem levar a origem.
 *
 * **Só roda no servidor** (`server-only`): o markdown chega aqui como a API mandou, sem conferência
 * nenhuma, e não pode ir ao navegador. CPF, CNPJ, número longo e pseudônimo de CPF saem do texto
 * já interpretado (`rehypeSemNumero`), uma vez, antes de existir HTML. Nunca passe `texto` a um
 * componente de cliente: o que sai daqui é só o HTML conferido.
 */
export function MarkdownPublico({ texto }: { texto: string }) {
  return (
    <div className="flex flex-col gap-3 text-md break-words text-fg">
      <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={PASSOS} components={COMPONENTES}>
        {texto}
      </Markdown>
    </div>
  );
}
