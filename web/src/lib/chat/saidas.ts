/**
 * As conversas que saíram da lista porque a pessoa as excluiu nesta aba, e o desfazer da última.
 *
 * Vive acima da lista, como as Edicoes. A lista esconde a excluída e a tela da conversa diz que ela foi
 * excluída, venha o dado de onde vier: a leitura que começou antes e a página que ainda estava a caminho
 * não a trazem de volta. Desfazer a devolve ao lugar dela na hora.
 */
import type { QueryClient } from "@tanstack/react-query";
import { api, ErroApi, irParaLogin, sessaoExpirou } from "@/lib/api/cliente";
import type { Conversa, ConversaExcluida, ConversaResumo } from "@/lib/api/tipos";
import { devolverConversa, reler } from "./cache";

/** Sem resposta neste tempo, a tela diz que não sabe se deu certo. */
const PRAZO_MS = 15_000;
/** Por quanto tempo a API desfaz, quando a resposta não diz: a exclusão que já estava feita. */
const DESFAZER_MS = 30_000;

/** A última saída, enquanto há o que dizer dela. */
export interface AvisoDeSaida {
  readonly conversaId: string;
  /** Até quando a API desfaz, no relógio deste navegador. */
  readonly ate: number;
  /** `naoVoltou`: a API não confirmou que ela voltou. `tarde`: a API não a devolve mais. */
  readonly fase: "feita" | "desfazendo" | "naoVoltou" | "tarde";
}

type DesfechoDaExclusao = "feita" | "naoSaiu" | "nada";

const rota = (conversaId: string) => `/v1/conversas/${encodeURIComponent(conversaId)}`;
const naoExiste = (erro: unknown) => erro instanceof ErroApi && erro.status === 404;

export class Saidas {
  private ids: ReadonlySet<string> = new Set();
  private ultima: AvisoDeSaida | null = null;
  private readonly emCurso = new Set<string>();
  private readonly ouvintes = new Set<() => void>();

  /** `aoAcabar`: esta conversa não volta mais. */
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
  readonly aviso = (): AvisoDeSaida | null => this.ultima;

  /**
   * `naoSaiu`: a API não confirmou, e pode ou não ter excluído. A releitura mostra. `nada`: não há o que
   * contar, porque a sessão terminou ou porque já há um pedido no ar, e o desfecho é de quem o fez.
   */
  async excluir(conversaId: string): Promise<DesfechoDaExclusao> {
    if (this.emCurso.has(conversaId)) return "nada";
    this.emCurso.add(conversaId);
    try {
      return await this.pedirExclusao(conversaId);
    } finally {
      this.emCurso.delete(conversaId);
    }
  }

  private async pedirExclusao(conversaId: string): Promise<DesfechoDaExclusao> {
    let desfazerMs = DESFAZER_MS;
    try {
      const resposta = await api<ConversaExcluida>(rota(conversaId), {
        method: "DELETE",
        signal: AbortSignal.timeout(PRAZO_MS),
      });
      desfazerMs = Date.parse(resposta.desfazer_ate) - Date.parse(resposta.excluida_em);
    } catch (erro) {
      if (sessaoExpirou(erro)) {
        irParaLogin();
        return "nada";
      }
      // Já não existe: pode ter sido o pedido anterior desta aba, que ficou sem resposta.
      if (!naoExiste(erro)) {
        reler(this.queryClient, conversaId);
        return "naoSaiu";
      }
    }
    this.largarAviso();
    this.ids = new Set(this.ids).add(conversaId);
    this.ultima = { conversaId, ate: Date.now() + desfazerMs, fase: "feita" };
    this.avisar();
    return "feita";
  }

  /** Devolve a última conversa excluída. */
  async desfazer(): Promise<"voltou" | "naoVoltou" | "tarde" | "nada"> {
    const aviso = this.ultima;
    if (aviso === null || aviso.fase === "desfazendo" || aviso.fase === "tarde") return "nada";
    const { conversaId } = aviso;
    this.ultima = { ...aviso, fase: "desfazendo" };
    this.avisar();
    const resposta = await this.restaurar(conversaId);
    if (resposta === "nada") return resposta;
    const desfecho = typeof resposta === "string" ? resposta : "voltou";
    if (typeof resposta !== "string") devolverConversa(this.queryClient, resposta);
    // Outra exclusão pode ter tomado o lugar do aviso enquanto a resposta não vinha.
    const naTela = this.ultima?.conversaId === conversaId;
    if (desfecho === "voltou" || (desfecho === "naoVoltou" && !naTela)) this.mostrar(conversaId);
    else if (!naTela) this.aoAcabar(conversaId);
    if (naTela) this.ultima = desfecho === "voltou" ? null : { ...aviso, fase: desfecho };
    this.avisar();
    return desfecho;
  }

  /** O aviso sai da tela, e não dá mais para desfazer. */
  fechar(): void {
    if (this.ultima === null || this.ultima.fase === "desfazendo") return;
    this.largarAviso();
    this.avisar();
  }

  /** A conversa, se ela voltou. */
  private async restaurar(conversaId: string): Promise<ConversaResumo | "naoVoltou" | "tarde" | "nada"> {
    const signal = AbortSignal.timeout(PRAZO_MS);
    try {
      return await api<ConversaResumo>(`${rota(conversaId)}/restaurar`, { method: "POST", signal });
    } catch (erro) {
      if (sessaoExpirou(erro)) {
        irParaLogin();
        return "nada";
      }
      // A API responde 404 depois do prazo e também para a que já voltou: pode ter sido o pedido
      // anterior, que ficou sem resposta. Só lendo a conversa se sabe.
      try {
        return await api<Conversa>(rota(conversaId), { signal });
      } catch (daLeitura) {
        return naoExiste(erro) && naoExiste(daLeitura) ? "tarde" : "naoVoltou";
      }
    }
  }

  private largarAviso(): void {
    if (this.ultima === null) return;
    const { conversaId, fase } = this.ultima;
    this.ultima = null;
    // Sem saber se ela voltou, quem diz é a API. A que está voltando espera a resposta.
    if (fase === "naoVoltou") return this.mostrar(conversaId);
    reler(this.queryClient, null);
    if (fase !== "desfazendo") this.aoAcabar(conversaId);
  }

  /** A conversa volta a ser o que a API diz dela. */
  private mostrar(conversaId: string): void {
    const ids = new Set(this.ids);
    ids.delete(conversaId);
    this.ids = ids;
    reler(this.queryClient, conversaId);
  }

  private avisar(): void {
    for (const ouvinte of [...this.ouvintes]) ouvinte();
  }
}
