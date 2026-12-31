/**
 * As linhas das conversas na página. A mesma conversa pode ter mais de uma: a que está saindo de um grupo
 * de data e a que entrou em outro, a da barra e a da gaveta. A pessoa alcança no máximo uma.
 */
import { focar } from "@/lib/foco";

/** O primeiro destes que a pessoa alcança. O que está saindo da tela e a barra que não aparece ficam inertes. */
export function alcancavel(seletor: string, em: ParentNode = document): HTMLElement | undefined {
  return [...em.querySelectorAll<HTMLElement>(seletor)].find((no) => no.closest("[inert]") === null);
}

/** A linha da conversa nesta lista, sem contar a que está saindo dela. */
export const linhaDa = (conversaId: string, lista: HTMLElement) =>
  alcancavel(`[data-conversa="${conversaId}"]`, lista);

/**
 * Leva o foco à linha da conversa, na lista que a pessoa vê: a da barra ou a da gaveta. Sem a linha à
 * vista, à própria lista. Sem lista à vista, ao botão que a abre. `anel`: como em `focar`.
 */
export function focarNaLista(
  conversaId: string | null,
  { controle = "a", anel }: { controle?: "a" | "button"; anel?: boolean } = {},
): void {
  const lista = alcancavel("[data-lista]");
  if (lista === undefined) return focarEmQuemAbreALista(anel);
  const linha = conversaId ? linhaDa(conversaId, lista) : undefined;
  focar(linha?.querySelector<HTMLElement>(controle) ?? lista, anel);
}

/**
 * O que entra na lista cresce do zero, e o navegador só rolou até onde estava quem recebeu o foco ali. A lista
 * rola o mínimo para ele aparecer inteiro onde vai ficar, e não onde está agora: o grupo dele pode ainda estar
 * deslizando, e o deslize não muda o `offsetTop`.
 */
export function mostrarOFoco(quemCresceu: HTMLElement | null): void {
  const ativo = document.activeElement;
  if (!(ativo instanceof HTMLElement) || !quemCresceu?.contains(ativo)) return;
  const rola = ativo.closest<HTMLElement>("[data-rola]")!;
  let acima = -rola.scrollTop;
  for (let no: Element | null = ativo; no instanceof HTMLElement && no !== rola; no = no.offsetParent)
    acima += no.offsetTop;
  const abaixo = acima + ativo.offsetHeight - rola.clientHeight;
  rola.scrollTop += Math.min(acima, Math.max(abaixo, 0));
}

/** Cada largura tem o seu botão, e o da outra não recebe o foco. */
function focarEmQuemAbreALista(anel?: boolean): void {
  for (const botao of document.querySelectorAll<HTMLElement>("[data-abre-a-lista]")) {
    focar(botao, anel);
    if (document.activeElement === botao) return;
  }
}

/** Onde a pessoa está. Com o menu de opções aberto, é o botão dele: o menu fecha ao perder o foco. */
export function lugarDaPessoa(): Element | null {
  const ativo = document.activeElement;
  const botaoDoMenu = ativo?.closest('[role="menu"]')?.getAttribute("aria-labelledby");
  return botaoDoMenu ? document.getElementById(botaoDoMenu) : ativo;
}

const controlesDe = (linha: HTMLElement) => [
  ...linha.querySelectorAll<HTMLElement>("a, button, input, form"),
];

/**
 * A conversa mudou de grupo, e a linha de antes está saindo: quem estava nela continua na nova, no mesmo
 * controle e com a mesma seleção no nome que escrevia.
 */
export function acompanharOFoco(lista: HTMLElement): void {
  const deAntes = lugarDaPessoa();
  const saindo = deAntes?.closest<HTMLElement>("[data-conversa]");
  if (!(deAntes instanceof HTMLElement) || !saindo?.closest("[inert]") || !lista.contains(saindo)) return;
  const nova = linhaDa(saindo.dataset.conversa!, lista);
  const destino = nova && controlesDe(nova)[controlesDe(saindo).indexOf(deAntes)];
  destino?.focus();
  if (deAntes instanceof HTMLInputElement && destino instanceof HTMLInputElement) {
    const { selectionStart, selectionEnd, selectionDirection } = deAntes;
    destino.setSelectionRange(selectionStart, selectionEnd, selectionDirection ?? undefined);
  }
}
