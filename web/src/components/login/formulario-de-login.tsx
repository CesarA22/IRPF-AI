"use client";

import { useRouter } from "next/navigation";
import type { FormEvent } from "react";
import { Botao } from "@/components/ui/botao";
import { Campo } from "@/components/ui/campo";
import { Marca } from "@/components/ui/marca";
import { ErroApi } from "@/lib/api/cliente";
import { useEntrar } from "@/lib/api/sessao";
import { useHidratado } from "@/lib/hooks/use-hidratado";
import { muitasTentativas } from "./tentativas";

function mensagemDoErro(erro: unknown): string {
  if (erro instanceof ErroApi) {
    if (erro.codigo === "credenciais_invalidas") return "Usuário ou senha incorretos.";
    if (erro.codigo === "senha_temporaria_expirada")
      return "A senha temporária venceu. Peça outra a quem administra as contas.";
    if (erro.codigo === "muitas_tentativas") return muitasTentativas(erro);
  }
  return "Não foi possível entrar agora. Tente de novo em instantes.";
}

export function FormularioDeLogin() {
  const router = useRouter();
  const entrar = useEntrar();
  const hidratado = useHidratado();

  function aoEnviar(evento: FormEvent<HTMLFormElement>) {
    evento.preventDefault();
    const dados = new FormData(evento.currentTarget);
    entrar.pedir(
      { usuario: String(dados.get("usuario") ?? "").trim(), senha: String(dados.get("senha") ?? "") },
      () => router.replace("/"),
    );
  }

  return (
    <main className="flex min-h-dvh items-center justify-center px-6 pt-12 pb-[16vh]">
      <div className="w-full max-w-form">
        <Marca />
        <h1 className="mt-10 text-2xl font-semibold tracking-tight text-fg-strong">Entrar</h1>
        <p className="mt-1 text-base text-fg-muted">Acesso restrito à equipe do escritório.</p>

        {/*
          O envio é feito por JavaScript (JSON para a API). Antes de a tela responder, o navegador
          poderia enviar o formulário por conta própria: o botão desabilitado impede (inclusive o
          Enter no campo) e, se ainda assim acontecer, `method="post"` leva os campos no corpo.
          Sem ele o padrão é GET, com usuário e senha na URL, no histórico e nos logs.
        */}
        <form method="post" onSubmit={aoEnviar} className="mt-8 flex flex-col gap-4">
          <Campo
            rotulo="Usuário"
            name="usuario"
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            autoFocus
            required
          />
          <Campo rotulo="Senha" name="senha" type="password" autoComplete="current-password" required />
          <div className="flex flex-col gap-3 pt-2">
            <p role="alert" className="text-sm text-danger empty:sr-only">
              {entrar.isError ? mensagemDoErro(entrar.error) : null}
            </p>
            <Botao variante="primario" tamanho="lg" type="submit" disabled={!hidratado || entrar.isPending}>
              {entrar.isPending ? "Entrando…" : "Entrar"}
            </Botao>
          </div>
        </form>
      </div>
    </main>
  );
}
