import { TelaNovaConversa } from "@/components/conversa/tela-nova-conversa";
import { horaDeBrasilia } from "@/lib/saudacao";

export default function PaginaNovaConversa() {
  return <TelaNovaConversa hora={horaDeBrasilia(new Date())} />;
}
