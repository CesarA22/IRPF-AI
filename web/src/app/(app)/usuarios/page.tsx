import type { Metadata } from "next";
import { TelaUsuarios } from "@/components/usuarios/tela-usuarios";

export const metadata: Metadata = { title: "Usuários" };

export default function PaginaDeUsuarios() {
  return <TelaUsuarios />;
}
