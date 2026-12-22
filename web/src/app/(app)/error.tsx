"use client";

import { Botao } from "@/components/ui/botao";
import { Estado } from "@/components/ui/estado";

export default function ErroDoApp({ reset }: { error: Error; reset: () => void }) {
  return (
    <Estado
      titulo="Algo deu errado nesta tela"
      descricao="O erro foi nosso, não seu. Tente de novo; se continuar, recarregue a página."
    >
      <Botao onClick={reset}>Tentar de novo</Botao>
    </Estado>
  );
}
