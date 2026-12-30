/**
 * O que um turno muda no cache do TanStack Query, sem esperar a API.
 *
 * As leituras continuam sendo a verdade: quando o turno termina, a lista e a conversa são
 * invalidadas e relidas. O que está aqui só evita que a tela fique parada até lá.
 *
 * A resposta que saiu antes de uma mudança confirmada nunca a desfaz. A leitura que estava no ar quando a
 * API confirmou saiu antes: o que ela traz daquilo é descartado (`noFimDaLeitura`), e ela é refeita. O que a
 * página de uma conversa já dizia, também (`conversaNaTela`).
 */
import {
  replaceEqualDeep,
  type InfiniteData,
  type Query,
  type QueryClient,
  type QueryKey,
} from "@tanstack/react-query";
import { chaves } from "@/lib/api/conversas";
import type { Conversa, ConversaResumo, PaginaConversas, TituloOrigem } from "@/lib/api/tipos";
import { emAndamento, mensagensVisiveis, type Turno } from "./turno";

/** Uma página da lista, como fica no cache. */
interface Pagina extends PaginaConversas {
  /**
   * A última conversa que a API mandou nela, guardada na primeira mudança feita aqui. A página foi carregada até
   * ali, mesmo que essa conversa já tenha saído.
   */
  ultima?: Pick<ConversaResumo, "id" | "atualizada_em">;
}

type Listas = InfiniteData<Pagina, string | null>;

/** Todas as listas de conversas: ativas e arquivadas. */
const LISTAS = { queryKey: ["conversas"] } as const;

/** O título da conversa que acabou de nascer, até o primeiro título da API chegar. */
export const TITULO_DA_CONVERSA_NOVA = "Nova conversa";

/** O que `subirNaLista` fez em uma lista: como ela era e como ficou. */
interface Subida {
  chave: QueryKey;
  antes: Listas;
  depois: Listas;
}

/** Uma entrada para cada lista que `subirNaLista` mudou. */
export type FotoDasListas = Subida[];

const ultimaDa = ({ ultima, itens }: Pagina) => ultima ?? itens.at(-1);

function comItens(
  lista: Listas,
  trocar: (itens: ConversaResumo[], pagina: number) => ConversaResumo[],
): Listas {
  const pages = lista.pages.map((pagina, n) => {
    const ultima = ultimaDa(pagina);
    return {
      ...pagina,
      ultima: ultima && { id: ultima.id, atualizada_em: ultima.atualizada_em },
      itens: trocar(pagina.itens, n),
    };
  });
  return { ...lista, pages };
}

/**
 * Turno novo em uma conversa que já existe: ela sobe ao topo da lista em que está, com a data
 * nova (é o que a API faz ao abrir o turno). Devolve a foto das listas, para `restaurarListas`
 * desfazer se a API recusar o pedido.
 *
 * `vida`, aqui e nas outras funções que esperam alguma coisa: o sinal de quem pediu. Se ele for
 * abortado durante a espera (a aba saiu da sessão), nada mais é gravado nem relido.
 */
export async function subirNaLista(
  queryClient: QueryClient,
  conversaId: string,
  agora: string,
  vida?: AbortSignal,
): Promise<FotoDasListas> {
  // Uma leitura em curso traria a ordem antiga e sobrescreveria a mudança. A lista que ainda está
  // na primeira carga segue: cancelada, ficaria sem dados até o fim do turno.
  await queryClient.cancelQueries({ ...LISTAS, predicate: (query) => query.state.data !== undefined });
  const foto: FotoDasListas = [];
  if (vida?.aborted) return foto;
  for (const [chave, antes] of queryClient.getQueriesData<Listas>(LISTAS)) {
    const conversa = antes?.pages.flatMap((pagina) => pagina.itens).find((c) => c.id === conversaId);
    if (!antes || !conversa) continue;
    const noTopo = { ...conversa, atualizada_em: agora };
    queryClient.setQueryData<Listas>(
      chave,
      comItens(antes, (itens, pagina) => {
        const resto = itens.filter((c) => c.id !== conversaId);
        return pagina === 0 ? [noTopo, ...resto] : resto;
      }),
    );
    // O que ficou no cache, e não o que foi pedido: é com ele que `restaurarListas` compara.
    const depois = queryClient.getQueryData<Listas>(chave);
    if (depois) foto.push({ chave, antes, depois });
  }
  return foto;
}

const iguais = (a: unknown, b: unknown) => replaceEqualDeep(a, b) === a;

/**
 * Tira a subida de uma lista, se ela ainda começa pelas páginas que a subida deixou: as de antes
 * voltam ao lugar, e as páginas que chegaram depois ficam. Devolve false quando a lista mudou de
 * outro jeito (foi relida, recebeu outra conversa): pôr as páginas de antes apagaria o que chegou.
 */
function tirarASubida(queryClient: QueryClient, { chave, antes, depois }: Subida): boolean {
  const atual = queryClient.getQueryData<Listas>(chave);
  const subidas = depois.pages.length;
  if (!atual || atual.pages.length < subidas) return false;
  if (!depois.pages.every((pagina, n) => iguais(atual.pages[n], pagina))) return false;
  queryClient.setQueryData<Listas>(chave, {
    pages: [...antes.pages, ...atual.pages.slice(subidas)],
    pageParams: [...antes.pageParams, ...atual.pageParams.slice(subidas)],
  });
  return true;
}

/** O nome confirmado de cada conversa, pelo id dela. */
type Nomes = Map<string, Pick<ConversaResumo, "titulo" | "titulo_origem">>;

/** O que fazer quando a leitura em curso de uma consulta terminar, nesta ordem. */
interface FimDaLeitura {
  /** As subidas a tirar: a leitura pode gravá-las de novo. */
  subidas: { subida: Subida; vida?: AbortSignal }[];
  /** As conversas que mudaram de lista, com o último lugar de cada uma: a leitura pode ter sido feita antes. */
  lugares: Map<string, ConversaResumo>;
  /** Os nomes confirmados desde que ela começou, o último de cada conversa: ela pode trazer um anterior. */
  nomes: Nomes;
  /** Quem pediu para reler depois dela. A releitura é uma só. */
  releituras: { vida?: AbortSignal }[];
}

const finsDeLeitura = new WeakMap<Query, FimDaLeitura>();

/** A consulta é a página de uma conversa, e não uma lista. */
const ehPagina = ({ queryKey }: Query) => queryKey[0] === "conversa";

const relerConsulta = (queryClient: QueryClient, { queryKey }: Query) =>
  void queryClient.invalidateQueries({ queryKey, exact: true });

/**
 * O que está marcado para o fim da leitura em curso desta consulta: bem, com erro ou cancelada. É uma
 * espera só por leitura, e não uma por pedido: gravar no cache avisa quem espera na hora, no meio da
 * própria gravação, e um pedido velho terminaria depois do novo.
 *
 * O pedido cuja `vida` foi abortada até lá não é feito.
 */
function noFimDaLeitura(queryClient: QueryClient, consulta: Query): FimDaLeitura {
  const marcado = finsDeLeitura.get(consulta);
  if (marcado !== undefined) return marcado;
  const fim: FimDaLeitura = { subidas: [], lugares: new Map(), nomes: new Map(), releituras: [] };
  finsDeLeitura.set(consulta, fim);
  const parar = queryClient.getQueryCache().subscribe((evento) => {
    if (evento.query !== consulta) return;
    if (evento.type !== "removed" && consulta.state.fetchStatus !== "idle") return;
    parar();
    finsDeLeitura.delete(consulta);
    if (evento.type === "removed") return;
    // A página que não chegou não tem o que acertar, e a leitura seguinte dela sai depois de tudo isto.
    if (ehPagina(consulta) && consulta.state.data === undefined) return;
    const emVida = ({ vida }: { vida?: AbortSignal }) => !vida?.aborted;
    for (const { subida } of fim.subidas.filter(emVida)) tirarASubida(queryClient, subida);
    for (const conversa of fim.lugares.values()) porNoLugar(queryClient, consulta, conversa);
    if (fim.nomes.size > 0) porNomes(queryClient, consulta, fim.nomes);
    if (fim.releituras.some(emVida)) relerConsulta(queryClient, consulta);
  });
  return fim;
}

/**
 * Desfaz `subirNaLista`: a API recusou o pedido, e a conversa não subiu de verdade.
 *
 * - A lista que ainda começa pelas páginas que a subida deixou volta à ordem de antes na hora. As
 *   páginas que ela carregou depois da subida ficam.
 * - A lista que mudou de outro jeito fica como está e é relida.
 * - Se a lista está no meio de uma leitura, o acerto se repete quando a leitura termina. A leitura
 *   da página seguinte começou com a ordem que a subida deixou e, ao terminar, grava essa ordem de
 *   novo, com a página nova no fim. Reler antes disso cancelaria a leitura, e a página se perderia.
 */
export function restaurarListas(queryClient: QueryClient, foto: FotoDasListas, vida?: AbortSignal): void {
  if (vida?.aborted) return;
  for (const subida of foto) {
    const consulta = queryClient.getQueryCache().find({ queryKey: subida.chave, exact: true });
    if (!consulta) continue;
    const desfeita = tirarASubida(queryClient, subida);
    if (consulta.state.fetchStatus === "idle") {
      if (!desfeita) relerConsulta(queryClient, consulta);
      continue;
    }
    const fim = noFimDaLeitura(queryClient, consulta);
    fim.subidas.push({ subida, vida });
    if (!desfeita) fim.releituras.push({ vida });
  }
}

/** A conversa como cada lista carregada a tem. */
function nasListas(queryClient: QueryClient, conversaId: string): ConversaResumo[] {
  return queryClient
    .getQueriesData<Listas>(LISTAS)
    .flatMap(([, lista]) => lista?.pages.flatMap((pagina) => pagina.itens) ?? [])
    .filter((c) => c.id === conversaId);
}

/** Conversa que acabou de nascer: entra no topo das ativas, se a lista já estiver carregada. */
export function inserirNaLista(queryClient: QueryClient, conversa: ConversaResumo): void {
  queryClient.setQueryData<Listas>(chaves.lista(false), (lista) => {
    if (!lista || lista.pages.some((pagina) => pagina.itens.some((c) => c.id === conversa.id))) return lista;
    return comItens(lista, (itens, pagina) => (pagina === 0 ? [conversa, ...itens] : itens));
  });
}

/**
 * O título que chegou pelo evento `title`: vale na lista e na conversa aberta. O título que a
 * pessoa deu (`manual`) nunca é trocado, e o definitivo só dá lugar a outro definitivo: um evento
 * atrasado não rebaixa o que já estava lá.
 */
export function aplicarTitulo(
  queryClient: QueryClient,
  conversaId: string,
  titulo: string,
  provisorio: boolean,
): void {
  const mudanca = { titulo, titulo_origem: provisorio ? ("provisorio" as const) : ("automatico" as const) };
  const cede = (origem: TituloOrigem) => origem === "provisorio" || (origem === "automatico" && !provisorio);
  queryClient.setQueriesData<Listas>(LISTAS, (lista) => {
    const troca = (c: ConversaResumo) => c.id === conversaId && cede(c.titulo_origem);
    if (!lista?.pages.some((pagina) => pagina.itens.some(troca))) return lista;
    return comItens(lista, (itens) => itens.map((c) => (troca(c) ? { ...c, ...mudanca } : c)));
  });
  queryClient.setQueryData<Conversa>(chaves.conversa(conversaId), (conversa) =>
    conversa && cede(conversa.titulo_origem) ? { ...conversa, ...mudanca } : conversa,
  );
}

/**
 * Põe o turno encerrado na conversa do cache, no lugar do que ela já tinha do mesmo `turno_id`:
 * a pergunta e a resposta do turno respondido, ou só a pergunta, com o estado dela, do turno que
 * parou em erro ou interrupção. O turno parado nunca apaga a resposta que a conversa já tem dele
 * (a API o terminou sem esta aba ver). Para uma conversa nova, cria a entrada. Devolve false quando
 * não havia onde gravar (conversa antiga que não está no cache): aí só a releitura mostra o turno.
 *
 * A pergunta que entra é a que a API guardou, se a conversa já a tinha. Senão, é a do turno, com
 * cada CPF oculto. A pergunta como foi escrita nunca chega ao cache.
 */
export function gravarTurno(queryClient: QueryClient, turno: Turno, { nova = false } = {}): boolean {
  const { conversaId } = turno;
  if (conversaId === null || emAndamento(turno)) return false;
  const atual = queryClient.getQueryData<Conversa>(chaves.conversa(conversaId));
  if (!atual && !nova) return false;
  const base: Conversa = atual ?? {
    id: conversaId,
    titulo: turno.titulo?.texto ?? TITULO_DA_CONVERSA_NOVA,
    titulo_origem: turno.titulo && !turno.titulo.provisorio ? "automatico" : "provisorio",
    arquivada: false,
    compartilhada: false,
    criada_em: turno.inicio,
    atualizada_em: turno.inicio,
    // A lista já tem a conversa nova, e o nome dela pode ser o que a pessoa deu durante a resposta.
    ...nasListas(queryClient, conversaId)[0],
    mensagens: [],
    compartilhamento: null,
  };
  queryClient.setQueryData<Conversa>(chaves.conversa(conversaId), {
    ...base,
    atualizada_em: turno.inicio,
    mensagens: mensagensVisiveis(base.mensagens, turno),
  });
  return true;
}

/**
 * Marca as listas e a conversa para releitura: a API é a verdade sobre o que o turno deixou.
 * `conversaJa: false` só marca a conversa, sem reler agora. Logo depois de uma interrupção a API
 * ainda pode mostrar o turno como pendente, e a leitura imediata traria esse estado de passagem.
 *
 * A leitura que está no ar saiu antes deste pedido: a da lista e a primeira da página terminam, e só
 * então sai a outra. A releitura da página é cancelada e pedida de novo.
 */
export function reler(
  queryClient: QueryClient,
  conversaId: string | null,
  { conversaJa = true, vida }: { conversaJa?: boolean; vida?: AbortSignal } = {},
): void {
  if (vida?.aborted) return;
  const cache = queryClient.getQueryCache();
  for (const lista of cache.findAll(LISTAS)) {
    // Reler no meio de uma leitura a cancelaria, e a página que ela traz se perderia.
    if (lista.state.fetchStatus === "idle") relerConsulta(queryClient, lista);
    else noFimDaLeitura(queryClient, lista).releituras.push({ vida });
  }
  if (conversaId === null) return;
  const queryKey = chaves.conversa(conversaId);
  const pagina = cache.find({ queryKey });
  // A primeira leitura da página o TanStack não refaz a pedido, e ela saiu antes disto: quando chegar, sai outra.
  if (conversaJa && pagina && pagina.state.fetchStatus !== "idle" && pagina.state.data === undefined)
    noFimDaLeitura(queryClient, pagina).releituras.push({ vida });
  void queryClient.invalidateQueries({ queryKey, refetchType: conversaJa ? "active" : "none" });
}

/** Põe os nomes no que uma consulta guarda: uma lista ou a conversa aberta. */
function porNomes(queryClient: QueryClient, consulta: Query, nomes: Nomes): void {
  const { queryKey } = consulta;
  if (ehPagina(consulta)) {
    queryClient.setQueryData<Conversa>(queryKey, (c) => c && { ...c, ...nomes.get(c.id) });
  } else {
    queryClient.setQueryData<Listas>(
      queryKey,
      (lista) => lista && comItens(lista, (itens) => itens.map((c) => ({ ...c, ...nomes.get(c.id) }))),
    );
  }
}

/**
 * O nome que a API confirmou vale já nas listas e na conversa aberta. Uma leitura que começou antes
 * ainda pode trazer um anterior: quando ela termina, o último confirmado volta ao lugar, sem o outro
 * passar pela tela. Só no que ela leu: o resto pode já ter um nome mais novo.
 */
export function aplicarEdicao(queryClient: QueryClient, { id, titulo, titulo_origem }: ConversaResumo): void {
  const nome = { titulo, titulo_origem };
  const cache = queryClient.getQueryCache();
  const conversa = cache.find({ queryKey: chaves.conversa(id) });
  for (const consulta of conversa ? [...cache.findAll(LISTAS), conversa] : cache.findAll(LISTAS)) {
    porNomes(queryClient, consulta, new Map([[id, nome]]));
    if (consulta.state.fetchStatus === "idle") continue;
    // Da conversa, só a primeira leitura espera. As outras, `reler` cancela e pede de novo.
    if (consulta === conversa && conversa.state.data !== undefined) continue;
    noFimDaLeitura(queryClient, consulta).nomes.set(id, nome);
  }
  reler(queryClient, id);
}

/**
 * O nome que a página de cada conversa tinha quando ela mudou de lista pela última vez, ou o que trouxe a
 * leitura que saiu antes disso, ou o que ela já tinha quando saiu o pedido de mudá-la e ainda repetia na
 * resposta. Ele não diz nada de novo: da página, só vale o nome que chegar depois.
 */
const nomesDeAntes = new WeakMap<Query, string | undefined>();
const nomeDa = (pagina: Query) => (pagina.state.data as Conversa | undefined)?.titulo;

/**
 * Sai agora um pedido de mudar a conversa de lista. A função devolvida é para a hora da resposta, antes de
 * escolher o nome dela: se a página ainda repete o que tinha na saída, esse nome é de antes do pedido. A
 * linha pode já ter deixado a lista, com a releitura que outro pedido provocou, e ele não vale por ela.
 */
export function nomeDeAntesDoPedido(queryClient: QueryClient, conversaId: string): () => void {
  const pagina = queryClient.getQueryCache().find({ queryKey: chaves.conversa(conversaId) });
  const titulo = pagina && nomeDa(pagina);
  return () => {
    if (pagina && nomeDa(pagina) === titulo) nomesDeAntes.set(pagina, titulo);
  };
}

/** A página passa a dizer em que lista a conversa está. O resto é o que a página já tinha. */
function marcarNaPagina(queryClient: QueryClient, pagina: Query, arquivada: boolean): void {
  queryClient.setQueryData<Conversa>(pagina.queryKey, (aberta) => aberta && { ...aberta, arquivada });
  nomesDeAntes.set(pagina, nomeDa(pagina));
}

type NaOrdem = Pick<ConversaResumo, "id" | "atualizada_em">;

/** A ordem da API: da mais recente para a mais antiga e, na mesma data, pelo id. */
const vemDepoisDe = (conversa: NaOrdem) => (c: NaOrdem) => {
  const diferenca = Date.parse(c.atualizada_em) - Date.parse(conversa.atualizada_em);
  return diferenca < 0 || (diferenca === 0 && c.id < conversa.id);
};

/** A página da lista que tem o lugar da conversa, ou -1, se ela ainda não foi carregada. */
function paginaDoLugar({ pages }: Listas, conversa: NaOrdem): number {
  const comMaisAntigas = pages.findIndex(({ itens }) => itens.some(vemDepoisDe(conversa)));
  const fim = pages.at(-1);
  if (comMaisAntigas !== -1 || fim === undefined) return comMaisAntigas;
  const ultima = ultimaDa(fim);
  const carregado = fim.proximo_cursor === null || (ultima && !vemDepoisDe(ultima)(conversa));
  return carregado ? pages.length - 1 : -1;
}

/**
 * Põe a conversa na lista, no lugar que a data dela pede, ou a tira, se ela é da outra lista. Se o lugar
 * dela ainda não foi carregado, não põe. Na página dela, só muda a marca.
 */
function porNoLugar(queryClient: QueryClient, consulta: Query, conversa: ConversaResumo): void {
  if (ehPagina(consulta)) return marcarNaPagina(queryClient, consulta, conversa.arquivada);
  const { queryKey } = consulta;
  const [, { arquivadas }] = queryKey as ReturnType<typeof chaves.lista>;
  queryClient.setQueryData<Listas>(queryKey, (lista) => {
    const nela = lista?.pages.some(({ itens }) => itens.some((c) => c.id === conversa.id));
    if (!lista || nela === (arquivadas === conversa.arquivada)) return lista;
    if (nela) return comItens(lista, (itens) => itens.filter((c) => c.id !== conversa.id));
    const aDela = paginaDoLugar(lista, conversa);
    if (aDela === -1) return lista;
    return comItens(lista, (itens, pagina) => {
      if (pagina !== aDela) return itens;
      const lugar = itens.findIndex(vemDepoisDe(conversa));
      return lugar === -1
        ? [...itens, conversa]
        : [...itens.slice(0, lugar), conversa, ...itens.slice(lugar)];
    });
  });
}

/**
 * A conversa como a tela a tem: em uma das listas, ou na página dela, se a página está aberta e diz um nome
 * que chegou depois de a conversa mudar de lista.
 *
 * A página que a pessoa deixou continua no cache, com o nome de quando foi lida, e ninguém a vê. E o que a
 * página aberta já dizia saiu antes da mudança. Nenhum dos dois vale sobre o que a lista dizia, nem sobre o
 * que a API confirma.
 */
export function conversaNaTela(queryClient: QueryClient, conversaId: string): ConversaResumo | undefined {
  const [naLista] = nasListas(queryClient, conversaId);
  if (naLista) return naLista;
  const pagina = queryClient.getQueryCache().find({ queryKey: chaves.conversa(conversaId) });
  if (!pagina?.isActive()) return undefined;
  const aberta = pagina.state.data as Conversa | undefined;
  return aberta?.titulo === nomesDeAntes.get(pagina) ? undefined : aberta;
}

/**
 * A API acabou de dizer em que lista a conversa está, ao arquivar, desarquivar ou desfazer: ela aparece
 * nessa lista na hora e some da outra, mesmo que as listas tenham sido lidas antes disso, ou estejam
 * sendo agora. Quem chama pede a releitura.
 *
 * Da resposta, só isso vale sobre o que a tela tem. Ela pode ter demorado, e o nome, o link ou a data podem
 * ter mudado nesse meio tempo.
 */
export function aplicarLugar(queryClient: QueryClient, conversa: ConversaResumo): void {
  const { arquivada } = conversa;
  const { id, titulo, titulo_origem, compartilhada, criada_em, atualizada_em } =
    conversaNaTela(queryClient, conversa.id) ?? conversa;
  const resumo = { id, titulo, titulo_origem, arquivada, compartilhada, criada_em, atualizada_em };
  const cache = queryClient.getQueryCache();
  // A página dela, aberta ou não. Uma leitura pode ter respondido, nesse meio tempo, que ela não existe.
  const pagina = cache.find({ queryKey: chaves.conversa(id) });
  for (const consulta of pagina ? [...cache.findAll(LISTAS), pagina] : cache.findAll(LISTAS)) {
    porNoLugar(queryClient, consulta, resumo);
    if (consulta.state.fetchStatus === "idle") continue;
    // Da página, só a primeira leitura espera. As outras, `reler` cancela e pede de novo.
    if (consulta === pagina && pagina.state.data !== undefined) continue;
    noFimDaLeitura(queryClient, consulta).lugares.set(id, resumo);
  }
}

/** Qual título prevalece quando há dois: o da pessoa, depois o definitivo, depois o provisório. */
const PESO: Record<TituloOrigem, number> = { provisorio: 0, automatico: 1, manual: 2 };

/** Se a lista está por reler, ou no meio de uma leitura. */
function porReler(queryClient: QueryClient, arquivadas: boolean): boolean {
  const lista = queryClient.getQueryState(chaves.lista(arquivadas));
  return lista !== undefined && (lista.isInvalidated || lista.fetchStatus !== "idle");
}

/**
 * A página da conversa pode ter sido lida antes de o título mudar, ou de ela ser arquivada, e só chegar
 * depois. Se ela e a lista discordam, as mensagens são as da página, e o título é o que prevalece: na
 * dúvida, o da lista, onde está o que a API confirmou. É também a lista que diz se ela está arquivada.
 *
 * `emDuvida`: quem chama relê ambas. Elas discordam, e daqui não se sabe qual é a mais velha; ou a página
 * diz que a conversa é de uma lista em que ela não está; ou as duas dizem o mesmo, mas a lista ainda vai
 * ser relida, e pode ser o de antes.
 */
export function conferirComALista(
  queryClient: QueryClient,
  lida: Conversa,
): { conversa: Conversa; emDuvida: boolean } {
  const [daLista] = nasListas(queryClient, lida.id);
  if (daLista === undefined) {
    const lista = queryClient.getQueryData<Listas>(chaves.lista(lida.arquivada));
    return { conversa: lida, emDuvida: lista !== undefined && paginaDoLugar(lista, lida) !== -1 };
  }
  const { titulo, titulo_origem, arquivada } = daLista;
  if (titulo === lida.titulo && arquivada === lida.arquivada)
    return { conversa: lida, emDuvida: porReler(queryClient, arquivada) };
  const daPagina = PESO[titulo_origem] < PESO[lida.titulo_origem];
  return { conversa: { ...lida, ...(daPagina ? {} : { titulo, titulo_origem }), arquivada }, emDuvida: true };
}

/**
 * Turnos em que a API gera o título de novo mesmo com um automático no lugar (o assunto pode ter
 * mudado). Espelha `TURNOS_DE_TITULO` do `chat_service.py`: se mudar lá, muda aqui.
 */
const TURNOS_DE_TITULO: ReadonlySet<number> = new Set([1, 3]);

/**
 * O título da conversa ainda pode mudar por causa deste turno, sem evento: quando o definitivo
 * não fica pronto até o final, a API o grava depois. Vale para o título provisório, em qualquer
 * turno, e para o automático nos turnos em que a API o reavalia. O título que a pessoa escreveu
 * não muda, e o definitivo que chegou neste turno é o que vale.
 */
export function tituloPodeChegarDepois(queryClient: QueryClient, turno: Turno): boolean {
  const { conversaId, turnoId } = turno;
  if (conversaId === null) return false;
  if (turno.titulo !== null && !turno.titulo.provisorio) return false;
  const conversa = queryClient.getQueryData<Conversa>(chaves.conversa(conversaId));
  const origens = new Set<TituloOrigem>(nasListas(queryClient, conversaId).map((c) => c.titulo_origem));
  if (conversa) origens.add(conversa.titulo_origem);
  if (origens.has("manual")) return false;
  if (origens.has("provisorio")) return true;
  // O número do turno só é conhecido com a conversa no cache.
  if (!conversa || !origens.has("automatico")) return false;
  const turnos = [...new Set(conversa.mensagens.filter((m) => m.papel === "user").map((m) => m.turno_id))];
  const posicao = turnos.indexOf(turnoId);
  return TURNOS_DE_TITULO.has(posicao === -1 ? turnos.length + 1 : posicao + 1);
}
