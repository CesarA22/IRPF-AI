/**
 * O nome que a pessoa está dando a uma conversa, até a API confirmar ou ela desistir.
 *
 * Vive acima da lista, como o Conversador: a gaveta do celular fecha, a releitura da lista falha, e o
 * pedido em curso e o texto que a API não confirmou continuam aqui. A linha que volta à tela os
 * encontra.
 *
 * - Um pedido de cada vez por conversa: dois que se cruzam no caminho podem ser gravados na ordem
 *   trocada.
 * - Nada é reenviado sem a pessoa pedir.
 * - O texto como foi escrito pode ter um CPF. Ele fica só aqui e no pedido: por isso esta gravação não
 *   é uma mutação do TanStack Query, que guardaria o texto no cache dela.
 */
import type { QueryClient } from "@tanstack/react-query";
import { api, ErroApi, irParaLogin, sessaoExpirou } from "@/lib/api/cliente";
import type { ConversaResumo } from "@/lib/api/tipos";
import { aplicarEdicao, reler } from "./cache";

/** O teto do nome na API, em caracteres. */
export const MAXIMO_DO_NOME = 120;

/** Sem resposta neste tempo, a tela diz que não sabe se deu certo. */
const PRAZO_MS = 15_000;

export interface Edicao {
  /** O que está no campo, como a pessoa escreveu. */
  readonly texto: string;
  /**
   * O nome que a conversa mostrava quando o campo abriu. Null depois de um pedido sem confirmação, que
   * pode tê-lo trocado.
   */
  readonly anterior: string | null;
  /** `falhou`: a API não confirmou o último pedido, que pode ou não ter sido gravado. */
  readonly fase: "escrevendo" | "gravando" | "falhou";
}

/**
 * `longo`: o nome passou do teto, e nada foi pedido. `nada`: não houve pedido, ou ele não chegou a um
 * desfecho que se possa contar.
 */
export type DesfechoDaEdicao = "confirmada" | "falhou" | "longo" | "nada";

/**
 * O nome é o de antes ou o que a conversa já mostra (`atual`). Depois de um pedido sem confirmação, o que ela
 * mostra também é dúvida.
 */
const intacto = ({ texto, anterior }: Edicao, atual: string) =>
  anterior !== null && [anterior, atual].includes(texto.trim());

/**
 * Quantos caracteres o nome tem, se passou do teto. O nome intacto não passa, qualquer que seja o tamanho: a
 * API já trocou cada ligadura ("ﬁ") por duas letras depois de contar, e há nomes gravados assim. A conta é a
 * dela: em `length`, o que sai do plano básico (um emoji) vale por dois.
 */
export function excessoDoNome(edicao: Edicao, atual: string): number | null {
  const total = [...edicao.texto.trim()].length;
  return total > MAXIMO_DO_NOME && !intacto(edicao, atual) ? total : null;
}

export class Edicoes {
  private readonly porConversa = new Map<string, Edicao>();
  private ids: readonly string[] = [];
  private readonly ouvintes = new Set<() => void>();

  /** `aoConfirmar`: a API confirmou o nome desta conversa. Para quem o mostra fora das listas. */
  constructor(
    private readonly queryClient: QueryClient,
    private readonly aoConfirmar: (conversa: ConversaResumo) => void = () => {},
  ) {}

  /** Avisa a cada mudança de qualquer edição. Devolve a função que cancela a assinatura. */
  readonly assinar = (ouvinte: () => void): (() => void) => {
    this.ouvintes.add(ouvinte);
    return () => void this.ouvintes.delete(ouvinte);
  };

  da(conversaId: string): Edicao | null {
    return this.porConversa.get(conversaId) ?? null;
  }

  /** As conversas com o nome em edição. A lista só é outra quando uma edição começa ou acaba. */
  readonly emEdicao = (): readonly string[] => this.ids;

  /** Há algum nome que a API não confirmou, esperando a pessoa. */
  readonly algumaFalhou = (): boolean => [...this.porConversa.values()].some(({ fase }) => fase === "falhou");

  /** A edição que já existe continua como está: pode haver um pedido dela em curso. */
  abrir(conversaId: string, nome: string): void {
    if (this.porConversa.has(conversaId)) return;
    this.mudar(conversaId, { texto: nome, anterior: nome, fase: "escrevendo" });
  }

  escrever(conversaId: string, texto: string): void {
    const edicao = this.porConversa.get(conversaId);
    if (edicao && edicao.fase !== "gravando")
      this.mudar(conversaId, { ...edicao, texto, fase: "escrevendo" });
  }

  /** O pedido que já saiu não se desfaz: com ele em curso, não há do que desistir. */
  desistir(conversaId: string): void {
    const edicao = this.porConversa.get(conversaId);
    if (!edicao || edicao.fase === "gravando") return;
    this.mudar(conversaId, null);
    // O pedido que ficou sem confirmação pode ter valido: a tela volta a mostrar o que a API tem.
    if (edicao.anterior === null) reler(this.queryClient, conversaId);
  }

  /**
   * Grava o que está no campo. Vazio ou intacto, não há o que gravar, e a edição acaba. Acima do teto, ela
   * espera a pessoa. `atual`: o nome que a conversa mostra.
   *
   * A lista só muda com a resposta, e o nome que vale é o dela.
   */
  async gravar(conversaId: string, atual: string): Promise<DesfechoDaEdicao> {
    const edicao = this.porConversa.get(conversaId);
    if (!edicao || edicao.fase === "gravando") return "nada";
    const titulo = edicao.texto.trim();
    if (titulo === "" || intacto(edicao, atual)) {
      this.desistir(conversaId);
      return "nada";
    }
    if (excessoDoNome(edicao, atual) !== null) return "longo";
    this.mudar(conversaId, { ...edicao, fase: "gravando" });
    try {
      const conversa = await api<ConversaResumo>(`/v1/conversas/${encodeURIComponent(conversaId)}`, {
        method: "PATCH",
        corpo: { titulo },
        signal: AbortSignal.timeout(PRAZO_MS),
      });
      // Nesta ordem: a lista se redesenha quando a edição acaba, e já com o nome novo.
      aplicarEdicao(this.queryClient, conversa);
      this.aoConfirmar(conversa);
      this.mudar(conversaId, null);
      return "confirmada";
    } catch (erro) {
      if (sessaoExpirou(erro)) {
        irParaLogin();
        return "nada";
      }
      // A conversa que não existe mais sai da lista com a releitura, e não há onde pôr o nome.
      const naoExiste = erro instanceof ErroApi && erro.status === 404;
      this.mudar(conversaId, naoExiste ? null : { ...edicao, anterior: null, fase: "falhou" });
      reler(this.queryClient, conversaId);
      return "falhou";
    }
  }

  private mudar(conversaId: string, edicao: Edicao | null): void {
    if (edicao) this.porConversa.set(conversaId, edicao);
    else this.porConversa.delete(conversaId);
    if (this.ids.length !== this.porConversa.size) this.ids = [...this.porConversa.keys()];
    for (const avisar of [...this.ouvintes]) avisar();
  }
}
