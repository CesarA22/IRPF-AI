import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { ConversaCompartilhada } from "@/components/compartilhada/conversa-compartilhada";
import { LinkIndisponivel } from "@/components/compartilhada/moldura";
import { lerCompartilhadoDaPagina } from "@/server/compartilhado";

/**
 * O título da aba é o da conversa (a versão pública, sem dado pessoal). Nos outros casos ele é
 * sempre o mesmo, para não dizer nada sobre o link.
 */
export async function generateMetadata({ params }: PageProps<"/c/[token]">): Promise<Metadata> {
  const leitura = await lerCompartilhadoDaPagina((await params).token);
  return { title: leitura.estado === "ok" ? leitura.conversa.titulo : "Conversa compartilhada" };
}

/**
 * A página pública de uma conversa compartilhada. Abre sem sessão (`rotaPublica`) e fica fora do
 * shell do app: sem barra lateral, sem campo de pergunta e sem dado da conta. O conteúdo vem só da
 * rota pública da API, lida aqui no servidor, e vai pronto no HTML.
 */
export default async function PaginaCompartilhada({ params }: PageProps<"/c/[token]">) {
  const { token } = await params;
  const leitura = await lerCompartilhadoDaPagina(token);
  // Antes de qualquer HTML sair: a resposta é um 404 de verdade, igual em todos os casos.
  if (leitura.estado === "nao_encontrado") notFound();
  if (leitura.estado === "indisponivel") return <LinkIndisponivel token={token} />;
  return <ConversaCompartilhada conversa={leitura.conversa} />;
}
