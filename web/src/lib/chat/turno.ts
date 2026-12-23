/**
 * O estado de um turno (uma pergunta e a resposta dela) enquanto ele acontece no navegador.
 *
 * É uma máquina de estados pura: `avancar(turno, acao)` devolve o estado seguinte e não faz
 * mais nada. Quem fala com a API e com o cache é o `Conversador`.
 *
 *   pendente ──► verificando ──► recebendo ──► respondida
 *      │              │              │
 *      └──────────────┴──────────────┴──────► erro | interrompida ──(reenviar)──► pendente
 *
 * - `pendente`: a pergunta saiu e a API ainda não disse nada.
 * - `verificando`: a API está trabalhando (eventos `status`). Não há texto: o ADR 0002 retém a
 *   resposta até a verificação terminar, e a tela mostra só a etapa.
 * - `recebendo`: a verificação passou; chegam as citações, a confiança e o texto. Um `status`
 *   antes do primeiro pedaço de texto volta a `verificando`.
 * - `respondida`: chegou o `done`. O resultado dele é a resposta, inteira.
 * - `erro`: a API recusou o pedido ou o turno terminou em `error`.
 * - `interrompida`: a pessoa parou, ou a conexão caiu antes do final.
 */
import type {
  Citacao,
  EstadoTurno,
  Mensagem,
  MensagemAssistente,
  MensagemUsuario,
  PassoVerificacao,
} from "@/lib/api/tipos";
import { erroDoEvento, type ErroDoTurno } from "./erros";
import type { EventoChat, ResultadoDaResposta } from "./eventos";

export type MotivoDaInterrupcao = "usuario" | "conexao";

interface Base {
  /** O mesmo em todas as tentativas: é o que impede a pergunta de virar dois turnos. */
  turnoId: string;
  /** null até a API devolver o id (primeira pergunta de uma conversa nova). */
  conversaId: string | null;
  pergunta: string;
  /** Número de ordem do turno nesta aba, a partir de 1. Dá os ids locais das mensagens. */
  ordem: number;
  /** Quando a pergunta foi enviada, em ISO 8601. */
  inicio: string;
  /** 1 no primeiro envio; cresce a cada reenvio. */
  tentativa: number;
  /** O título que a API mandou durante este turno, se mandou. */
  titulo: { texto: string; provisorio: boolean } | null;
}

export type Turno =
  | (Base & { fase: "pendente" })
  | (Base & { fase: "verificando"; etapa: string; rota: string | null })
  | (Base & {
      fase: "recebendo";
      texto: string;
      citacoes: Citacao[];
      verificacao: PassoVerificacao[];
      /** null até o evento `verification` chegar. */
      confianca: number | null;
    })
  | (Base & { fase: "respondida"; resultado: ResultadoDaResposta })
  | (Base & { fase: "erro"; erro: ErroDoTurno })
  | (Base & { fase: "interrompida"; motivo: MotivoDaInterrupcao });

export type FaseDoTurno = Turno["fase"];

export type AcaoDoTurno =
  /** A API aceitou o pedido e devolveu o id da conversa. */
  | { tipo: "aberto"; conversaId: string }
  | { tipo: "evento"; evento: EventoChat }
  /** A API recusou o pedido, ou o stream veio fora do contrato. */
  | { tipo: "falhou"; erro: ErroDoTurno }
  | { tipo: "interrompido"; motivo: MotivoDaInterrupcao }
  /** Nova tentativa do mesmo turno: volta ao começo, com o mesmo `turnoId`. */
  | { tipo: "reenviado" };

interface Novo {
  turnoId: string;
  conversaId: string | null;
  pergunta: string;
  ordem: number;
  inicio: string;
}

export function novoTurno({ turnoId, conversaId, pergunta, ordem, inicio }: Novo): Turno {
  return { turnoId, conversaId, pergunta, ordem, inicio, tentativa: 1, titulo: null, fase: "pendente" };
}

/** O turno ainda espera o final: há um pedido aberto, que dá para parar. */
export function emAndamento(turno: Turno | null): boolean {
  return (
    turno !== null &&
    (turno.fase === "pendente" || turno.fase === "verificando" || turno.fase === "recebendo")
  );
}

/** Só os campos comuns: o que era da fase anterior fica para trás. */
function base(turno: Turno): Base {
  const { turnoId, conversaId, pergunta, ordem, inicio, tentativa, titulo } = turno;
  return { turnoId, conversaId, pergunta, ordem, inicio, tentativa, titulo };
}

function recebendo(turno: Turno): Extract<Turno, { fase: "recebendo" }> {
  if (turno.fase === "recebendo") return turno;
  return { ...base(turno), fase: "recebendo", texto: "", citacoes: [], verificacao: [], confianca: null };
}

function comEvento(turno: Turno, evento: EventoChat): Turno {
  switch (evento.type) {
    case "title":
      return { ...turno, titulo: { texto: evento.title, provisorio: evento.provisional } };
    case "status":
      // Com o texto já na tela, um `status` atrasado não volta a escondê-lo. Sem texto, a API
      // ainda está trabalhando (revendo a resposta, por exemplo), e o que chegou antes não vale mais.
      if (turno.fase === "recebendo" && turno.texto !== "") return turno;
      return { ...base(turno), fase: "verificando", etapa: evento.stage, rota: evento.route };
    case "citations":
      return { ...recebendo(turno), citacoes: evento.citations };
    case "verification":
      return { ...recebendo(turno), verificacao: evento.steps, confianca: evento.confidence };
    case "token": {
      const atual = recebendo(turno);
      return { ...atual, texto: atual.texto + evento.text };
    }
    case "done":
      return { ...base(turno), fase: "respondida", resultado: evento.result };
    case "error":
      return { ...base(turno), fase: "erro", erro: erroDoEvento(evento.code) };
  }
}

/** O estado seguinte. Depois de um final, só `reenviado` muda o turno (e nunca um respondido). */
export function avancar(turno: Turno, acao: AcaoDoTurno): Turno {
  if (acao.tipo === "reenviado") {
    if (turno.fase === "respondida") return turno;
    return { ...base(turno), tentativa: turno.tentativa + 1, fase: "pendente" };
  }
  if (!emAndamento(turno)) return turno;
  switch (acao.tipo) {
    case "aberto":
      return turno.conversaId === null ? { ...turno, conversaId: acao.conversaId } : turno;
    case "evento":
      return comEvento(turno, acao.evento);
    case "falhou":
      return { ...base(turno), fase: "erro", erro: acao.erro };
    case "interrompido":
      return { ...base(turno), fase: "interrompida", motivo: acao.motivo };
  }
}

const ESTADO_DA_FASE: Record<FaseDoTurno, EstadoTurno> = {
  pendente: "pendente",
  verificando: "pendente",
  recebendo: "pendente",
  respondida: "respondida",
  erro: "erro",
  interrompida: "interrompida",
};

/**
 * O turno no formato das mensagens da conversa, para as telas o mostrarem com os mesmos
 * componentes. Os ids são negativos: os da API são inteiros positivos, e os dois nunca colidem.
 */
export function mensagensDoTurno(turno: Turno): Mensagem[] {
  const comum = { turno_id: turno.turnoId, criada_em: turno.inicio, request_id: null };
  const pergunta: MensagemUsuario = {
    ...comum,
    id: 1 - 2 * turno.ordem,
    papel: "user",
    conteudo: turno.pergunta,
    estado: ESTADO_DA_FASE[turno.fase],
    erro_codigo: turno.fase === "erro" ? turno.erro.codigo : null,
  };
  if (turno.fase !== "respondida") return [pergunta];
  const { resultado } = turno;
  const resposta: MensagemAssistente = {
    ...comum,
    id: -2 * turno.ordem,
    papel: "assistant",
    conteudo: resultado.answer,
    afirmacoes: resultado.claims,
    citacoes: resultado.citations,
    tabelas: resultado.tables,
    verificacao: resultado.verification,
    confianca: resultado.confidence,
    abstencao: resultado.abstention_reason,
  };
  return [pergunta, resposta];
}

/**
 * As mensagens que a tela mostra: as da conversa e, no fim, as do turno local. Se a conversa já
 * tem mensagens do mesmo `turno_id` (a API guardou a pergunta, e a tela a está reenviando), vale
 * o turno local: nenhum turno aparece duas vezes.
 */
export function mensagensVisiveis(
  daConversa: Mensagem[],
  turno: Turno | null,
  conversaId?: string,
): Mensagem[] {
  if (turno === null || (conversaId !== undefined && turno.conversaId !== conversaId)) return daConversa;
  return [...daConversa.filter((m) => m.turno_id !== turno.turnoId), ...mensagensDoTurno(turno)];
}
