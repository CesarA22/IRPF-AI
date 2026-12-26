"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { Fragment, memo, useEffect, useEffectEvent, useRef, useState } from "react";
import { useAnunciar } from "@/components/shell/anuncios";
import { BarraSuperior } from "@/components/shell/barra-superior";
import { Botao, BotaoIcone } from "@/components/ui/botao";
import { Esqueleto } from "@/components/ui/esqueleto";
import { Estado } from "@/components/ui/estado";
import { IconeFontes, IconeNovaConversa } from "@/components/ui/icones";
import { Selo } from "@/components/ui/selo";
import { ErroApi } from "@/lib/api/cliente";
import { useConversa } from "@/lib/api/conversas";
import type { Conversa, Mensagem, MensagemAssistente, MensagemUsuario } from "@/lib/api/tipos";
import { conferirComALista, reler } from "@/lib/chat/cache";
import { tituloLegivel } from "@/lib/chat/cpf";
import { useChegada, useConversador, useExcluidas, useTurnoDaConversa } from "@/lib/chat/provedor";
import {
  comDeixadas,
  deixarPergunta,
  emAndamento,
  mensagensVisiveis,
  reenviavel,
  type MotivoDaInterrupcao,
  type PerguntaDeixada,
} from "@/lib/chat/turno";
import { Andamento, Etapa } from "./andamento";
import { Compartilhar } from "./compartilhar";
import { Composer, type ControleDoComposer } from "./composer";
import { MensagemDoUsuario, Resposta } from "./mensagens";
import { PainelFontes } from "./painel-fontes";
import { motivoSemResposta } from "./rotulos";

const LINK_BOTAO =
  "inline-flex h-8 items-center rounded-sm border border-line bg-raised px-3 text-base font-medium text-fg transition-colors hover:bg-hover";

export function ConversaCarregando() {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <BarraSuperior titulo={<Esqueleto className="h-3.5 w-52" />} />
      <div role="status" aria-label="Carregando conversa" className="relative min-h-0 flex-1 overflow-hidden">
        <div className="mx-auto flex w-full max-w-reading flex-col gap-8 px-4 py-6 md:px-6">
          <Esqueleto className="h-11 w-3/5 self-end rounded-lg" />
          <div className="flex flex-col gap-3">
            <Esqueleto className="h-3.5 w-11/12" />
            <Esqueleto className="h-3.5 w-4/5" />
            <Esqueleto className="h-3.5 w-10/12" />
            <Esqueleto className="mt-3 h-40 w-full rounded-md" />
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * A chave de uma mensagem na tela. O id não serve: a mensagem do turno local tem um id provisório,
 * que a releitura troca pelo da API. O turno e o papel não mudam, e a mensagem segue montada.
 */
const chaveDe = (mensagem: Mensagem) => `${mensagem.turno_id}:${mensagem.papel}`;

/** A parte do elemento que está dentro da área de rolagem. */
function aparece(elemento: HTMLElement, area: HTMLElement): boolean {
  const dele = elemento.getBoundingClientRect();
  const dela = area.getBoundingClientRect();
  return dele.bottom > dela.top && dele.top < dela.bottom;
}

/** Painel de fontes: de qual resposta, e qual ref está em destaque. */
interface FontesAbertas {
  chave: string;
  ref: string | null;
}

// Uma mensagem só é redesenhada quando ela muda. Numa conversa longa, redesenhar todas a cada tecla
// e a cada evento da resposta em andamento atrasa a digitação. As mensagens que não mudaram mantêm
// a mesma referência no cache, mesmo depois da releitura.
const PerguntaDaConversa = memo(MensagemDoUsuario);

const RespostaDaConversa = memo(function RespostaDaConversa({
  mensagem,
  refEmFoco,
  aoAbrirFontes,
}: {
  mensagem: MensagemAssistente;
  refEmFoco: string | null;
  /** Precisa ser sempre a mesma função: uma nova a cada desenho da tela anula o `memo`. */
  aoAbrirFontes: (fontes: FontesAbertas) => void;
}) {
  return (
    <Resposta
      mensagem={mensagem}
      refEmFoco={refEmFoco}
      aoAbrirFontes={(ref) => aoAbrirFontes({ chave: chaveDe(mensagem), ref: ref ?? null })}
    />
  );
});

interface Props {
  id: string;
  /** A conversa lida no servidor junto com a página. Sem ela, a tela busca no navegador. */
  inicial?: Conversa | null;
}

export function TelaConversa({ id, inicial }: Props) {
  const queryClient = useQueryClient();
  // Só ao montar: daí em diante, a conversa é a do cache.
  const [daPagina] = useState(() => (inicial ? conferirComALista(queryClient, inicial) : null));
  const excluida = useExcluidas().has(id);
  const conversa = useConversa(id, daPagina?.conversa, { excluida });
  useEffect(() => {
    if (daPagina?.emDuvida) reler(queryClient, id);
  }, [daPagina, queryClient, id]);
  const conversador = useConversador();
  const chegada = useChegada();
  const anunciar = useAnunciar();
  const turno = useTurnoDaConversa(id);
  const [rascunho, setRascunho] = useState("");
  const [fontes, setFontes] = useState<FontesAbertas | null>(null);
  /**
   * O turno que esta visita acompanha: a pergunta enviada daqui, ou a que trouxe a pessoa até aqui
   * (a primeira, enviada da tela inicial). Ela pode ter terminado antes de esta tela montar, e só o
   * aviso da tela inicial diz qual é. Ele vale uma vez, mesmo que seja de outra conversa: é lido
   * aqui e só esquecido depois de a tela entrar, para uma renderização descartada não gastá-lo.
   */
  const [acompanhado, setAcompanhado] = useState(() => {
    const chegou = conversador.daConversa(id);
    return chegou !== null && emAndamento(chegou) ? chegou.turnoId : chegada.turnoDoEnvio(id);
  });
  useEffect(() => chegada.esquecer(), [chegada]);
  // Quem chega pelo envio da pergunta estava escrevendo: o foco continua no campo.
  const [chegouPerguntando] = useState(acompanhado !== null);
  /**
   * As perguntas que pararam e deram lugar a outra nesta visita. Sem isto, ao enviar outra, a que não
   * chegou à API sumiria da tela, e o aviso da interrompida mudaria de texto e de cor.
   */
  const [deixadas, setDeixadas] = useState<readonly PerguntaDeixada[]>([]);
  const area = useRef<HTMLElement>(null);
  const pergunta = useRef<HTMLDivElement>(null);
  const composer = useRef<ControleDoComposer>(null);

  const andando = turno !== null && emAndamento(turno) ? turno : null;
  // O turno desta aba que parou: é dele o motivo da interrupção e a nova tentativa.
  const parado = andando === null ? turno : null;
  const mensagens = comDeixadas(mensagensVisiveis(conversa.data?.mensagens ?? [], turno), deixadas);
  const respondido = mensagens.some((m) => m.papel === "assistant" && m.turno_id === acompanhado);
  const perguntaAcompanhada = mensagens.find(
    (m): m is MensagemUsuario => m.papel === "user" && m.turno_id === acompanhado,
  );

  function motivoDe(turnoId: string): MotivoDaInterrupcao | undefined {
    if (parado?.turnoId === turnoId && parado.fase === "interrompida") return parado.motivo;
    return deixadas.find(({ mensagem }) => mensagem.turno_id === turnoId)?.motivo;
  }

  // O leitor de tela ouve o desfecho da pergunta acompanhada, uma vez por tentativa. O que já estava
  // na conversa não é anunciado, nem o que ficou para trás quando a pessoa enviou outra pergunta.
  const desfecho = respondido
    ? "Resposta recebida."
    : perguntaAcompanhada
      ? motivoSemResposta(perguntaAcompanhada, motivoDe(perguntaAcompanhada.turno_id))
      : null;
  // Com a conversa excluída, nada é dito: se ela voltar, o que chegou nesse meio tempo está nela.
  const dizer = useEffectEvent((texto: string) => {
    if (!excluida) anunciar(texto);
  });
  useEffect(() => {
    if (desfecho !== null) dizer(desfecho);
  }, [desfecho]);

  // A pergunta enviada sobe para o alto da área de leitura, e de novo quando a resposta chega,
  // para ela ser lida do começo. Se a pessoa rolou para outro ponto enquanto esperava, fica lá.
  useEffect(() => {
    const elemento = pergunta.current;
    if (!elemento || !area.current) return;
    if (respondido && !aparece(elemento, area.current)) return;
    elemento.scrollIntoView({ block: "start" });
  }, [acompanhado, respondido]);

  // O que está atrás deste aviso continua montado: desfazer devolve a conversa como a pessoa a deixou.
  if (excluida) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <BarraSuperior />
        <Estado titulo="Conversa excluída" descricao="Ela não aparece mais na lista.">
          <Link href="/" className={LINK_BOTAO}>
            Nova conversa
          </Link>
        </Estado>
      </div>
    );
  }

  if (conversa.isPending) return <ConversaCarregando />;

  // A releitura que falha não tira da tela a conversa que já foi lida. Só a que não existe mais sai.
  // O id fora do formato é recusado com 422: para a pessoa, é o mesmo endereço que não leva a nada.
  const naoEncontrada = conversa.error instanceof ErroApi && [404, 422].includes(conversa.error.status);
  if (conversa.isError && (naoEncontrada || conversa.data === undefined)) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <BarraSuperior />
        {naoEncontrada ? (
          <Estado
            titulo="Conversa não encontrada"
            descricao="Ela pode ter sido excluída, ou o endereço está incompleto."
          >
            <Link href="/" className={LINK_BOTAO}>
              Nova conversa
            </Link>
          </Estado>
        ) : (
          <Estado
            titulo="Não foi possível carregar a conversa"
            descricao="Confira a conexão e tente de novo. Nada foi perdido."
          >
            <Botao onClick={() => conversa.refetch()}>Tentar de novo</Botao>
          </Estado>
        )}
      </div>
    );
  }

  const titulo = tituloLegivel(conversa.data.titulo);
  const respostas = mensagens.filter((m): m is MensagemAssistente => m.papel === "assistant");
  const comFontes = respostas.filter((m) => m.citacoes.length > 0);
  const ultimaComFontes = comFontes.at(-1);
  const respostaDoPainel = comFontes.find((m) => chaveDe(m) === fontes?.chave) ?? null;

  function alternarFontes() {
    if (respostaDoPainel) setFontes(null);
    else if (ultimaComFontes) setFontes({ chave: chaveDe(ultimaComFontes), ref: null });
  }

  function enviar(texto: string) {
    const turnoId = conversador.enviar(texto, id);
    if (turnoId === null) return;
    const deixada = parado && deixarPergunta(mensagens, parado);
    if (deixada) setDeixadas((antes) => [...antes, deixada]);
    setRascunho("");
    setAcompanhado(turnoId);
  }

  function tentarDeNovo(turnoId: string) {
    // O id pode mudar (turno_divergente): a tela passa a acompanhar o que estiver em uso.
    const emUso = conversador.tentarDeNovo(turnoId);
    if (emUso === null) return;
    setAcompanhado(emUso);
    // O botão some com a nova tentativa. O foco vai para o campo, de onde Esc interrompe.
    composer.current?.focar();
  }

  return (
    <div className="flex min-h-0 flex-1">
      <div className="flex min-w-0 flex-1 flex-col">
        <BarraSuperior
          titulo={
            <div className="flex items-center gap-2">
              <h1 className="truncate text-base font-medium text-fg-strong">{titulo}</h1>
              {/* A pergunta feita aqui não a devolve à lista principal. */}
              {conversa.data.arquivada ? <Selo>Arquivada</Selo> : null}
            </div>
          }
        >
          {ultimaComFontes ? (
            <Botao
              variante="quieto"
              tamanho="sm"
              aria-pressed={respostaDoPainel !== null}
              onClick={alternarFontes}
              className="aria-pressed:bg-active aria-pressed:text-fg max-sm:size-10 max-sm:px-0"
            >
              <IconeFontes />
              <span className="max-sm:sr-only">Fontes</span>
            </Botao>
          ) : null}
          <Compartilhar conversa={conversa.data} />
          <Link href="/" aria-label="Nova conversa" className="lg:hidden">
            <BotaoIcone rotulo="Nova conversa" tabIndex={-1}>
              <IconeNovaConversa />
            </BotaoIcone>
          </Link>
        </BarraSuperior>

        {/* scroll-smooth: a rolagem até a pergunta desliza, menos para quem pede menos movimento. */}
        <main ref={area} className="relative min-h-0 flex-1 overflow-y-auto scroll-smooth">
          <div className="mx-auto flex w-full max-w-reading flex-col gap-8 px-4 pt-4 pb-10 md:px-6">
            {mensagens.map((mensagem) => {
              const chave = chaveDe(mensagem);
              // Só o que chega nesta visita entra com movimento; o que já estava, não.
              const chegando = mensagem.turno_id === acompanhado ? "animate-fade-in" : undefined;
              return mensagem.papel === "user" ? (
                <Fragment key={chave}>
                  <div
                    ref={mensagem.turno_id === acompanhado ? pergunta : undefined}
                    className={chegando ? `scroll-mt-4 ${chegando}` : "scroll-mt-4"}
                  >
                    <PerguntaDaConversa
                      mensagem={mensagem}
                      motivo={motivoDe(mensagem.turno_id)}
                      aoTentarDeNovo={
                        parado?.turnoId === mensagem.turno_id && reenviavel(parado)
                          ? () => tentarDeNovo(parado.turnoId)
                          : undefined
                      }
                    />
                  </div>
                  {andando?.turnoId === mensagem.turno_id ? <Etapa turno={andando} /> : null}
                </Fragment>
              ) : (
                <div key={chave} className={chegando}>
                  <RespostaDaConversa
                    mensagem={mensagem}
                    refEmFoco={fontes?.chave === chave ? fontes.ref : null}
                    aoAbrirFontes={setFontes}
                  />
                </div>
              );
            })}
            <Andamento turno={turno} />
          </div>
        </main>

        <div className="relative shrink-0 px-4 pb-3 md:px-6">
          {/* A conversa some aos poucos atrás do campo, em vez de ser cortada. */}
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-0 -top-6 h-6 bg-linear-to-t from-canvas to-canvas/0"
          />
          <div className="mx-auto w-full max-w-reading">
            <Composer
              ref={composer}
              valor={rascunho}
              aoMudar={setRascunho}
              aoEnviar={enviar}
              ocupado={andando !== null}
              aoParar={turno ? () => conversador.parar(turno.turnoId) : undefined}
              focarAoAbrir={chegouPerguntando}
            />
          </div>
        </div>
      </div>

      <PainelFontes
        aberto={respostaDoPainel !== null}
        citacoes={respostaDoPainel?.citacoes ?? ultimaComFontes?.citacoes ?? []}
        refEmFoco={fontes?.ref ?? null}
        aoFechar={() => setFontes(null)}
      />
    </div>
  );
}
