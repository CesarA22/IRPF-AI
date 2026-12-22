"use client";

import { IconeAjuda, IconeAlerta, IconeVerificada } from "@/components/ui/icones";
import { Selo } from "@/components/ui/selo";
import type { MensagemAssistente, MensagemUsuario } from "@/lib/api/tipos";
import { Marcadores, type IndiceDeFontes } from "./marcadores";
import { MOTIVO_DA_ABSTENCAO, formatarConfianca, mensagemDoErro, nivelDeConfianca } from "./rotulos";
import { TabelaDeDados } from "./tabela-de-dados";
import { TextoComCodigos } from "./texto-com-codigos";

export function MensagemDoUsuario({ mensagem }: { mensagem: MensagemUsuario }) {
  const semResposta = mensagem.estado === "erro" || mensagem.estado === "interrompida";
  return (
    <div className="flex flex-col items-end gap-2">
      <h2 className="sr-only">Você perguntou</h2>
      <p className="max-w-[85%] rounded-lg bg-raised px-4 py-2.5 text-md break-words whitespace-pre-wrap text-fg">
        {mensagem.conteudo}
      </p>
      {semResposta ? (
        <p role="status" className="flex max-w-[85%] items-start gap-2 text-sm text-danger">
          <IconeAlerta className="mt-0.5 shrink-0" />
          {mensagem.estado === "interrompida"
            ? "A resposta foi interrompida antes de terminar."
            : mensagemDoErro(mensagem.erro_codigo)}
        </p>
      ) : null}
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
            <p className="text-md text-fg-muted">{mensagem.conteudo}</p>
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
