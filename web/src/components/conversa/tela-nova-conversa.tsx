"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useTransition } from "react";
import { useAnunciar } from "@/components/shell/anuncios";
import { BarraSuperior } from "@/components/shell/barra-superior";
import { IconeUsar } from "@/components/ui/icones";
import { useChegada, useConversador, useTurno } from "@/lib/chat/provedor";
import { emAndamento } from "@/lib/chat/turno";
import { Andamento } from "./andamento";
import { Composer, LembreteDoComposer } from "./composer";
import { mensagemDoEnvio } from "./rotulos";

/** Perguntas que o agente já responde com ferramenta determinística (ADR 0002, seção 5). */
const EXEMPLOS = [
  "Quais tipos de ativo existem e quais contribuintes os usam?",
  "Quais são os cinco dossiês mais complexos?",
  "Que documentos são exigidos para um imóvel?",
  "Quais itens do dossiê CT-001 estão sem documento?",
];

/**
 * Estado vazio: começa uma conversa. Quem pede "Nova conversa" com esta tela já indo para a página
 * da que acabou de criar continua aqui, e a tela recomeça em branco: a pergunta enviada está na
 * conversa dela, na lista.
 */
export function TelaNovaConversa() {
  const [vez, setVez] = useState(0);
  return <PrimeiraPergunta key={vez} aoContinuarAqui={() => setVez((n) => n + 1)} />;
}

/**
 * A pergunta fica no campo até a API devolver a conversa, e aí a tela vai para a página dela, onde
 * o turno segue. Se o envio falha antes disso, a pergunta continua no campo, com o motivo logo
 * abaixo.
 */
function PrimeiraPergunta({ aoContinuarAqui }: { aoContinuarAqui: () => void }) {
  const router = useRouter();
  const conversador = useConversador();
  const chegada = useChegada();
  const anunciar = useAnunciar();
  const [rascunho, setRascunho] = useState("");
  /** A primeira pergunta, enquanto a API não devolve a conversa dela. */
  const [turnoId, setTurnoId] = useState<string | null>(null);
  /** O texto que foi enviado nesse turno. */
  const [enviada, setEnviada] = useState<string | null>(null);
  /** A conversa já existe, e a tela está indo para ela. */
  const [aCaminho, setACaminho] = useState(false);
  /** A navegação até ela ainda não terminou, nem foi trocada por outra. */
  const [indo, ir] = useTransition();
  const levado = useRef<string | null>(null);
  const turno = useTurno(turnoId);
  const enviando = emAndamento(turno);
  const falha = turno === null || aCaminho ? null : mensagemDoEnvio(turno);
  // Parar é uma escolha da pessoa: o aviso é anunciado sem urgência e sem a cor de erro.
  const parou = turno?.fase === "interrompida" && turno.motivo === "usuario";
  useEffect(() => {
    if (parou && falha !== null) anunciar(falha);
  }, [anunciar, falha, parou]);

  // A ida para a página da conversa acontece no próprio aviso, e não numa renderização: uma
  // resposta que chega inteira de uma vez passaria pelo id da conversa sem a tela ver. O aviso do
  // id só vem depois de a API responder, quando este efeito já assinou.
  useEffect(() => {
    if (turnoId === null) return;
    return conversador.assinar(() => {
      const conversaId = conversador.turno(turnoId)?.conversaId;
      if (!conversaId || levado.current === turnoId) return;
      levado.current = turnoId;
      setACaminho(true);
      // A tela da conversa devolve o foco ao campo e anuncia o desfecho deste turno, mesmo que ele
      // termine antes de ela montar.
      chegada.anotar(conversaId, turnoId);
      ir(() => router.replace(`/conversas/${conversaId}`));
    });
  }, [chegada, conversador, router, turnoId]);

  // Esta tela também gasta o aviso ao abrir: a ida de antes foi trocada por ela.
  useEffect(() => chegada.esquecer(), [chegada]);
  // A ida que dá certo leva esta tela embora. Se ela terminou e a tela continua aqui, a pessoa
  // pediu outra vez a tela inicial no meio do caminho.
  const continuouAqui = aCaminho && !indo;
  useEffect(() => {
    if (continuouAqui) aoContinuarAqui();
  }, [aoContinuarAqui, continuouAqui]);

  function enviar(pergunta: string) {
    const parado = turno !== null && !enviando ? turno : null;
    // A mesma pergunta é tentada de novo no mesmo turno: se a conversa chegou a ser criada sem a
    // tela saber, é nela que a resposta entra, e nenhuma outra é criada.
    if (parado && pergunta === enviada) {
      const repetido = conversador.tentarDeNovo(parado.turnoId);
      if (repetido !== null) return setTurnoId(repetido);
    }
    if (parado) conversador.descartar(parado.turnoId);
    setEnviada(pergunta);
    setTurnoId(conversador.enviar(pergunta, null));
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <BarraSuperior />
      <main className="relative flex min-h-0 flex-1 flex-col overflow-y-auto px-4 md:px-6">
        <div className="mx-auto my-auto w-full max-w-reading py-10">
          <h1 className="text-2xl font-semibold tracking-tight text-fg-strong">O que você quer verificar?</h1>
          <p className="mt-2 text-md text-fg-muted">
            Pergunte sobre a documentação, a ontologia e as pendências dos contribuintes.
          </p>

          <div className="mt-6">
            <Composer
              valor={rascunho}
              aoMudar={setRascunho}
              aoEnviar={enviar}
              ocupado={enviando || aCaminho}
              aoParar={turno && enviando ? () => conversador.parar(turno.turnoId) : undefined}
              focarAoAbrir
              aviso={
                <>
                  <Andamento turno={turno} className="text-xs" />
                  {enviando ? null : falha ? (
                    <p role={parou ? undefined : "alert"} className={parou ? undefined : "text-danger"}>
                      {falha}
                    </p>
                  ) : (
                    <LembreteDoComposer />
                  )}
                </>
              }
            />
          </div>

          <section aria-labelledby="exemplos" className="mt-10">
            <h2 id="exemplos" className="text-xs font-medium text-fg-subtle">
              Exemplos de pergunta
            </h2>
            <ul className="mt-2 divide-y divide-line-subtle border-y border-line-subtle">
              {EXEMPLOS.map((exemplo) => (
                <li key={exemplo}>
                  <button
                    type="button"
                    onClick={() => setRascunho(exemplo)}
                    className="group flex min-h-10 w-full items-center justify-between gap-4 py-2 text-left text-base text-fg-muted -outline-offset-2 transition-colors hover:text-fg"
                  >
                    {exemplo}
                    <IconeUsar className="shrink-0 text-fg-disabled transition-colors group-hover:text-accent" />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </main>
    </div>
  );
}
