/**
 * Conjunto fechado de ícones (web/DESIGN.md, seção 7). Um só traço e uma só grade para o app
 * inteiro; ícone novo entra aqui, com nome pelo uso, e nunca é importado direto nas telas.
 */
import {
  Archive,
  ArchiveRestore,
  ArrowLeft,
  ArrowUp,
  ArrowUpRight,
  BookOpenText,
  Check,
  ChevronRight,
  CircleCheck,
  CircleHelp,
  Copy,
  Ellipsis,
  KeyRound,
  LogOut,
  Menu,
  PanelLeft,
  Pencil,
  Search,
  Share,
  Square,
  SquarePen,
  Trash2,
  TriangleAlert,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";

interface PropsDoIcone {
  className?: string;
  tamanho?: 14 | 16 | 20;
}

function icone(Desenho: LucideIcon) {
  function Icone({ className, tamanho = 16 }: PropsDoIcone) {
    return <Desenho aria-hidden focusable={false} size={tamanho} strokeWidth={1.75} className={className} />;
  }
  return Icone;
}

export const IconeAjuda = icone(CircleHelp);
export const IconeAlerta = icone(TriangleAlert);
export const IconeArquivar = icone(Archive);
export const IconeBarraLateral = icone(PanelLeft);
export const IconeBusca = icone(Search);
export const IconeCompartilhar = icone(Share);
export const IconeCopiar = icone(Copy);
export const IconeDesarquivar = icone(ArchiveRestore);
export const IconeEnviar = icone(ArrowUp);
export const IconeExcluir = icone(Trash2);
export const IconeFechar = icone(X);
/** A ação acabou de dar certo (o link foi copiado). */
export const IconeFeito = icone(Check);
/** Abre e fecha um bloco recolhido: aponta para a direita e gira ao abrir. */
export const IconeExpandir = icone(ChevronRight);
export const IconeFontes = icone(BookOpenText);
export const IconeMenu = icone(Menu);
export const IconeNovaConversa = icone(SquarePen);
/** O menu de ações de um item da lista. */
export const IconeOpcoes = icone(Ellipsis);
/** Interromper a resposta em andamento. */
export const IconeParar = icone(Square);
export const IconeRenomear = icone(Pencil);
export const IconeSair = icone(LogOut);
/** A senha de uma conta. */
export const IconeSenha = icone(KeyRound);
export const IconeUsar = icone(ArrowUpRight);
export const IconeUsuarios = icone(Users);
export const IconeVerificada = icone(CircleCheck);
export const IconeVoltar = icone(ArrowLeft);
