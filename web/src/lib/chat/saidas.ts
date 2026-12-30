/**
 * As conversas que saíram da lista a pedido da pessoa nesta aba (excluídas, arquivadas ou desarquivadas),
 * cada uma com o desfazer dela.
 *
 * Vive acima da lista, como as Edicoes.
 *
 * - A lista só muda com a resposta da API.
 * - Um pedido de cada vez por conversa: dois que se cruzam no caminho podem valer na ordem trocada. Repetir
 *   o que está no ar não é outra tentativa, e o desfecho é de quem o fez.
 * - Cada uma tem o seu aviso. O que acontece com uma não mexe no aviso das outras, nem em quem está nele. A
 *   conversa que sai de novo troca o que o aviso dela diz.
 *
 * Sobre as excluídas:
 *
 * - A lista as esconde e a tela da conversa diz que ela foi excluída, venha o dado de onde vier: a leitura
 *   que começou antes e a página que ainda estava a caminho não as trazem de volta. Desfazer devolve a
 *   conversa ao lugar dela na hora.
 * - Ela acaba quando não dá mais para desfazer: o aviso saiu da tela, ou o prazo da API passou. O prazo
 *   corre aqui, com ou sem o aviso à vista.
 * - O desfazer que ficou sem resposta pode ou não ter valido. Até a API dizer, ela continua excluída.
 */
import type { QueryClient } from "@tanstack/react-query";
import { api, ErroApi, irParaLogin, sessaoExpirou } from "@/lib/api/cliente";
import type { Conversa, ConversaExcluida, ConversaResumo } from "@/lib/api/tipos";
import { aplicarLugar, conversaNaTela, nomeDeAntesDoPedido, reler } from "./cache";

/** Sem resposta neste tempo, a tela diz que não sabe se deu certo. */
const PRAZO_MS = 15_000;
/** Por quanto tempo o desfazer é oferecido, quando a API não diz até quando o aceita. */
const DESFAZER_MS = 30_000;
/** A consulta que confere se a conversa voltou. */
const CONFERENCIA = "conferencia-da-volta";
/** Entre uma vez e outra: 1 s, 2, 4, até chegar a 30 s. */
const esperaDaConferencia = (vez: number) => Math.min(1_000 * 2 ** vez, 30_000);

/** Sair da lista principal para a das arquivadas, ou o contrário. */
export type Arquivo = "arquivar" | "desarquivar";
export type Saida = "excluir" | Arquivo;

/** O que se guarda da conversa que sai. */
export type DaLista = Pick<ConversaResumo, "id" | "titulo">;

/** Uma conversa que saiu, enquanto há o que dizer dela. */
export interface AvisoDeSaida {
  readonly conversaId: string;
  /** O nome que ela tinha ao sair, ou o que a API confirmou depois. */
  readonly titulo: string;
  readonly saida: Saida;
  /** Até quando o desfazer é oferecido, no relógio deste navegador. */
  readonly ate: number;
  /**
   * `naoSaiu`: a API não confirmou que ela saiu. `naoVoltou`: a API não confirmou que ela voltou.
   * `tarde`: a API não a devolve mais.
   */
  readonly fase: "naoSaiu" | "feita" | "desfazendo" | "naoVoltou" | "tarde";
}

/**
 * O que não foi confirmado pode ou não ter valido, e a releitura mostra. `nada`: não há o que contar, porque
 * a sessão terminou ou porque o desfecho é de outro pedido.
 */
type DesfechoDaSaida = "feita" | "naoSaiu" | "nada";
type DesfechoDaVolta = "voltou" | "naoVoltou" | "tarde" | "nada";

/** Um pedido que ainda não terminou. */
interface EmCurso {
  readonly pedido: Saida | "desfazer";
  readonly desfecho: Promise<unknown>;
  /** O nome que a API confirmou com ele no ar: a resposta pode trazer o de antes. */
  nome?: Pick<ConversaResumo, "titulo" | "titulo_origem">;
}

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
  /** O último pedido de cada conversa que ainda não terminou. */
  private readonly emCurso = new Map<string, EmCurso>();
  private readonly ouvintes = new Set<() => void>();

  /** `aoAcabar`: esta conversa foi excluída e não volta mais. Chamado uma vez para cada uma. */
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

  /** Há um pedido no ar que muda esta conversa de lugar. */
  ocupada(conversaId: string): boolean {
    return this.emCurso.has(conversaId);
  }

  excluir(conversa: DaLista): Promise<DesfechoDaSaida> {
    return this.naVez(conversa.id, "excluir", () => this.pedirExclusao(conversa));
  }

  arquivar(conversa: DaLista, saida: Arquivo): Promise<DesfechoDaSaida> {
    return this.naVez(conversa.id, saida, () => this.pedirArquivo(conversa, saida));
  }

  /** Devolve a conversa ao lugar de onde ela saiu. */
  async desfazer(conversaId: string): Promise<DesfechoDaVolta> {
    const aviso = this.avisoDa(conversaId);
    if (!aviso || aviso.fase === "naoSaiu") return "nada";
    if (aviso.fase === "tarde" || this.porId.get(conversaId)?.estado === "acabou") {
      this.dizer(conversaId, { fase: "tarde" });
      this.avisar();
      return "tarde";
    }
    this.dizer(conversaId, { fase: "desfazendo" });
    return this.naVez(conversaId, "desfazer", () => this.pedirVolta(conversaId));
  }

  /** A API confirmou outro nome para esta conversa. */
  readonly renomear = ({ id, titulo, titulo_origem }: ConversaResumo): void => {
    const noAr = this.emCurso.get(id);
    if (noAr) noAr.nome = { titulo, titulo_origem };
    this.dizer(id, { titulo });
    this.avisar();
  };

  /**
   * O nome que a tela mostra agora: ele pode ter mudado desde o pedido. Fora das listas, é o que o aviso
   * guarda, a não ser que a página aberta diga um mais novo.
   */
  nomeDe({ id, titulo }: DaLista): string {
    return (conversaNaTela(this.queryClient, id) ?? this.avisoDa(id))?.titulo ?? titulo;
  }

  /** O aviso dela sai da tela, e não dá mais para desfazer. Com um pedido no ar, ele espera a resposta. */
  fechar(conversaId: string): void {
    const aviso = this.avisoDa(conversaId);
    if (!aviso || this.ocupada(conversaId)) return;
    this.tirarAviso(conversaId);
    if (aviso.saida === "excluir") {
      reler(this.queryClient, null);
      this.perderDesfazer(conversaId);
    }
    this.avisar();
  }

  /** A aba vai sair do app: nada mais acaba nem é perguntado. */
  encerrar(): void {
    for (const { prazo } of this.porId.values()) clearTimeout(prazo);
    void this.queryClient.cancelQueries({ queryKey: [CONFERENCIA] });
  }

  /**
   * Outro pedido para a mesma conversa espera a vez. Quem assina é avisado quando ele entra e quando termina,
   * já com tudo o que ele mudou.
   */
  private async naVez<D extends string>(
    conversaId: string,
    pedido: Saida | "desfazer",
    pedir: () => Promise<D>,
  ): Promise<D | "nada"> {
    const antes = this.emCurso.get(conversaId);
    if (antes?.pedido === pedido) return "nada";
    const desfecho = antes ? antes.desfecho.then(pedir) : pedir();
    const este: EmCurso = { pedido, desfecho, nome: antes?.nome };
    this.emCurso.set(conversaId, este);
    this.avisar();
    try {
      return await desfecho;
    } finally {
      if (this.emCurso.get(conversaId) === este) this.emCurso.delete(conversaId);
      this.avisar();
    }
  }

  private async pedirExclusao(conversa: DaLista): Promise<DesfechoDaSaida> {
    let desfazerMs = DESFAZER_MS;
    try {
      const resposta = await api<ConversaExcluida>(rota(conversa.id), {
        method: "DELETE",
        signal: AbortSignal.timeout(PRAZO_MS),
      });
      desfazerMs = Date.parse(resposta.desfazer_ate) - Date.parse(resposta.excluida_em);
    } catch (erro) {
      if (foiParaLogin(erro)) return "nada";
      // Já não existe: pode ter sido o pedido anterior desta aba, que ficou sem resposta.
      if (!naoExiste(erro)) {
        reler(this.queryClient, conversa.id);
        return "naoSaiu";
      }
    }
    const prazo = setTimeout(() => this.perderDesfazer(conversa.id), desfazerMs);
    this.porId.set(conversa.id, { estado: "excluida", semDesfazer: false, prazo });
    this.ids = new Set(this.porId.keys());
    this.porAviso(conversa, "excluir", "feita", desfazerMs);
    return "feita";
  }

  private async pedirArquivo(pedida: DaLista, saida: Arquivo): Promise<DesfechoDaSaida> {
    // O que a tela diz dela quando o pedido sai. A linha pode deixar a lista antes de a resposta chegar, e o
    // nome que a página já tinha, e ainda repete, não vale por ela.
    const conversa = { id: pedida.id, titulo: this.nomeDe(pedida) };
    const eraDeAntes = nomeDeAntesDoPedido(this.queryClient, conversa.id);
    const resposta = await this.guardar(conversa.id, saida === "arquivar");
    if (resposta === "nada") return resposta;
    eraDeAntes();
    const fase = typeof resposta === "string" ? "naoSaiu" : "feita";
    // Antes de ela mudar de lista: depois, pode não estar em nenhuma das carregadas.
    this.porAviso(conversa, saida, fase, DESFAZER_MS);
    if (typeof resposta === "string") reler(this.queryClient, conversa.id);
    else this.mudarDeLista(resposta);
    return fase;
  }

  private async pedirVolta(conversaId: string): Promise<DesfechoDaVolta> {
    const aviso = this.avisoDa(conversaId);
    // Enquanto este esperava a vez, a conversa saiu de novo: o aviso já é o da nova saída.
    if (aviso?.fase !== "desfazendo") return "nada";
    const { saida } = aviso;
    const resposta = await (saida === "excluir"
      ? this.restaurar(conversaId)
      : this.guardar(conversaId, saida === "desarquivar"));
    if (resposta === "nada") return resposta;
    if (typeof resposta !== "string") {
      this.devolver(resposta);
      return "voltou";
    }
    if (saida === "excluir") this.naoVoltou(conversaId, resposta);
    else reler(this.queryClient, conversaId);
    this.dizer(conversaId, { fase: resposta });
    return resposta;
  }

  /** A conversa como a API a deixou, arquivada ou não. */
  private async guardar(
    conversaId: string,
    arquivada: boolean,
  ): Promise<ConversaResumo | "naoVoltou" | "tarde" | "nada"> {
    try {
      const signal = AbortSignal.timeout(PRAZO_MS);
      return await api<ConversaResumo>(rota(conversaId), { method: "PATCH", corpo: { arquivada }, signal });
    } catch (erro) {
      if (foiParaLogin(erro)) return "nada";
      return naoExiste(erro) ? "tarde" : "naoVoltou";
    }
  }

  /** A conversa excluída, se ela voltou. */
  private async restaurar(conversaId: string): Promise<ConversaResumo | "naoVoltou" | "tarde" | "nada"> {
    this.porId.get(conversaId)!.estado = "voltando";
    void this.queryClient.cancelQueries({ queryKey: [CONFERENCIA, conversaId] });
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

  private naoVoltou(conversaId: string, resposta: "naoVoltou" | "tarde"): void {
    const excluida = this.porId.get(conversaId)!;
    if (resposta === "tarde") return this.acabar(conversaId, excluida);
    excluida.estado = "emDuvida";
    this.decidir(conversaId, excluida);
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
    if (conversa) this.devolver(conversa);
    else {
      this.acabar(conversaId, excluida);
      this.dizer(conversaId, { fase: "tarde" });
    }
    this.avisar();
  }

  private acabar(conversaId: string, excluida: Excluida): void {
    clearTimeout(excluida.prazo);
    excluida.estado = "acabou";
    this.aoAcabar(conversaId);
  }

  private devolver(conversa: ConversaResumo): void {
    clearTimeout(this.porId.get(conversa.id)?.prazo);
    if (this.porId.delete(conversa.id)) this.ids = new Set(this.porId.keys());
    this.mudarDeLista(conversa);
    this.tirarAviso(conversa.id);
  }

  /** Ela vai para o lugar dela, e o que foi lido antes é relido. */
  private mudarDeLista(conversa: ConversaResumo): void {
    aplicarLugar(this.queryClient, { ...conversa, ...this.emCurso.get(conversa.id)?.nome });
    reler(this.queryClient, conversa.id);
  }

  private avisoDa(conversaId: string): AvisoDeSaida | undefined {
    return this.naTela.find((aviso) => aviso.conversaId === conversaId);
  }

  /** O aviso da conversa que saiu entra na frente. O que ela já tinha é trocado onde está. */
  private porAviso(conversa: DaLista, saida: Saida, fase: AvisoDeSaida["fase"], porMs: number): void {
    const { id } = conversa;
    // O nome de agora: ele pode ter mudado com o pedido no ar.
    const { titulo } = conversaNaTela(this.queryClient, id) ?? this.emCurso.get(id)?.nome ?? conversa;
    const novo: AvisoDeSaida = { conversaId: id, titulo, saida, ate: Date.now() + porMs, fase };
    this.naTela = this.avisoDa(id)
      ? this.naTela.map((aviso) => (aviso.conversaId === id ? novo : aviso))
      : [novo, ...this.naTela];
  }

  private tirarAviso(conversaId: string): void {
    this.naTela = this.naTela.filter((aviso) => aviso.conversaId !== conversaId);
  }

  /** O que muda no aviso dela, se ainda está na tela. */
  private dizer(conversaId: string, mudanca: Partial<Pick<AvisoDeSaida, "fase" | "titulo">>): void {
    this.naTela = this.naTela.map((aviso) =>
      aviso.conversaId === conversaId ? { ...aviso, ...mudanca } : aviso,
    );
  }

  private avisar(): void {
    for (const ouvinte of [...this.ouvintes]) ouvinte();
  }
}
