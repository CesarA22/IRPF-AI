import Link from "next/link";
import { Estado } from "@/components/ui/estado";

export default function NaoEncontrada() {
  return (
    <div className="flex min-h-dvh flex-col">
      <Estado titulo="Página não encontrada" descricao="O endereço não existe ou mudou de lugar.">
        <Link
          href="/"
          className="inline-flex h-8 items-center rounded-sm border border-line bg-raised px-3 text-base font-medium text-fg transition-colors hover:bg-hover"
        >
          Ir para o início
        </Link>
      </Estado>
    </div>
  );
}
