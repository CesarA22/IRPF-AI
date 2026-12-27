/**
 * As conversas que saíram da lista porque a pessoa as excluiu nesta aba, cada uma com o desfazer dela.
 *
 * Vive acima da lista, como as Edicoes.
 *
 * - A lista esconde a excluída e a tela da conversa diz que ela foi excluída, venha o dado de onde vier: a
 *   leitura que começou antes e a página que ainda estava a caminho não a trazem de volta. Desfazer a
 *   devolve ao lugar dela na hora.
 * - Cada uma tem o seu aviso. O que acontece com uma não mexe no aviso das outras, nem em quem está nele.
 * - Ela acaba quando não dá mais para desfazer: o aviso saiu da tela, ou o prazo da API passou. O prazo
 *   corre aqui, com ou sem o aviso à vista.
 * - O desfazer que ficou sem resposta pode ou não ter valido. Até a API dizer, ela continua excluída.
 */
import type { QueryClient } from "@tanstack/react-query";
import { api, ErroApi, irParaLogin, sessaoExpirou } from "@/lib/api/cliente";
import type { Conversa, ConversaExcluida, ConversaResumo } from "@/lib/api/tipos";
import { devolverConversa, reler } from "./cache";

/** Sem resposta neste tempo, a tela diz que não sabe se deu certo. */
const PRAZO_MS = 15_000;
/** Por quanto tempo a API desfaz, quando a resposta não diz: a exclusão que já estava feita. */
const DESFAZER_MS = 30_000;
/** A consulta que confere se a conversa voltou. */
const CONFERENCIA = "conferencia-da-volta";
/** Entre uma vez e outra: 1 s, 2, 4, até chegar a 30 s. */
const esperaDaConferencia = (vez: number) => Math.min(1_000 * 2 ** vez, 30_000);

/** Uma conversa que saiu, enquanto há o que dizer dela. */
export interface AvisoDeSaida {
  readonly conversaId: string;
  /** O nome que ela tinha ao sair. */
  readonly titulo: string;
  /** Até quando a API desfaz, no relógio deste navegador. */
  readonly ate: number;
  /** `naoVoltou`: a API não confirmou que ela voltou. `tarde`: a API não a devolve mais. */
  readonly fase: "feita" | "desfazendo" | "naoVoltou" | "tarde";
}

type DaLista = Pick<ConversaResumo, "id" | "titulo">;
type DesfechoDaExclusao = "feita" | "naoSaiu" | "nada";

/** Uma conversa excluída nesta aba. */
interface Excluida {
  /** `emDuvida`: o desfazer ficou sem resposta, e ela pode ter voltado. `acabou`: não volta mais. */
  estado: "excluida" | "voltando" | "emDuvida" | "acabou";
  /** O aviso dela saiu da tela, ou o prazo da API passou. */
  semDesfazer: boolean;
  readonly prazo: ReturnType<typeof setTimeout>;
}

const rota = (conversaId: string) => `/v1/conversas/${encodeURIComponent(conversaId)}`;
const naoExiste = (erro: unknown) => erro instanceof ErroApi && erro.status === 404;

/** A sessão terminou: quem pediu não tem mais o que contar. */
function foiParaLogin(erro: unknown): boolean {
  if (sessaoExpirou(erro)) irParaLogin();
  return sessaoExpirou(erro);
}

/** A conversa, ou null se a API diz que ela não existe. */
async function ler(conversaId: string): Promise<Conversa | null> {
  try {
    return await api<Conversa>(rota(conversaId), { signal: AbortSignal.timeout(PRAZO_MS) });
  } catch (erro) {
    if (naoExiste(erro)) return null;
    throw erro;
  }
}

export class Saidas {
  private readonly porId = new Map<string, Excluida>();
  /** As de `porId`, num conjunto que só é outro quando elas mudam. */
  private ids: ReadonlySet<string> = new Set();
  private naTela: readonly AvisoDeSaida[] = [];
  private readonly emCurso = new Set<string>();
  private readonly ouvintes = new Set<() => void>();

  /** `aoAcabar`: esta conversa não volta mais. Chamado uma vez para cada uma. */
  constructor(
    private readonly queryClient: QueryClient,
    private readonly aoAcabar: (conversaId: string) => void,
  ) {}

  /** Avisa a cada mudança. Devolve a função que cancela a assinatura. */
  readonly assinar = (ouvinte: () => void): (() => void) => {
    this.ouvintes.add(ouvinte);
    return () => void this.ouvintes.delete(ouvinte);
  };

  readonly excluidas = (): ReadonlySet<string> => this.ids;
  /** Do mais novo para o mais antigo. */
  readonly avisos = (): readonly AvisoDeSaida[] => this.naTela;

  /**
   * `naoSaiu`: a API não confirmou, e pode ou não ter excluído. A releitura mostra. `nada`: não há o que
   * contar, porque a sessão terminou ou porque já há um pedido no ar, e o desfecho é de quem o fez.
   */
  async excluir(conversa: DaLista): Promise<DesfechoDaExclusao> {
    if (this.emCurso.has(conversa.id)) return "nada";
    this.emCurso.add(conversa.id);
    try {
      return await this.pedirExclusao(conversa);
    } finally {
      this.emCurso.delete(conversa.id);
    }
  }

  private async pedirExclusao({ id: conversaId, titulo }: DaLista): Promise<DesfechoDaExclusao> {
    let desfazerMs = DESFAZER_MS;
    try {
      const resposta = await api<ConversaExcluida>(rota(conversaId), {
        method: "DELETE",
        signal: AbortSignal.timeout(PRAZO_MS),
      });
      desfazerMs = Date.parse(resposta.desfazer_ate) - Date.parse(resposta.excluida_em);
    } catch (erro) {
      if (foiParaLogin(erro)) return "nada";
      // Já não existe: pode ter sido o pedido anterior desta aba, que ficou sem resposta.
      if (!naoExiste(erro)) {
        reler(this.queryClient, conversaId);
        return "naoSaiu";
      }
    }
    const prazo = setTimeout(() => this.perderDesfazer(conversaId), desfazerMs);
    this.porId.set(conversaId, { estado: "excluida", semDesfazer: false, prazo });
    this.ids = new Set(this.porId.keys());
    this.naTela = [{ conversaId, titulo, ate: Date.now() + desfazerMs, fase: "feita" }, ...this.naTela];
    this.avisar();
    return "feita";
  }

  /** Devolve a conversa à lista. */
  async desfazer(conversaId: string): Promise<"voltou" | "naoVoltou" | "tarde" | "nada"> {
    const excluida = this.porId.get(conversaId);
    if (!excluida || excluida.estado === "voltando") return "nada";
    if (excluida.estado === "acabou") return this.dizer(conversaId, "tarde");
    excluida.estado = "voltando";
    this.dizer(conversaId, "desfazendo");
    void this.queryClient.cancelQueries({ queryKey: [CONFERENCIA, conversaId] });
    const resposta = await this.restaurar(conversaId);
    if (resposta === "nada") return resposta;
    if (typeof resposta !== "string") {
      this.devolver(resposta);
      return "voltou";
    }
    if (resposta === "tarde") {
      this.acabar(conversaId, excluida);
    } else {
      excluida.estado = "emDuvida";
      this.decidir(conversaId, excluida);
    }
    return this.dizer(conversaId, resposta);
  }

  /** O aviso dela sai da tela, e não dá mais para desfazer. Com o desfazer no ar, ele espera a resposta. */
  fechar(conversaId: string): void {
    const aviso = this.naTela.find((aviso) => aviso.conversaId === conversaId);
    if (!aviso || aviso.fase === "desfazendo") return;
    this.tirarAviso(conversaId);
    reler(this.queryClient, null);
    this.perderDesfazer(conversaId);
    this.avisar();
  }

  /** A aba vai sair do app: nada mais acaba nem é perguntado. */
  encerrar(): void {
    for (const { prazo } of this.porId.values()) clearTimeout(prazo);
    void this.queryClient.cancelQueries({ queryKey: [CONFERENCIA] });
  }

  /** A conversa, se ela voltou. */
  private async restaurar(conversaId: string): Promise<ConversaResumo | "naoVoltou" | "tarde" | "nada"> {
    try {
      const signal = AbortSignal.timeout(PRAZO_MS);
      return await api<ConversaResumo>(`${rota(conversaId)}/restaurar`, { method: "POST", signal });
    } catch (erro) {
      if (foiParaLogin(erro)) return "nada";
      // A API responde 404 depois do prazo e também para a que já voltou: pode ter sido o pedido
      // anterior, que ficou sem resposta. Só lendo a conversa se sabe.
      try {
        return (await ler(conversaId)) ?? (naoExiste(erro) ? "tarde" : "naoVoltou");
      } catch (daLeitura) {
        return foiParaLogin(daLeitura) ? "nada" : "naoVoltou";
      }
    }
  }

  private tirarAviso(conversaId: string): void {
    this.naTela = this.naTela.filter((aviso) => aviso.conversaId !== conversaId);
  }

  private perderDesfazer(conversaId: string): void {
    const excluida = this.porId.get(conversaId);
    if (!excluida || excluida.semDesfazer) return;
    excluida.semDesfazer = true;
    this.decidir(conversaId, excluida);
  }

  /** Sem o desfazer, ela acaba. A que está voltando espera a resposta, e a que pode ter voltado, a API. */
  private decidir(conversaId: string, excluida: Excluida): void {
    if (!excluida.semDesfazer) return;
    if (excluida.estado === "excluida") this.acabar(conversaId, excluida);
    if (excluida.estado === "emDuvida") void this.conferir(conversaId, excluida);
  }

  /** Pergunta à API se ela voltou, até ter resposta. */
  private async conferir(conversaId: string, excluida: Excluida): Promise<void> {
    let conversa: Conversa | null;
    try {
      conversa = await this.queryClient.fetchQuery({
        queryKey: [CONFERENCIA, conversaId],
        queryFn: () => ler(conversaId),
        retry: (_, erro) => !sessaoExpirou(erro),
        retryDelay: esperaDaConferencia,
        gcTime: 0,
      });
    } catch {
      // A pessoa pediu de novo, e a resposta é a desse pedido. Ou a sessão terminou, e o app vai ao login.
      return;
    }
    if (conversa) return this.devolver(conversa);
    this.acabar(conversaId, excluida);
    this.dizer(conversaId, "tarde");
  }

  private acabar(conversaId: string, excluida: Excluida): void {
    clearTimeout(excluida.prazo);
    excluida.estado = "acabou";
    this.aoAcabar(conversaId);
  }

  /** Ela volta ao lugar dela, e o que foi lido antes é relido. */
  private devolver(conversa: ConversaResumo): void {
    clearTimeout(this.porId.get(conversa.id)?.prazo);
    this.porId.delete(conversa.id);
    this.ids = new Set(this.porId.keys());
    devolverConversa(this.queryClient, conversa);
    reler(this.queryClient, conversa.id);
    this.tirarAviso(conversa.id);
    this.avisar();
  }

  /** O que o aviso dela diz, se ainda está na tela. */
  private dizer<F extends AvisoDeSaida["fase"]>(conversaId: string, fase: F): F {
    this.naTela = this.naTela.map((aviso) => (aviso.conversaId === conversaId ? { ...aviso, fase } : aviso));
    this.avisar();
    return fase;
  }

  private avisar(): void {
    for (const ouvinte of [...this.ouvintes]) ouvinte();
  }
}
