"use client";

import { Botao } from "@/components/ui/botao";
import { IconeAjuda, IconeAlerta, IconeVerificada } from "@/components/ui/icones";
import { Selo } from "@/components/ui/selo";
import type { MensagemAssistente, MensagemUsuario } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import type { MotivoDaInterrupcao } from "@/lib/chat/turno";
import { cx } from "@/lib/cx";
import { Marcadores, type IndiceDeFontes } from "./marcadores";
import {
  MOTIVO_DA_ABSTENCAO,
  formatarConfianca,
  mensagemDaInterrupcao,
  mensagemDoErro,
  nivelDeConfianca,
} from "./rotulos";
import { TabelaDeDados } from "./tabela-de-dados";
import { TextoComCodigos } from "./texto-com-codigos";

interface PropsDaPergunta {
  mensagem: MensagemUsuario;
  /** Por que o turno desta aba parou. Sem ele (pergunta que veio da API), o aviso é o genérico. */
  motivo?: MotivoDaInterrupcao;
  /** Repete o turno. Só vem quando a repetição pode resolver. */
  aoTentarDeNovo?: () => void;
}

export function MensagemDoUsuario({ mensagem, motivo, aoTentarDeNovo }: PropsDaPergunta) {
  const semResposta = mensagem.estado === "erro" || mensagem.estado === "interrompida";
  // Parar é uma escolha da pessoa, e não um defeito: o aviso não leva a cor nem o ícone de erro.
  const escolha = mensagem.estado === "interrompida" && motivo === "usuario";
  return (
    <div className="flex flex-col items-end gap-2">
      <h2 className="sr-only">Você perguntou</h2>
      <p className="max-w-[85%] rounded-lg bg-raised px-4 py-2.5 text-md break-words whitespace-pre-wrap text-fg">
        {textoLegivel(mensagem.conteudo)}
      </p>
      {/* A região do aviso já espera a resposta, vazia: o leitor de tela anuncia o que entra nela. */}
      {mensagem.estado === "respondida" ? null : (
        <div className={semResposta ? "flex max-w-[85%] flex-col items-end gap-2" : "sr-only"}>
          <p
            role="status"
            className={cx("flex items-start gap-2 text-sm", escolha ? "text-fg-muted" : "text-danger")}
          >
            {semResposta ? (
              <>
                {escolha ? null : <IconeAlerta className="mt-0.5 shrink-0" />}
                {mensagem.estado === "erro"
                  ? mensagemDoErro(mensagem.erro_codigo)
                  : mensagemDaInterrupcao(motivo)}
              </>
            ) : null}
          </p>
          {aoTentarDeNovo ? (
            <Botao tamanho="sm" onClick={aoTentarDeNovo}>
              Tentar de novo
            </Botao>
          ) : null}
        </div>
      )}
    </div>
  );
}

interface PropsDaResposta {
  mensagem: MensagemAssistente;
  /** Ref destacada no painel de fontes, quando o painel mostra as fontes desta resposta. */
  refEmFoco: string | null;
  /** Abre o painel de fontes desta resposta; com `ref`, já leva até ela. */
  aoAbrirFontes: (ref?: string) => void;
}

export function Resposta({ mensagem, refEmFoco, aoAbrirFontes }: PropsDaResposta) {
  const posicoes = new Map(mensagem.citacoes.map((citacao, i) => [citacao.ref, i + 1]));
  const labels = new Map(mensagem.citacoes.map((citacao) => [citacao.ref, citacao.label]));
  const indice: IndiceDeFontes = {
    numero: (ref) => posicoes.get(ref) ?? null,
    label: (ref) => labels.get(ref) ?? "",
  };
  const temProposto = mensagem.afirmacoes.some((a) => a.sinalizacoes.includes("proposto"));

  if (mensagem.abstencao) {
    return (
      <article aria-label="Resposta do assistente" className="flex flex-col gap-3">
        <div className="flex gap-3 rounded-md border border-line bg-raised px-4 py-3">
          <IconeAjuda className="mt-0.5 shrink-0 text-fg-subtle" tamanho={20} />
          <div className="flex min-w-0 flex-col gap-1">
            <h2 className="text-base font-semibold text-fg-strong">Não sei responder com segurança</h2>
            <p className="text-md text-fg-muted">
              <TextoComCodigos texto={mensagem.conteudo} />
            </p>
            <p className="pt-1 text-xs text-fg-subtle">Motivo: {MOTIVO_DA_ABSTENCAO[mensagem.abstencao]}.</p>
          </div>
        </div>
      </article>
    );
  }

  return (
    <article aria-label="Resposta do assistente" className="flex flex-col gap-5">
      <h2 className="sr-only">Resposta</h2>
      <ul className="flex flex-col gap-2 text-md text-fg">
        {mensagem.afirmacoes.map((afirmacao, n) => (
          <li key={n} className="flex gap-3">
            <span aria-hidden className="mt-2.5 size-1 shrink-0 rounded-full bg-fg-disabled" />
            <p className="min-w-0">
              <TextoComCodigos texto={afirmacao.texto} />
              {afirmacao.sinalizacoes.includes("proposto") ? (
                <Selo tom="aviso" className="ml-2 align-[0.0625rem]">
                  proposto
                </Selo>
              ) : null}
              <Marcadores
                refs={afirmacao.citacoes}
                indice={indice}
                refEmFoco={refEmFoco}
                aoAbrir={aoAbrirFontes}
              />
            </p>
          </li>
        ))}
      </ul>

      {mensagem.tabelas.map((tabela) => (
        <TabelaDeDados
          key={tabela.titulo}
          tabela={tabela}
          aoAbrirFontes={(refs) => aoAbrirFontes(refs.find((ref) => !ref.startsWith("Consulta:")) ?? refs[0])}
        />
      ))}

      {temProposto ? (
        <p className="text-sm text-fg-subtle">
          Itens marcados como proposto ainda não foram aprovados pelo escritório.
        </p>
      ) : null}

      <footer className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-subtle">
        <span className="inline-flex items-center gap-1.5 text-success">
          <IconeVerificada tamanho={14} />
          Verificada
        </span>
        <span aria-hidden className="text-fg-disabled">
          ·
        </span>
        <span title="A menor confiança entre as afirmações, depois da verificação.">
          Confiança {nivelDeConfianca(mensagem.confianca)}{" "}
          <span className="tabular-nums">{formatarConfianca(mensagem.confianca)}</span>
        </span>
        <span aria-hidden className="text-fg-disabled">
          ·
        </span>
        <button
          type="button"
          onClick={() => aoAbrirFontes()}
          className="rounded-xs text-accent underline-offset-2 hover:text-accent-strong hover:underline"
        >
          {mensagem.citacoes.length} {mensagem.citacoes.length === 1 ? "fonte" : "fontes"}
        </button>
      </footer>
    </article>
  );
}
