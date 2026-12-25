import type { MensagemUsuario, MotivoAbstencao } from "@/lib/api/tipos";
import { textoLegivel } from "@/lib/chat/cpf";
import type { MotivoDaInterrupcao, Turno } from "@/lib/chat/turno";

/** Nome legível de cada label do grafo (ADR 0001) que não é igual ao próprio label. */
const ROTULO_DO_LABEL = new Map([
  ["Consulta", "Consulta ao grafo"],
  ["Dispositivo", "Dispositivo legal"],
  ["Dossie", "Dossiê"],
  ["FatoFiscal", "Fato fiscal"],
  ["Interpretacao", "Interpretação do escritório"],
  ["ItemPatrimonial", "Item patrimonial"],
  ["PessoaFisica", "Contribuinte"],
  ["PessoaJuridica", "Pessoa jurídica"],
  ["SecaoDeclaracao", "Seção da declaração"],
  ["TipoDocumento", "Tipo de documento"],
  ["TipoItem", "Tipo de item"],
  ["Verificacao", "Verificação"],
]);

/** Os outros labels, conhecidos ou não, aparecem como vieram. */
export function rotuloDoLabel(label: string): string {
  return ROTULO_DO_LABEL.get(label) ?? textoLegivel(label);
}

/** A parte da ref depois de `Label:`: a chave estável do nó. */
export function chaveDaRef(ref: string): string {
  const corte = ref.indexOf(":");
  return corte === -1 ? ref : ref.slice(corte + 1);
}

export const MOTIVO_DA_ABSTENCAO: Record<MotivoAbstencao, string> = {
  sem_contexto: "o grafo não tem contexto suficiente para esta pergunta",
  citacao_invalida: "a verificação encontrou uma citação que não existe no grafo",
  numero_divergente: "um número da resposta não bateu com a fonte",
  nao_sustentada: "as fontes não sustentam a resposta com confiança suficiente",
  fonte_nao_aprovada: "a resposta dependeria de fonte ainda não aprovada",
  consulta_vazia: "a consulta ao grafo não encontrou registros",
  fora_de_escopo: "a pergunta está fora do que o assistente faz",
  entrada_com_pii: "a pergunta contém um dado pessoal em claro",
  prazo_esgotado: "a consulta não terminou no tempo previsto",
};

const NAO_VAI_COMO_ESTA = "A pergunta não pôde ser enviada como está. Revise o texto e envie de novo.";

/** Texto do erro de um turno que não teve resposta. Código desconhecido cai no genérico. */
export function mensagemDoErro(codigo: string | null): string {
  // Repetir estes não adianta, e a tela não oferece a nova tentativa: o texto também não a pede.
  if (codigo === "conversa_nao_encontrada") {
    return "Esta conversa não existe mais. A pergunta não foi enviada.";
  }
  if (codigo === "validation_error" || codigo === "payload_too_large") return NAO_VAI_COMO_ESTA;
  if (codigo === "llm_indisponivel") {
    return "O serviço de IA está indisponível no momento. A pergunta ficou guardada: tente de novo mais tarde.";
  }
  if (codigo === "tempo_esgotado") {
    return "A resposta passou do tempo limite. Tente de novo.";
  }
  return "Não foi possível responder a esta pergunta. Tente de novo.";
}

/**
 * Texto da pergunta que ficou sem resposta por interrupção. O motivo só é conhecido para o turno
 * desta aba; a pergunta que veio da API como interrompida não diz quem interrompeu.
 */
export function mensagemDaInterrupcao(motivo: MotivoDaInterrupcao | undefined): string {
  if (motivo === "usuario") return "Você interrompeu esta resposta.";
  if (motivo === "conexao") return "A conexão caiu antes de a resposta chegar.";
  return "A resposta foi interrompida antes de terminar.";
}

/** Por que a pergunta está sem resposta. null: ela foi respondida, ou ainda está sendo. */
export function motivoSemResposta(
  { estado, erro_codigo }: MensagemUsuario,
  motivo: MotivoDaInterrupcao | undefined,
): string | null {
  if (estado === "erro") return mensagemDoErro(erro_codigo);
  if (estado === "interrompida") return mensagemDaInterrupcao(motivo);
  return null;
}

export function nivelDeConfianca(confianca: number): string {
  return confianca >= 0.9 ? "alta" : "moderada";
}

export function formatarConfianca(confianca: number): string {
  return confianca.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** Nome de cada etapa que a API informa enquanto trabalha (evento `status`). */
const ROTULO_DA_ETAPA = new Map([
  ["roteando", "Entendendo a pergunta"],
  ["consultando_grafo", "Consultando o grafo"],
  ["verificando", "Verificando as fontes"],
  ["gerando", "Redigindo a explicação"],
]);

/**
 * O que a tela diz enquanto o turno anda. Só a etapa: o texto fica retido até a verificação
 * terminar (ADR 0002). Etapa que a tela não conhece cai no genérico.
 */
export function rotuloDoAndamento(turno: Turno): string {
  if (turno.fase === "verificando") return ROTULO_DA_ETAPA.get(turno.etapa) ?? "Preparando a resposta";
  if (turno.fase === "recebendo") return "Recebendo a resposta";
  return turno.tentativa > 1 ? "Tentando de novo" : "Enviando a pergunta";
}

/**
 * Por que a primeira pergunta não saiu, para a tela de conversa nova: ali ainda não há conversa
 * onde mostrar o erro, e a pergunta continua no campo. null quando não há o que dizer (o turno
 * anda, foi respondido, ou a sessão venceu e a tela vai ao login).
 */
export function mensagemDoEnvio(turno: Turno): string | null {
  if (turno.fase === "interrompida") {
    return turno.motivo === "conexao"
      ? "Sem conexão com o servidor. A pergunta continua aqui: envie de novo."
      : "O envio foi interrompido. A pergunta continua aqui.";
  }
  if (turno.fase !== "erro") return null;
  const { codigo, saida, tentarEmSegundos } = turno.erro;
  if (saida === "entrar") return null;
  if (tentarEmSegundos !== null) {
    return `Muitas perguntas em pouco tempo. Envie de novo em ${tentarEmSegundos} s.`;
  }
  if (saida === "nenhuma") return NAO_VAI_COMO_ESTA;
  if (codigo === "llm_indisponivel") return mensagemDoErro(codigo);
  return "Não foi possível enviar a pergunta. Envie de novo.";
}
