"use client";

import { AlertDialog } from "radix-ui";
import { useEffect, useEffectEvent, useId, useRef, useState, type FormEvent } from "react";
import { useAnunciar } from "@/components/shell/anuncios";
import { Botao } from "@/components/ui/botao";
import { Campo } from "@/components/ui/campo";
import { IconeCopiar, IconeFeito } from "@/components/ui/icones";
import { ErroApi, sessaoExpirou } from "@/lib/api/cliente";
import { useMudarContas, type PedidoDeConta } from "@/lib/api/contas";
import type { Conta, SenhaTemporaria } from "@/lib/api/tipos";
import { PARECE_DOCUMENTO } from "@/lib/chat/cpf";

export const DATA = new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "short" });

type Tipo = PedidoDeConta["tipo"];
export type AcaoDaConta =
  | { tipo: "criar" }
  | { tipo: "renomear"; conta: Conta }
  | Exclude<PedidoDeConta, { tipo: "criar" | "renomear" }>;

/** Para onde o foco volta quando o diálogo fecha. */
export const ID_DO_NOVO = "novo-usuario";
export const idDasOpcoes = ({ id }: Conta) => `opcoes-${id}`;

const NO_TOQUE = "pointer-coarse:h-10";
/** Por quanto tempo o botão mostra que copiou. */
const COPIADA_MS = 2_000;
/** O formato que a API aceita. */
const USUARIO = /^[A-Za-z0-9._-]{3,64}$/;
const FORMATO = "De 3 a 64 caracteres: letras sem acento, números, ponto, hífen e _.";

const TEXTOS: Record<
  Tipo,
  {
    titulo: string;
    descricao: (conta: Pick<Conta, "nome" | "usuario">) => string;
    acao: string;
    indo: string;
  }
> = {
  criar: {
    titulo: "Novo usuário",
    descricao: () => "O sistema gera uma senha temporária, que aparece uma vez para você repassar.",
    acao: "Criar usuário",
    indo: "Criando…",
  },
  renomear: {
    titulo: "Editar o nome",
    descricao: ({ usuario }) =>
      `É o nome que aparece no assistente. O usuário para entrar continua sendo ${usuario}.`,
    acao: "Salvar nome",
    indo: "Salvando…",
  },
  redefinir: {
    titulo: "Redefinir a senha?",
    descricao: ({ nome }) =>
      `“${nome}” sai de onde estiver conectado e entra de novo com a senha temporária que vai aparecer aqui.`,
    acao: "Redefinir senha",
    indo: "Redefinindo…",
  },
  desativar: {
    titulo: "Desativar a conta?",
    descricao: ({ nome }) =>
      `“${nome}” sai de onde estiver conectado e não entra mais. As conversas ficam guardadas, e dá para reativar a conta depois.`,
    acao: "Desativar conta",
    indo: "Desativando…",
  },
  reativar: {
    titulo: "Reativar a conta?",
    descricao: ({ nome }) => `“${nome}” volta a entrar com a mesma senha e encontra as conversas que tinha.`,
    acao: "Reativar conta",
    indo: "Reativando…",
  },
};

/** O que o leitor de tela ouve quando o diálogo fecha. */
const FEITO: Partial<Record<Tipo, string>> = {
  renomear: "Nome alterado.",
  desativar: "Conta desativada.",
  reativar: "Conta reativada.",
};

/** O que a API recusaria, conferido antes do envio. */
const problemaDoNome = (nome: string) =>
  PARECE_DOCUMENTO.test(nome) ? "Tire o número de documento do nome." : null;
const problemaDoUsuario = (usuario: string) =>
  !USUARIO.test(usuario)
    ? FORMATO
    : PARECE_DOCUMENTO.test(usuario)
      ? "Não use um número de documento. Escolha outro, com letras."
      : null;

/** O que a tela diz quando o pedido falha, e de que campo é. */
function lerFalha(erro: Error, tipo: Tipo): { campo: "nome" | "usuario" | null; porque: string } {
  const codigo = erro instanceof ErroApi && erro.status < 500 ? erro.codigo : null;
  if (codigo === "usuario_existente")
    return { campo: "usuario", porque: "Já existe uma conta com este usuário." };
  if (codigo === "validation_error" && tipo === "renomear")
    return { campo: "nome", porque: "Este nome não pode ser usado." };
  // A API não diz qual dos dois ela recusou.
  if (codigo === "validation_error" && tipo === "criar")
    return { campo: null, porque: "O nome ou o usuário não pode ser usado. Confira os dois." };
  if (codigo === "ultimo_admin")
    return { campo: null, porque: "Esta é a única conta que administra, e não pode ser desativada." };
  if (codigo !== null)
    return { campo: null, porque: "Não foi possível concluir agora. Tente de novo em instantes." };
  return {
    campo: null,
    porque:
      tipo === "criar"
        ? "Não foi possível confirmar. Se a pessoa aparecer na lista, redefina a senha dela."
        : "Não foi possível confirmar. Tente de novo.",
  };
}

/** De quem é a senha que apareceu. */
interface Temporaria extends SenhaTemporaria {
  nome: string;
  usuario: string;
}

/**
 * Criar uma conta, ou mudar a que já existe. Só fecha com a resposta da API ou por "Voltar". A senha temporária
 * aparece aqui e em nenhum outro lugar: com ela na tela, só "Concluir" fecha.
 */
export function DialogoDaConta({ acao }: { acao: AcaoDaConta }) {
  const anunciar = useAnunciar();
  const mudar = useMudarContas();
  const [aberto, setAberto] = useState(true);
  const [temporaria, setTemporaria] = useState<Temporaria | null>(null);
  const [nova, setNova] = useState({ nome: acao.tipo === "renomear" ? acao.conta.nome : "", usuario: "" });
  /** O que estava escrito no último envio: o que foi recusado vale enquanto o campo tem aquele texto. */
  const [enviada, setEnviada] = useState<typeof nova | null>(null);
  const idDaFalha = useId();
  const formulario = useRef<HTMLFormElement>(null);
  const criando = acao.tipo === "criar";
  const renomeando = acao.tipo === "renomear";
  const { titulo, descricao, acao: rotulo, indo } = TEXTOS[acao.tipo];
  const esperando = mudar.isPending || !aberto;

  const falha = mudar.error && !sessaoExpirou(mudar.error) ? lerFalha(mudar.error, acao.tipo) : null;
  const daApi = (campo: "nome" | "usuario") => (falha?.campo === campo ? falha.porque : null);
  const erroDoNome = enviada?.nome === nova.nome ? (problemaDoNome(nova.nome) ?? daApi("nome")) : null;
  const erroDoUsuario =
    enviada?.usuario === nova.usuario ? (problemaDoUsuario(nova.usuario.trim()) ?? daApi("usuario")) : null;

  const focarEm = (nome: keyof typeof nova) => {
    const campo = formulario.current?.elements.namedItem(nome);
    if (campo instanceof HTMLElement) campo.focus();
  };
  // Depois de o motivo aparecer no campo: é com ele que o leitor de tela o lê quando o foco chega.
  const aoFalhar = useEffectEvent(() => {
    if (falha?.campo) focarEm(falha.campo);
  });
  useEffect(() => {
    if (mudar.error) aoFalhar();
  }, [mudar.error]);

  function aoEnviar(evento: FormEvent<HTMLFormElement>) {
    evento.preventDefault();
    if (esperando) return;
    const nome = nova.nome.trim();
    const pessoa = criando ? { nome, usuario: nova.usuario.trim() } : acao.conta;
    if (criando || renomeando) {
      setEnviada(nova);
      if (problemaDoNome(nome)) return focarEm("nome");
      if (criando && problemaDoUsuario(pessoa.usuario)) return focarEm("usuario");
    }
    if (renomeando && nome === acao.conta.nome) return setAberto(false);
    const pedido: PedidoDeConta =
      acao.tipo === "criar"
        ? { tipo: "criar", nova: pessoa }
        : acao.tipo === "renomear"
          ? { ...acao, nome }
          : acao;
    mudar.pedir(pedido, ({ senha_temporaria, expira_em }) => {
      if (senha_temporaria !== undefined && expira_em !== undefined)
        return setTemporaria({ senha_temporaria, expira_em, nome: pessoa.nome, usuario: pessoa.usuario });
      setAberto(false);
      const feito = FEITO[acao.tipo];
      if (feito) anunciar(feito);
    });
  }

  return (
    <AlertDialog.Root open={aberto} onOpenChange={() => !mudar.isPending && !temporaria && setAberto(false)}>
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="fixed inset-0 z-50 grid grid-cols-[minmax(0,1fr)] place-items-center overflow-y-auto bg-scrim p-4 data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in">
          <AlertDialog.Content
            onOpenAutoFocus={(evento) => {
              if (!criando && !renomeando) return;
              evento.preventDefault();
              if (!(evento.currentTarget instanceof HTMLElement)) return;
              const campo = evento.currentTarget.querySelector("input");
              campo?.focus();
              campo?.select();
            }}
            onCloseAutoFocus={(evento) => {
              evento.preventDefault();
              document.getElementById(criando ? ID_DO_NOVO : idDasOpcoes(acao.conta))?.focus();
            }}
            className="flex w-full max-w-dialogo flex-col gap-4 rounded-lg bg-overlay p-5 shadow-overlay outline-none data-[state=closed]:animate-fade-out data-[state=open]:animate-pop-in"
          >
            <div className="flex flex-col gap-1.5">
              <AlertDialog.Title className="text-lg font-semibold text-fg-strong">
                {temporaria ? (criando ? "Conta criada" : "Senha redefinida") : titulo}
              </AlertDialog.Title>
              <AlertDialog.Description className="text-sm wrap-anywhere text-fg-muted">
                {temporaria
                  ? `Passe esta senha a ${temporaria.nome}, que entra com o usuário ${temporaria.usuario} e cria a própria. A senha só aparece agora e vale até ${DATA.format(new Date(temporaria.expira_em))}.`
                  : descricao(criando ? nova : acao.conta)}
              </AlertDialog.Description>
            </div>
            {temporaria ? (
              <Repassar senha={temporaria.senha_temporaria} aoConcluir={() => setAberto(false)} />
            ) : (
              <form
                ref={formulario}
                aria-label={titulo}
                method="post"
                onSubmit={aoEnviar}
                className="flex flex-col gap-3"
              >
                {criando || renomeando ? (
                  <Campo
                    rotulo="Nome"
                    name="nome"
                    autoComplete="off"
                    required
                    // Só espaços não é um nome: a API também recusa.
                    pattern=".*\S.*"
                    title="Escreva o nome da pessoa."
                    maxLength={120}
                    erro={erroDoNome}
                    value={nova.nome}
                    onChange={({ target }) => setNova({ ...nova, nome: target.value })}
                  />
                ) : null}
                {criando ? (
                  <Campo
                    rotulo="Usuário"
                    name="usuario"
                    autoComplete="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    required
                    ajuda={FORMATO}
                    erro={erroDoUsuario}
                    linhasDaAjuda={2}
                    value={nova.usuario}
                    onChange={({ target }) => setNova({ ...nova, usuario: target.value })}
                  />
                ) : null}
                <p id={idDaFalha} role="alert" className="text-sm text-danger empty:sr-only">
                  {falha?.campo === null ? falha.porque : null}
                </p>
                <div className="flex justify-end gap-2">
                  <AlertDialog.Cancel asChild>
                    <Botao className={NO_TOQUE} aria-disabled={esperando}>
                      Voltar
                    </Botao>
                  </AlertDialog.Cancel>
                  <Botao
                    type="submit"
                    variante={acao.tipo === "desativar" ? "perigo" : "primario"}
                    className={NO_TOQUE}
                    aria-disabled={esperando}
                    aria-busy={mudar.isPending}
                  >
                    {mudar.isPending ? indo : rotulo}
                  </Botao>
                </div>
              </form>
            )}
          </AlertDialog.Content>
        </AlertDialog.Overlay>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

function Repassar({ senha, aoConcluir }: { senha: string; aoConcluir: () => void }) {
  const anunciar = useAnunciar();
  const campo = useRef<HTMLInputElement>(null);
  const [copia, setCopia] = useState<"recente" | "negada" | null>(null);

  useEffect(() => {
    if (copia !== "recente") return;
    const espera = setTimeout(() => setCopia(null), COPIADA_MS);
    return () => clearTimeout(espera);
  }, [copia]);

  async function copiar() {
    try {
      await navigator.clipboard.writeText(senha);
      setCopia("recente");
      anunciar("Senha copiada.");
    } catch {
      campo.current?.focus();
      campo.current?.select();
      setCopia("negada");
    }
  }

  return (
    <>
      <Campo
        ref={campo}
        rotulo="Senha temporária"
        readOnly
        autoFocus
        value={senha}
        className="font-mono"
        onFocus={({ currentTarget }) => currentTarget.select()}
      />
      <p role="alert" className="text-sm text-danger empty:sr-only">
        {copia === "negada"
          ? "Não foi possível copiar. A senha está selecionada: use o atalho de copiar do teclado."
          : null}
      </p>
      <div className="flex justify-end gap-2">
        <Botao className={NO_TOQUE} onClick={aoConcluir}>
          Concluir
        </Botao>
        <Botao variante="primario" className={NO_TOQUE} onClick={() => void copiar()}>
          {copia === "recente" ? <IconeFeito /> : <IconeCopiar />}
          {copia === "recente" ? "Copiada" : "Copiar senha"}
        </Botao>
      </div>
    </>
  );
}
