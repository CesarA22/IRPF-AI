"use client";

import Link from "next/link";
import { useState } from "react";
import { BarraSuperior } from "@/components/shell/barra-superior";
import { Botao } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { Estado } from "@/components/ui/estado";
import { IconeFeito, IconeFechar, IconeOpcoes, IconeRenomear, IconeSenha } from "@/components/ui/icones";
import { Menu, type AcaoDoMenu } from "@/components/ui/menu";
import { Selo } from "@/components/ui/selo";
import { useContas } from "@/lib/api/contas";
import { useSessao } from "@/lib/api/sessao";
import type { Conta } from "@/lib/api/tipos";
import { cx } from "@/lib/cx";
import { DATA, DialogoDaConta, idDasOpcoes, ID_DO_NOVO, type AcaoDaConta } from "./dialogo-da-conta";

/** A altura é a da linha com o prazo da senha: mudar a situação não move as outras. */
const CELULA = "h-15 border-b border-line-subtle py-2 pr-3 align-middle";
const CABECALHO = "border-b border-line py-2 pr-3 text-left text-xs font-medium text-fg-subtle";
/** O último acesso é o que menos importa: na tela estreita, ele dá o lugar aos outros. */
const SO_NA_LARGA = "max-md:hidden";

/** As contas de quem usa o assistente. Só o admin chega aqui: para os outros, a página não existe. */
export function TelaUsuarios() {
  const sessao = useSessao();
  const admin = sessao.data?.papel === "admin" && !sessao.data.troca_de_senha_obrigatoria;
  const contas = useContas(admin);
  /** O diálogo continua na página enquanto sai. */
  const [aberto, setAberto] = useState<{ vez: number; acao: AcaoDaConta } | null>(null);
  const abrir = (acao: AcaoDaConta) => setAberto((antes) => ({ vez: (antes?.vez ?? 0) + 1, acao }));

  // Até a sessão dizer quem é, nada aqui conta que a página existe: nem o título, nem o que falhou.
  if (sessao.data === undefined) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <BarraSuperior />
        {sessao.isError ? (
          <Estado titulo="Não foi possível abrir a página" descricao="Confira a conexão e tente de novo.">
            <Botao onClick={() => void sessao.refetch()}>Tentar de novo</Botao>
          </Estado>
        ) : (
          <main aria-busy className="mx-auto w-full max-w-reading px-4 pt-4 md:px-6">
            <Esqueleto className="h-8 w-full" />
          </main>
        )}
      </div>
    );
  }

  if (sessao.data.papel !== "admin") {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <BarraSuperior />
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

  const falhou = contas.isError && contas.data === undefined;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <BarraSuperior titulo={<h1 className="truncate text-base font-medium text-fg-strong">Usuários</h1>} />
      {falhou ? (
        <Estado titulo="Não foi possível carregar os usuários" descricao="Confira a conexão e tente de novo.">
          <Botao onClick={() => void contas.refetch()}>Tentar de novo</Botao>
        </Estado>
      ) : (
        <main className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-reading px-4 pt-4 pb-10 md:px-6">
            <div className="flex items-center justify-between gap-4">
              <p className="text-sm text-fg-muted">
                Cada pessoa entra com a própria conta e só vê as próprias conversas.
              </p>
              <Botao
                id={ID_DO_NOVO}
                variante="primario"
                className="pointer-coarse:h-10"
                disabled={!admin}
                onClick={() => abrir({ tipo: "criar" })}
              >
                Novo usuário
              </Botao>
            </div>
            <table className="mt-4 w-full table-fixed border-separate border-spacing-0 text-sm">
              <caption className="sr-only">Contas do assistente</caption>
              <thead>
                <tr>
                  <th scope="col" className={CABECALHO}>
                    Nome
                  </th>
                  <th scope="col" className={cx(CABECALHO, "w-36 sm:w-48")}>
                    Situação
                  </th>
                  <th scope="col" className={cx(CABECALHO, SO_NA_LARGA, "w-40")}>
                    Último acesso
                  </th>
                  <th scope="col" className={cx(CABECALHO, "w-10 pr-0")}>
                    <span className="sr-only">Opções</span>
                  </th>
                </tr>
              </thead>
              <tbody aria-busy={contas.data === undefined}>
                {contas.data === undefined
                  ? [0, 1, 2].map((linha) => (
                      <tr key={linha}>
                        <td colSpan={4} className={CELULA}>
                          <Esqueleto className="h-9 w-full" />
                        </td>
                      </tr>
                    ))
                  : contas.data.map((conta) => (
                      <LinhaDaConta
                        key={conta.id}
                        conta={conta}
                        propria={conta.id === sessao.data.id}
                        aoEscolher={abrir}
                      />
                    ))}
              </tbody>
            </table>
          </div>
        </main>
      )}
      {aberto ? <DialogoDaConta key={aberto.vez} acao={aberto.acao} /> : null}
    </div>
  );
}

interface PropsDaLinha {
  conta: Conta;
  /** A de quem está olhando: dela, aqui só se muda o nome. A senha tem outro lugar, e ninguém desativa a si mesmo. */
  propria: boolean;
  aoEscolher: (acao: AcaoDaConta) => void;
}

function LinhaDaConta({ conta, propria, aoEscolher }: PropsDaLinha) {
  const { nome, usuario, papel, ativa, ultimo_acesso_em: acesso } = conta;
  const renomear: AcaoDoMenu = {
    rotulo: "Editar nome",
    icone: <IconeRenomear />,
    aoEscolher: () => aoEscolher({ tipo: "renomear", conta }),
  };
  const redefinir: AcaoDoMenu = {
    rotulo: "Redefinir senha",
    icone: <IconeSenha />,
    aoEscolher: () => aoEscolher({ tipo: "redefinir", conta }),
  };
  const desativar: AcaoDoMenu = {
    rotulo: "Desativar",
    icone: <IconeFechar />,
    perigo: true,
    aoEscolher: () => aoEscolher({ tipo: "desativar", conta }),
  };
  const reativar: AcaoDoMenu = {
    rotulo: "Reativar",
    icone: <IconeFeito />,
    aoEscolher: () => aoEscolher({ tipo: "reativar", conta }),
  };
  return (
    <tr>
      <td className={CELULA}>
        <div className="flex min-w-0 items-center gap-2">
          <span className={cx("truncate", ativa ? "text-fg" : "text-fg-muted")}>{nome}</span>
          {papel === "admin" ? <Selo>Admin</Selo> : null}
          {propria ? <span className="shrink-0 text-fg-subtle max-sm:sr-only">Você</span> : null}
        </div>
        <span className="block truncate font-mono text-xs text-fg-subtle">{usuario}</span>
      </td>
      <td className={CELULA}>
        <Situacao conta={conta} />
      </td>
      <td className={cx(CELULA, SO_NA_LARGA, "text-fg-muted")}>
        {acesso ? DATA.format(new Date(acesso)) : "Ainda não entrou"}
      </td>
      <td className={cx(CELULA, "pr-0")}>
        <Menu
          gatilho={
            <button
              id={idDasOpcoes(conta)}
              type="button"
              aria-label={`Opções de ${nome}`}
              className="flex size-8 items-center justify-center rounded-sm text-fg-subtle transition-colors hover:bg-hover hover:text-fg-strong data-[state=open]:bg-active data-[state=open]:text-fg-strong pointer-coarse:size-10"
            >
              <IconeOpcoes />
            </button>
          }
          acoes={[renomear, ...(propria ? [] : ativa ? [redefinir, desativar] : [reativar])]}
        />
      </td>
    </tr>
  );
}

function Situacao({ conta }: { conta: Conta }) {
  if (!conta.ativa) return <Selo>Desativada</Selo>;
  if (!conta.troca_de_senha_obrigatoria) return <span className="text-fg-muted">Ativa</span>;
  const ate = conta.senha_temporaria_expira_em;
  return (
    <>
      <Selo tom="aviso">Senha temporária</Selo>
      {ate ? (
        <span className="mt-0.5 block text-xs text-fg-subtle">até {DATA.format(new Date(ate))}</span>
      ) : null}
    </>
  );
}
