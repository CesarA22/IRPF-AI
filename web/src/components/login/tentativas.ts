import type { ErroApi } from "@/lib/api/cliente";

/** O limite por IP vale para entrar e para conferir a senha de agora. */
export const muitasTentativas = ({ tentarEmSegundos }: ErroApi): string =>
  tentarEmSegundos
    ? `Muitas tentativas. Tente de novo em ${tentarEmSegundos} s.`
    : "Muitas tentativas. Aguarde um pouco antes de tentar de novo.";
