import { TelaUsuarios } from "@/components/usuarios/tela-usuarios";

// Sem título próprio: ele iria no HTML de quem não administra as contas, para quem a página não existe.
export default function PaginaDeUsuarios() {
  return <TelaUsuarios />;
}
