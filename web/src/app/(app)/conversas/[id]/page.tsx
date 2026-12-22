import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { ConversaCarregando, TelaConversa } from "@/components/conversa/tela-conversa";
import { lerConversaDaPagina } from "@/server/conversa";

export const metadata: Metadata = { title: "Conversa" };

async function Conversa({ params }: Pick<PageProps<"/conversas/[id]">, "params">) {
  const { id } = await params;
  const inicial = await lerConversaDaPagina(id);
  if (inicial === "sem_sessao") redirect("/login");
  return <TelaConversa key={id} id={id} inicial={inicial} />;
}

export default function PaginaDaConversa({ params }: PageProps<"/conversas/[id]">) {
  // O id e a sessão só existem na requisição: ficam dentro do Suspense, e o resto da página
  // (o shell) é pré-renderizado. A conversa chega no mesmo HTML, em stream.
  return (
    <Suspense fallback={<ConversaCarregando />}>
      <Conversa params={params} />
    </Suspense>
  );
}
