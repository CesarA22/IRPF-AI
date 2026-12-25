"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useAnunciar } from "@/components/shell/anuncios";
import { BarraSuperior } from "@/components/shell/barra-superior";
import { useShell } from "@/components/shell/contexto";
import { IconeUsar } from "@/components/ui/icones";
import { useChegada, useConversador, useTurno } from "@/lib/chat/provedor";
import { emAndamento } from "@/lib/chat/turno";
import { Andamento } from "./andamento";
import { Composer, LembreteDoComposer, type ControleDoComposer } from "./composer";
import { mensagemDoEnvio } from "./rotulos";

/** Perguntas que o agente já responde com ferramenta determinística (ADR 0002, seção 5). */
const EXEMPLOS = [
  "Quais tipos de ativo existem e quais contribuintes os usam?",
  "Quais são os cinco dossiês mais complexos?",
  "Que documentos são exigidos para um imóvel?",
  "Quais itens do dossiê CT-001 estão sem documento?",
];

/**
 * Estado vazio: começa uma conversa. A pergunta fica no campo até a API devolver a conversa, e aí a
 * tela vai para a página dela, onde o turno segue. Se o envio falha antes disso, a pergunta continua
 * no campo, com o motivo logo abaixo.
 *
 * Quem escolhe outro lugar no menu depois de enviar não é levado à conversa nova. Se o lugar é esta
 * mesma tela ("Nova conversa"), ela recomeça em branco: a pergunta está na conversa dela, na lista.
 */
export function TelaNovaConversa() {
  const router = useRouter();
  const conversador = useConversador();
  const chegada = useChegada();
  const anunciar = useAnunciar();
  const { depoisDoMenu } = useShell();
  const composer = useRef<ControleDoComposer>(null);
  const [rascunho, setRascunho] = useState("");
  /** A primeira pergunta, enquanto a API não devolve a conversa dela. */
  const [turnoId, setTurnoId] = useState<string | null>(null);
  /** O texto que foi enviado nesse turno. */
  const [enviada, setEnviada] = useState<string | null>(null);
  /** A conversa já existe, e esta tela só espera a seguinte abrir: a dela ou a que a pessoa escolheu. */
  const [deSaida, setDeSaida] = useState(false);
  /** O último turno que já tem conversa. O que a tela faz com isso, ela decide uma vez só. */
  const comConversa = useRef<string | null>(null);
  /** O lugar que a pessoa escolheu no menu depois de enviar. */
  const escolhido = useRef<string | null>(null);
  const turno = useTurno(turnoId);
  const enviando = emAndamento(turno);
  const falha = turno === null || deSaida ? null : mensagemDoEnvio(turno);
  // Parar é uma escolha da pessoa: o aviso é anunciado sem urgência e sem a cor de erro.
  const parou = turno?.fase === "interrompida" && turno.motivo === "usuario";
  useEffect(() => {
    if (parou && falha !== null) anunciar(falha);
  }, [anunciar, falha, parou]);

  // A ida para a página da conversa acontece no próprio aviso, e não numa renderização: uma
  // resposta que chega inteira de uma vez passaria pelo id da conversa sem a tela ver. O aviso do
  // id só vem depois de a API responder, quando este efeito já assinou.
  useEffect(() => {
    const recomecar = () => {
      // Se a pessoa já escreveu outra coisa, o texto é dela e fica.
      setRascunho((texto) => (texto.trim() === enviada ? "" : texto));
      setTurnoId(null);
      setDeSaida(false);
      chegada.esquecer();
    };
    const pararDeAssinar = conversador.assinar(() => {
      const conversaId = turnoId !== null && conversador.turno(turnoId)?.conversaId;
      if (!conversaId || comConversa.current === turnoId) return;
      comConversa.current = turnoId;
      if (escolhido.current === "/") return recomecar();
      setDeSaida(true);
      if (escolhido.current !== null) return;
      // A tela da conversa devolve o foco ao campo e anuncia o desfecho deste turno, mesmo que ele
      // termine antes de ela montar.
      chegada.anotar(conversaId, turnoId);
      router.replace(`/conversas/${conversaId}`);
    });
    const pararDeOuvir = chegada.aoEscolher((caminho) => {
      escolhido.current = caminho;
      if (caminho !== "/") return;
      depoisDoMenu(() => {
        if (escolhido.current === "/") composer.current?.focar(enviada);
      });
      // Antes de a conversa existir, o envio ainda pode falhar: a pergunta só sai do campo depois.
      if (comConversa.current === turnoId) recomecar();
    });
    return () => {
      pararDeAssinar();
      pararDeOuvir();
    };
  }, [chegada, conversador, depoisDoMenu, enviada, router, turnoId]);

  // Esta tela também gasta o aviso ao abrir: a ida de antes foi trocada por ela.
  useEffect(() => chegada.esquecer(), [chegada]);

  function enviar(pergunta: string) {
    escolhido.current = null;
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
              ref={composer}
              valor={rascunho}
              aoMudar={setRascunho}
              aoEnviar={enviar}
              ocupado={enviando || deSaida}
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
