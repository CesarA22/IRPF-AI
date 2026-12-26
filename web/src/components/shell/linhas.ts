/**
 * As linhas das conversas na página. A mesma conversa pode ter mais de uma: a que está saindo de um grupo
 * de data e a que entrou em outro, a da barra e a da gaveta. A pessoa alcança no máximo uma.
 */

/** A linha da conversa nesta lista, sem contar a que está saindo dela. */
export function linhaDa(conversaId: string, lista: HTMLElement): HTMLElement | undefined {
  const linhas = lista.querySelectorAll<HTMLElement>(`[data-conversa="${conversaId}"]`);
  return [...linhas].find((linha) => linha.closest("[inert]") === null);
}

/**
 * Leva o foco à linha da conversa, na lista que a pessoa vê: a da barra ou a da gaveta. Sem a linha à
 * vista, à própria lista. Sem lista à vista, ao botão que a abre.
 */
export function focarNaLista(conversaId: string | null, controle: "a" | "button" = "a"): void {
  const listas = document.querySelectorAll<HTMLElement>("[data-lista]");
  const lista = [...listas].find((lista) => lista.closest("[inert]") === null);
  if (lista === undefined) return focarEmQuemAbreALista();
  const linha = conversaId ? linhaDa(conversaId, lista) : undefined;
  (linha?.querySelector<HTMLElement>(controle) ?? lista).focus();
}

/**
 * O que entra na lista cresce do zero, e o navegador só rolou até onde estava quem recebeu o foco ali. A lista
 * rola o mínimo para ele aparecer inteiro onde vai ficar, e não onde está agora: o grupo dele pode ainda estar
 * deslizando, e o deslize não muda o `offsetTop`.
 */
export function mostrarOFoco(quemCresceu: HTMLElement | null): void {
  const ativo = document.activeElement;
  if (!(ativo instanceof HTMLElement) || !quemCresceu?.contains(ativo)) return;
  const lista = ativo.closest<HTMLElement>("[data-lista]")!;
  let acima = -lista.scrollTop;
  for (let no: Element | null = ativo; no instanceof HTMLElement && no !== lista; no = no.offsetParent)
    acima += no.offsetTop;
  const abaixo = acima + ativo.offsetHeight - lista.clientHeight;
  lista.scrollTop += Math.min(acima, Math.max(abaixo, 0));
}

/** Cada largura tem o seu botão, e o da outra não recebe o foco. */
function focarEmQuemAbreALista(): void {
  for (const botao of document.querySelectorAll<HTMLElement>("[data-abre-a-lista]")) {
    botao.focus();
    if (document.activeElement === botao) return;
  }
}

const controlesDe = (linha: HTMLElement) => [
  ...linha.querySelectorAll<HTMLElement>("a, button, input, form"),
];

/**
 * A conversa mudou de grupo, e a linha de antes está saindo: quem estava nela continua na nova, no mesmo
 * controle e com a mesma seleção no nome que escrevia.
 */
export function acompanharOFoco(lista: HTMLElement): void {
  const ativo = document.activeElement;
  // Com o menu de opções aberto, o lugar da pessoa é o botão dele. O menu fecha ao perder o foco.
  const botaoDoMenu = ativo?.closest('[role="menu"]')?.getAttribute("aria-labelledby");
  const deAntes = botaoDoMenu ? document.getElementById(botaoDoMenu) : ativo;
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
