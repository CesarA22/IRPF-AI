"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Botao } from "@/components/ui/botao";
import { Campo } from "@/components/ui/campo";
import { Dialogo } from "@/components/ui/dialogo";
import { IconeCompartilhar, IconeCopiar, IconeFeito } from "@/components/ui/icones";
import { sessaoExpirou } from "@/lib/api/cliente";
import { enderecoPublico, useCompartilhar, useRevogarLink } from "@/lib/api/compartilhamento";
import type { Conversa } from "@/lib/api/tipos";

const DATA = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeStyle: "short" });

/** No toque, os botões do diálogo têm 40 px de altura, como os de ícone. */
const NO_TOQUE = "pointer-coarse:h-10";

/** Por quanto tempo o botão de copiar mostra que copiou. */
const COPIADO_MS = 2000;

type Alvo = "criar" | "copiar" | "revogar" | "voltar";

const AVISOS = {
  criado: "Link criado.",
  copiado: "Link copiado.",
  "nao-copiado": "Não foi possível copiar. O link está selecionado: use o atalho de copiar do teclado.",
  revogado: "Link revogado. Ele não abre mais.",
} as const;

/**
 * O link público somente leitura da conversa: criar, copiar e revogar. Só quem está na conversa
 * (o dono) vê este diálogo. Nada muda na tela antes de a API responder: o link só aparece quando
 * existe, e só some quando foi revogado de verdade.
 */
export function Compartilhar({ conversa }: { conversa: Conversa }) {
  const [aberto, setAberto] = useState(false);
  const [confirmando, setConfirmando] = useState(false);
  const [aviso, setAviso] = useState<keyof typeof AVISOS | null>(null);
  const [copiado, setCopiado] = useState(false);
  const criar = useCompartilhar(conversa.id);
  const revogar = useRevogarLink(conversa.id);
  const idDaPergunta = useId();

  const botoes = {
    criar: useRef<HTMLButtonElement>(null),
    copiar: useRef<HTMLButtonElement>(null),
    revogar: useRef<HTMLButtonElement>(null),
    voltar: useRef<HTMLButtonElement>(null),
  };
  const campo = useRef<HTMLInputElement>(null);
  /** O botão que recebe o foco assim que estiver na tela: cada passo troca os controles. */
  const proximoFoco = useRef<Alvo | null>(null);
  useEffect(() => {
    const alvo = proximoFoco.current && botoes[proximoFoco.current].current;
    if (!alvo) return;
    alvo.focus();
    proximoFoco.current = null;
  });

  useEffect(() => {
    if (!copiado) return;
    const espera = setTimeout(() => setCopiado(false), COPIADO_MS);
    return () => clearTimeout(espera);
  }, [copiado]);

  const link = conversa.compartilhamento;
  const temResposta = conversa.mensagens.some((mensagem) => mensagem.papel === "assistant");
  const mudouDepois = link !== null && Date.parse(conversa.atualizada_em) > Date.parse(link.criado_em);

  function mudar(abrir: boolean) {
    setAberto(abrir);
    if (!abrir) return;
    // Cada abertura começa do começo: sem a confirmação nem os avisos da vez anterior.
    setConfirmando(false);
    setAviso(null);
    setCopiado(false);
    proximoFoco.current = null;
    criar.reset();
    revogar.reset();
  }

  function focarAoAbrir(evento: Event) {
    const alvo = (link ? botoes.copiar : botoes.criar).current;
    if (!alvo || alvo.disabled) return;
    evento.preventDefault();
    alvo.focus();
  }

  function criarLink() {
    if (criar.isPending) return;
    setAviso(null);
    criar.mutate(undefined, {
      onSuccess: () => {
        setAviso("criado");
        proximoFoco.current = "copiar";
      },
    });
  }

  async function copiar(endereco: string) {
    try {
      await navigator.clipboard.writeText(endereco);
      setCopiado(true);
      setAviso("copiado");
    } catch {
      // Sem permissão ou fora de contexto seguro: o link fica selecionado, a um atalho de distância.
      campo.current?.focus();
      campo.current?.select();
      setAviso("nao-copiado");
    }
  }

  function revogarLink() {
    if (revogar.isPending) return;
    revogar.mutate(undefined, {
      onSuccess: () => {
        setConfirmando(false);
        setAviso("revogado");
        proximoFoco.current = "criar";
      },
    });
  }

  function passo() {
    if (link === null) {
      return (
        <div className="flex flex-col gap-4">
          <p className="text-base text-fg">
            O link mostra a conversa como ela está agora. O que for perguntado depois não entra nele.
          </p>
          {temResposta ? null : (
            <p className="text-sm text-fg-muted">Esta conversa ainda não tem resposta para compartilhar.</p>
          )}
          {criar.isError && !sessaoExpirou(criar.error) ? (
            <p role="alert" className="text-sm text-danger">
              Não foi possível criar o link. Tente de novo.
            </p>
          ) : null}
          <div className="flex justify-end">
            <Botao
              ref={botoes.criar}
              variante="primario"
              className={NO_TOQUE}
              disabled={!temResposta}
              aria-busy={criar.isPending}
              onClick={criarLink}
            >
              {criar.isPending ? "Criando link…" : "Criar link"}
            </Botao>
          </div>
        </div>
      );
    }

    if (confirmando) {
      return (
        <div role="group" aria-labelledby={idDaPergunta} className="flex animate-fade-in flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <h3 id={idDaPergunta} className="text-base font-medium text-fg-strong">
              Revogar o link?
            </h3>
            <p className="text-sm text-fg-muted">
              Quem tiver o link deixa de ver a conversa na hora. Não dá para desfazer: um link novo terá outro
              endereço.
            </p>
          </div>
          {revogar.isError && !sessaoExpirou(revogar.error) ? (
            <p role="alert" className="text-sm text-danger">
              Não foi possível revogar. O link pode continuar no ar. Tente de novo.
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <Botao
              ref={botoes.voltar}
              className={NO_TOQUE}
              onClick={() => {
                setConfirmando(false);
                proximoFoco.current = "revogar";
              }}
            >
              Voltar
            </Botao>
            <Botao variante="perigo" className={NO_TOQUE} aria-busy={revogar.isPending} onClick={revogarLink}>
              {revogar.isPending ? "Revogando…" : "Revogar link"}
            </Botao>
          </div>
        </div>
      );
    }

    const endereco = enderecoPublico(link.token, window.location.origin);
    return (
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-1.5">
          <Campo
            ref={campo}
            rotulo="Link público"
            readOnly
            value={endereco}
            className="font-mono"
            onFocus={(evento) => evento.currentTarget.select()}
          />
          <p className="text-sm text-fg-muted">
            Criado em {DATA.format(new Date(link.criado_em))}.
            {mudouDepois
              ? " A conversa mudou depois disso, e o link continua mostrando a versão daquele momento. Para compartilhar a atual, revogue este link e crie outro."
              : null}
          </p>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Botao
            ref={botoes.revogar}
            variante="quieto"
            className={NO_TOQUE}
            onClick={() => {
              setConfirmando(true);
              setAviso(null);
              proximoFoco.current = "voltar";
            }}
          >
            Revogar link
          </Botao>
          <Botao
            ref={botoes.copiar}
            variante="primario"
            className={NO_TOQUE}
            onClick={() => void copiar(endereco)}
          >
            {copiado ? <IconeFeito /> : <IconeCopiar />}
            {copiado ? "Copiado" : "Copiar link"}
          </Botao>
        </div>
      </div>
    );
  }

  return (
    <Dialogo
      aberto={aberto}
      aoMudar={mudar}
      aoAbrir={focarAoAbrir}
      titulo="Compartilhar conversa"
      descricao="Quem tiver o link vê uma cópia somente leitura, sem entrar no sistema. As perguntas aparecem resumidas, e nomes, documentos e números longos são ocultados."
      gatilho={
        <Botao variante="quieto" tamanho="sm" className="max-sm:size-10 max-sm:px-0">
          <IconeCompartilhar />
          <span className="max-sm:sr-only">Compartilhar</span>
        </Botao>
      }
    >
      {passo()}
      {/* Sempre na tela, para o leitor de tela anunciar o que entra nele. */}
      <p role="status" className="text-sm text-fg-muted empty:hidden">
        {aviso === null ? null : AVISOS[aviso]}
      </p>
    </Dialogo>
  );
}
