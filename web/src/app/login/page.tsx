import type { Metadata } from "next";
import { FormularioDeLogin } from "@/components/login/formulario-de-login";

export const metadata: Metadata = { title: "Entrar" };

export default function PaginaDeLogin() {
  return <FormularioDeLogin />;
}
