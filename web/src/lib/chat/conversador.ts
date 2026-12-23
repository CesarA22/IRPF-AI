/**
 * O Conversador guarda os turnos que esta aba abriu, fala com a API e mantém o cache em dia.
 *
 * Vive acima das telas: trocar de conversa não interrompe um turno em andamento. Cada conversa
 * tem no máximo um turno local. Ele sai daqui quando é respondido, quando dá lugar a outra
 * pergunta (nos dois casos o que ele deixou passa a morar no cache da conversa) ou descartado.
 *
 * Retomada sem duplicar: a API reconhece um turno pelo par conversa + `turno_id`. Toda nova
 * tentativa manda os mesmos dois, e a API responde de novo no mesmo lugar ou reemite a resposta
 * que já tinha gravado.
 */
import type { QueryClient } from "@tanstack/react-query";
import { api, ErroApi, irParaLogin } from "@/lib/api/cliente";
import { chaves } from "@/lib/api/conversas";
import type { Conversa, PaginaConversas } from "@/lib/api/tipos";
import { abrirTurno, type TurnoAberto } from "./abrir-turno";
import {
  TITULO_DA_CONVERSA_NOVA,
  aplicarTitulo,
  gravarLeitura,
  gravarTurno,
  inserirNaLista,
  reler,
  restaurarListas,
  subirNaLista,
  tituloPodeChegarDepois,
  type FotoDasListas,
} from "./cache";
import { erroDaFalha, pedeOutroTurnoId, turnoEmAndamento, type ErroDoTurno } from "./erros";
import { ehFinal, type EventoChat } from "./eventos";
import { avancar, emAndamento, novoTurno, type AcaoDoTurno, type Turno } from "./turno";
import { novoTurnoId } from "./turno-id";

/**
 * Esperas enquanto a API responde 409 `turno_em_andamento`: o pedido anterior do mesmo turno ainda
 * não terminou lá (a pessoa parou e tentou de novo, ou a conexão caiu e a API ainda não percebeu).
 * Somam 20 s; com a configuração de hoje, a API libera um turno pendente em 15 s.
 */
export const ESPERAS_DO_TURNO_EM_ANDAMENTO_MS: readonly number[] = [1000, 2000, 3000, 4000, 5000, 5000];

/** Conexão que cai no meio do turno: o Conversador tenta de novo sozinho uma vez, depois desta pausa. */
export const PAUSA_DA_RETOMADA_MS = 1000;
const RETOMADAS_AUTOMATICAS = 1;

/**
 * Se o título definitivo não fica pronto até o final do turno, a API o grava depois, sem evento.
 * O turno em que isso pode acontecer pede mais uma releitura, passada esta espera.
 */
export const RELEITURA_DO_TITULO_MS = 5000;

/** Onde procurar a conversa de um turno que caiu antes dos cabeçalhos: entre as mais recentes. */
const CONVERSAS_RECENTES = 5;

/** Uma tentativa de um turno: do pedido ao desfecho. */
interface Execucao {
  /** Para o pedido desta tentativa. */
  controle: AbortController;
  /**
   * A vida do Conversador em que a tentativa começou. Depois de `encerrar`, a tentativa não
   * mexe mais em nada: nem no turno, nem no cache, nem marca releitura.
   */
  vida: AbortSignal;
  /** A API abriu o turno nesta tentativa. */
  aceita: boolean;
  /** O turno como esta tentativa o deixou: é o desfecho dela, mesmo que outra já tenha começado. */
  turno: Turno;
}

interface Registro {
  turno: Turno;
  /**
   * A pergunta como a pessoa escreveu. Só serve para enviar e reenviar: a API compara o texto das
   * tentativas de um turno. Fica só aqui, e nunca vai para o turno que as telas recebem, para o
   * cache, para log ou para URL.
   */
  perguntaOriginal: string;
  /** A conversa nasce com este turno. */
  nova: boolean;
  /** A conversa nova já entrou na lista. */
  naLista: boolean;
  /** A API já abriu este turno em alguma tentativa: a conversa subiu de verdade na lista. */
  aberto: boolean;
  /** A tentativa em curso. null com o turno parado. */
  execucao: Execucao | null;
}

/** `cedeu`: a conversa do turno já tinha outra pergunta em andamento, e ele parou. */
type Desfecho = "final" | "queda" | "cedeu" | ErroDoTurno;

export interface OpcoesDoConversador {
  queryClient: QueryClient;
  /** Os padrões são o relógio, o temporizador e a ida ao login de verdade. Os testes trocam. */
  agora?: () => Date;
  esperar?: (ms: number, signal: AbortSignal) => Promise<void>;
  aoExpirarSessao?: () => void;
  /**
   * Recebe o que não devia acontecer: a exceção de um ouvinte, ou uma falha inesperada no meio do
   * turno. O padrão a relança fora do fluxo do turno, e ela aparece no console.
   */
  aoDefeito?: (falha: unknown) => void;
}

/** A falha aparece no console como qualquer exceção, sem interromper quem a encontrou. */
function relancarDepois(falha: unknown): void {
  queueMicrotask(() => {
    throw falha;
  });
}

/** A conversa, ou null se ela não existe mais. */
async function lerSeExistir(id: string, signal: AbortSignal): Promise<Conversa | null> {
  try {
    return await api<Conversa>(`/v1/conversas/${encodeURIComponent(id)}`, { signal });
  } catch (falha) {
    if (falha instanceof ErroApi && falha.status === 404) return null;
    throw falha;
  }
}

function esperarDeVerdade(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolver, rejeitar) => {
    if (signal.aborted) return rejeitar(signal.reason);
    const aoAbortar = () => {
      clearTimeout(temporizador);
      rejeitar(signal.reason);
    };
    const temporizador = setTimeout(() => {
      signal.removeEventListener("abort", aoAbortar);
      resolver();
    }, ms);
    signal.addEventListener("abort", aoAbortar, { once: true });
  });
}

export class Conversador {
  private readonly registros = new Map<string, Registro>();
  private readonly ouvintes = new Set<() => void>();
  private readonly queryClient: QueryClient;
  private readonly agora: () => Date;
  private readonly esperar: (ms: number, signal: AbortSignal) => Promise<void>;
  private readonly aoExpirarSessao: () => void;
  private readonly aoDefeito: (falha: unknown) => void;
  private ordem = 0;
  /** Para as esperas que não são de turno nenhum. `encerrar` as interrompe. */
  private vida = new AbortController();

  constructor({
    queryClient,
    agora = () => new Date(),
    esperar = esperarDeVerdade,
    aoExpirarSessao = irParaLogin,
    aoDefeito = relancarDepois,
  }: OpcoesDoConversador) {
    this.queryClient = queryClient;
    this.agora = agora;
    this.esperar = esperar;
    this.aoExpirarSessao = aoExpirarSessao;
    this.aoDefeito = aoDefeito;
  }

  /** Avisa a cada mudança de qualquer turno. Devolve a função que cancela a assinatura. */
  readonly assinar = (ouvinte: () => void): (() => void) => {
    this.ouvintes.add(ouvinte);
    return () => {
      this.ouvintes.delete(ouvinte);
    };
  };

  turno(turnoId: string): Turno | null {
    return this.registros.get(turnoId)?.turno ?? null;
  }

  /** O turno local da conversa: em andamento, ou parado em erro ou interrupção. */
  daConversa(conversaId: string): Turno | null {
    return this.registroDaConversa(conversaId)?.turno ?? null;
  }

  /**
   * Envia a pergunta. `conversaId` null abre uma conversa nova; o id dela aparece no turno assim
   * que a API responde. Devolve o `turno_id`, ou null se a pergunta está vazia ou se a conversa já
   * tem um turno em andamento. Um turno parado da mesma conversa dá lugar ao novo, e a pergunta
   * dele continua na conversa.
   */
  enviar(pergunta: string, conversaId: string | null): string | null {
    const texto = pergunta.trim();
    if (!texto) return null;
    const anterior = conversaId === null ? undefined : this.registroDaConversa(conversaId);
    if (anterior && emAndamento(anterior.turno)) return null;
    if (anterior) this.darLugar(anterior);

    this.ordem += 1;
    const turno = novoTurno({
      turnoId: novoTurnoId(),
      conversaId,
      pergunta: texto,
      ordem: this.ordem,
      inicio: this.agora().toISOString(),
    });
    const registro: Registro = {
      turno,
      perguntaOriginal: texto,
      nova: conversaId === null,
      naLista: false,
      aberto: false,
      execucao: null,
    };
    this.registros.set(turno.turnoId, registro);
    this.iniciar(registro);
    return turno.turnoId;
  }

  /** Interrompe o pedido. O turno fica na tela como interrompido, e dá para tentar de novo. */
  parar(turnoId: string): void {
    this.registros.get(turnoId)?.execucao?.controle.abort();
  }

  /**
   * Nova tentativa de um turno parado, com o MESMO `turno_id`: nada é duplicado. Só o erro
   * `turno_divergente` troca o id, e por isso o id em uso é devolvido. Devolve null quando não há
   * o que tentar (turno em andamento, respondido, ou com um erro que a repetição não resolve).
   */
  tentarDeNovo(turnoId: string): string | null {
    const registro = this.registros.get(turnoId);
    if (!registro) return null;
    const { turno } = registro;
    const reenviavel =
      turno.fase === "interrompida" || (turno.fase === "erro" && turno.erro.saida === "reenviar");
    if (!reenviavel) return null;

    let seguinte = avancar(turno, { tipo: "reenviado" });
    const comOutroId = turno.fase === "erro" && pedeOutroTurnoId(turno.erro);
    if (comOutroId) {
      this.registros.delete(turnoId);
      seguinte = { ...seguinte, turnoId: novoTurnoId() };
      this.registros.set(seguinte.turnoId, registro);
      // Com outro id, a API vê um turno novo, e a conversa sobe na lista como no primeiro envio.
      registro.aberto = false;
    }
    registro.turno = seguinte;
    this.iniciar(registro);
    return seguinte.turnoId;
  }

  /** Cancela: interrompe o pedido, se houver, e tira o turno daqui. */
  descartar(turnoId: string): void {
    const registro = this.registros.get(turnoId);
    if (!registro) return;
    this.registros.delete(turnoId);
    registro.execucao?.controle.abort();
    this.avisar();
  }

  /** Interrompe tudo e esvazia: a aba vai sair desta sessão. */
  encerrar(): void {
    const abertos = [...this.registros.values()];
    this.registros.clear();
    for (const registro of abertos) registro.execucao?.controle.abort();
    this.vida.abort();
    this.vida = new AbortController();
    if (abertos.length > 0) this.avisar();
  }

  private registroDaConversa(conversaId: string): Registro | undefined {
    for (const registro of this.registros.values()) {
      if (registro.turno.conversaId === conversaId) return registro;
    }
    return undefined;
  }

  /** O turno parado sai daqui, e a pergunta dele fica na conversa do cache, como parou. */
  private darLugar(parado: Registro): void {
    gravarTurno(this.queryClient, parado.turno, { nova: parado.nova });
    this.registros.delete(parado.turno.turnoId);
  }

  /** Um ouvinte que lança não prende o turno nem cala os outros ouvintes. */
  private avisar(): void {
    for (const ouvinte of [...this.ouvintes]) {
      try {
        ouvinte();
      } catch (falha) {
        this.aoDefeito(falha);
      }
    }
  }

  /** Começa uma tentativa. Ela nasce antes do aviso: quem escuta já pode parar ou descartar o turno. */
  private iniciar(registro: Registro): void {
    const execucao: Execucao = {
      controle: new AbortController(),
      vida: this.vida.signal,
      aceita: false,
      turno: registro.turno,
    };
    registro.execucao = execucao;
    this.avisar();
    void this.executar(registro, execucao);
  }

  /**
   * Só a tentativa em curso mexe no turno: a que já deu lugar a outra, ou que ficou para trás
   * num `encerrar`, não muda mais nada.
   */
  private despachar(registro: Registro, execucao: Execucao, acao: AcaoDoTurno): void {
    if (registro.execucao !== execucao || execucao.vida.aborted) return;
    const seguinte = avancar(registro.turno, acao);
    if (seguinte === registro.turno) return;
    registro.turno = seguinte;
    execucao.turno = seguinte;
    // Um turno descartado segue até o fim do pedido, mas ninguém mais o acompanha.
    if (this.registros.get(seguinte.turnoId) === registro) this.avisar();
  }

  /** Do envio ao desfecho: as tentativas, a retomada automática e o acerto do cache. */
  private async executar(registro: Registro, execucao: Execucao): Promise<void> {
    const { signal } = execucao.controle;
    let foto: FotoDasListas | null = null;
    try {
      signal.throwIfAborted();
      // Turno que a API ainda não abriu, em conversa que já existe: ela sobe na lista já, como a
      // API fará ao abri-lo.
      const { conversaId, inicio } = execucao.turno;
      if (!registro.aberto && conversaId !== null) {
        foto = await subirNaLista(this.queryClient, conversaId, inicio, execucao.vida);
        signal.throwIfAborted();
      }
      for (let quedas = 0; ; quedas += 1) {
        const desfecho = await this.tentar(registro, execucao);
        if (desfecho === "final" || desfecho === "cedeu") break;
        if (desfecho !== "queda") {
          this.despachar(registro, execucao, { tipo: "falhou", erro: desfecho });
          break;
        }
        if (quedas === RETOMADAS_AUTOMATICAS) {
          this.despachar(registro, execucao, { tipo: "interrompido", motivo: "conexao" });
          break;
        }
        await this.esperar(PAUSA_DA_RETOMADA_MS, signal);
        this.despachar(registro, execucao, { tipo: "reenviado" });
      }
    } catch (falha) {
      // O abort é a pessoa parando. Qualquer outra falha aqui é defeito: o turno não fica preso
      // em andamento, o cache é acertado como em qualquer interrupção, e a falha aparece.
      const motivo = signal.aborted ? "usuario" : "conexao";
      this.despachar(registro, execucao, { tipo: "interrompido", motivo });
      if (!signal.aborted) this.aoDefeito(falha);
    } finally {
      // Só se ainda for a desta execução: uma nova tentativa já pode ter posto a dela.
      if (registro.execucao === execucao) registro.execucao = null;
    }
    await this.concluir(registro, execucao, foto);
  }

  /** Uma tentativa: abre o turno e lê os eventos até o final. O abort sai como exceção. */
  private async tentar(registro: Registro, execucao: Execucao): Promise<Desfecho> {
    const { signal } = execucao.controle;
    try {
      if (await this.adotarConversa(registro, execucao)) return "cedeu";
      const aberto = await this.abrirQuandoDer(registro, execucao);
      execucao.aceita = true;
      registro.aberto = true;
      this.despachar(registro, execucao, { tipo: "aberto", conversaId: aberto.conversaId });
      // O desfecho é o que ESTA leitura viu, e não a fase do turno: quem escuta o erro pode pedir
      // outra tentativa no mesmo instante, e o turno já estaria de novo em andamento.
      let chegouAoFinal = false;
      for await (const evento of aberto.eventos) {
        chegouAoFinal = ehFinal(evento);
        this.receber(registro, execucao, evento);
      }
      // Sem evento final, a conexão fechou no meio.
      return chegouAoFinal ? "final" : "queda";
    } catch (falha) {
      if (signal.aborted) throw falha;
      return erroDaFalha(falha) ?? "queda";
    }
  }

  /**
   * A primeira pergunta de uma conversa vai sem `conversation_id`. Se o pedido anterior caiu antes
   * dos cabeçalhos, a conversa pode ter sido criada sem o navegador saber, e reenviar sem o id
   * criaria outra. Antes de reenviar, o turno é procurado nas conversas mais recentes. A que foi
   * excluída no meio da busca é pulada.
   *
   * A conversa achada pode já ter outro turno desta aba: a pessoa a abriu pela lista e perguntou
   * de novo. Cada conversa tem um turno local só. Se o outro está parado, dá lugar a este, como em
   * `enviar`. Se está em andamento, é este que cede (e a função devolve true).
   */
  private async adotarConversa(registro: Registro, execucao: Execucao): Promise<boolean> {
    const { turno } = execucao;
    if (turno.conversaId !== null || turno.tentativa === 1) return false;
    const { signal } = execucao.controle;
    const recentes = await api<PaginaConversas>(
      `/v1/conversas?arquivadas=false&limite=${CONVERSAS_RECENTES}`,
      { signal },
    );
    for (const resumo of recentes.itens) {
      const conversa = await lerSeExistir(resumo.id, signal);
      // Parado, descartado ou encerrado durante a leitura: nada do que segue mexe em outro turno.
      signal.throwIfAborted();
      if (!conversa?.mensagens.some((mensagem) => mensagem.turno_id === turno.turnoId)) continue;
      const ocupante = this.registroDaConversa(resumo.id);
      if (ocupante && emAndamento(ocupante.turno)) {
        this.ceder(registro, execucao, conversa);
        return true;
      }
      if (ocupante) this.darLugar(ocupante);
      registro.aberto = true;
      this.despachar(registro, execucao, { tipo: "aberto", conversaId: resumo.id });
      return false;
    }
    return false;
  }

  /**
   * A conversa deste turno já tem outra pergunta em andamento. Ele deixa de ser acompanhado e sai
   * daqui sem nunca ter sido o turno da conversa, e a pergunta em andamento segue na tela.
   *
   * O que fica no histórico é o que a API tem dele, na leitura que acabou de achá-lo: se ela já
   * tinha respondido (a resposta se perdeu só no caminho de volta), a resposta fica. Só a pergunta
   * que a API ainda dá como pendente passa a aparecer como interrompida.
   */
  private ceder(registro: Registro, execucao: Execucao, lida: Conversa): void {
    if (registro.execucao !== execucao || execucao.vida.aborted) return;
    const parado = avancar(
      { ...registro.turno, conversaId: lida.id },
      { tipo: "interrompido", motivo: "conexao" },
    );
    const acompanhado = this.registros.get(parado.turnoId) === registro;
    this.registros.delete(parado.turnoId);
    registro.turno = parado;
    execucao.turno = parado;
    gravarLeitura(this.queryClient, lida, parado.turnoId);
    if (acompanhado) this.avisar();
  }

  /** Abre o turno, esperando enquanto a API disser que o pedido anterior dele ainda não terminou. */
  private async abrirQuandoDer(registro: Registro, execucao: Execucao): Promise<TurnoAberto> {
    const { signal } = execucao.controle;
    const { conversaId, turnoId } = execucao.turno;
    for (let n = 0; ; n += 1) {
      try {
        return await abrirTurno({
          // A pergunta como a pessoa escreveu: é a API que troca o CPF pelo token dela.
          pergunta: registro.perguntaOriginal,
          conversaId,
          turnoId,
          signal,
        });
      } catch (falha) {
        const espera = ESPERAS_DO_TURNO_EM_ANDAMENTO_MS[n];
        if (!turnoEmAndamento(falha) || espera === undefined) throw falha;
        await this.esperar(espera, signal);
      }
    }
  }

  private receber(registro: Registro, execucao: Execucao, evento: EventoChat): void {
    if (registro.execucao !== execucao) return;
    this.despachar(registro, execucao, { tipo: "evento", evento });
    // Quem escuta pode ter encerrado tudo dentro do aviso.
    if (execucao.vida.aborted) return;
    const { conversaId, inicio } = execucao.turno;
    if (conversaId === null) return;
    if (registro.nova && !registro.naLista) {
      registro.naLista = true;
      inserirNaLista(this.queryClient, {
        id: conversaId,
        titulo: evento.type === "title" ? evento.title : TITULO_DA_CONVERSA_NOVA,
        titulo_origem: "provisorio",
        arquivada: false,
        compartilhada: false,
        criada_em: inicio,
        atualizada_em: inicio,
      });
    }
    if (evento.type === "title")
      aplicarTitulo(this.queryClient, conversaId, evento.title, evento.provisional);
  }

  /**
   * Acerta o cache com o desfecho e pede a releitura do que o turno mudou na API. O desfecho é o
   * desta tentativa: outra já pode ter começado no mesmo turno. Depois de `encerrar`, não faz
   * nada: a aba saiu desta sessão, e o cache pode nem ser mais o dela.
   */
  private async concluir(registro: Registro, execucao: Execucao, foto: FotoDasListas | null): Promise<void> {
    const { queryClient } = this;
    const { turno, vida } = execucao;
    if (vida.aborted) return;
    if (turno.fase === "erro") {
      // A subida só é desfeita se a API nunca abriu o turno: aí a conversa não subiu de verdade.
      if (foto && !execucao.aceita) restaurarListas(queryClient, foto, vida);
      if (turno.erro.saida === "entrar") {
        this.aoExpirarSessao();
        return;
      }
    }
    if (turno.fase === "respondida" && turno.conversaId !== null) {
      // Uma leitura da conversa em curso traria o turno ainda pendente e apagaria a resposta.
      await queryClient.cancelQueries({ queryKey: chaves.conversa(turno.conversaId) });
      if (vida.aborted) return;
      gravarTurno(queryClient, turno, { nova: registro.nova });
      if (this.registros.get(turno.turnoId) === registro && registro.turno === turno) {
        this.registros.delete(turno.turnoId);
        this.avisar();
      }
    }
    // O aviso acima pode ter encerrado tudo.
    if (vida.aborted) return;
    reler(queryClient, turno.conversaId, { conversaJa: turno.fase !== "interrompida", vida });
    if (execucao.aceita && turno.conversaId !== null && tituloPodeChegarDepois(queryClient, turno)) {
      void this.relerOTituloDepois(turno.conversaId, vida);
    }
  }

  /** `vida` é a da tentativa que marcou a releitura: `encerrar` desiste dela. */
  private async relerOTituloDepois(conversaId: string, vida: AbortSignal): Promise<void> {
    try {
      await this.esperar(RELEITURA_DO_TITULO_MS, vida);
    } catch {
      return;
    }
    reler(this.queryClient, conversaId, { vida });
  }
}
