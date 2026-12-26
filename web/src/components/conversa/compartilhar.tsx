"use client";

import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { Botao } from "@/components/ui/botao";
import { Campo } from "@/components/ui/campo";
import { Dialogo } from "@/components/ui/dialogo";
import { IconeCompartilhar, IconeCopiar, IconeFeito } from "@/components/ui/icones";
import { sessaoExpirou } from "@/lib/api/cliente";
import { enderecoPublico, useLinkPublico } from "@/lib/api/compartilhamento";
import type { Conversa } from "@/lib/api/tipos";

const DATA = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeStyle: "short" });

/** No toque, os botões do diálogo têm 40 px de altura, como os de ícone. */
const NO_TOQUE = "pointer-coarse:h-10";

/** Por quanto tempo o botão de copiar mostra que copiou. */
const COPIADO_MS = 2000;

/** O que aconteceu com o último endereço que se tentou copiar. */
interface Copia {
  endereco: string;
  /** "recente" também aparece no botão, por um instante. */
  estado: "recente" | "feita" | "negada";
}

interface Desfecho {
  falhou: boolean;
  texto: string;
}

type Operacao = ReturnType<typeof useLinkPublico>;

const deuCerto = (texto: string): Desfecho => ({ falhou: false, texto });
const falha = (texto: string): Desfecho => ({ falhou: true, texto });

/**
 * O que dizer do último pedido, conferido com o link que a API devolveu por último. Se o pedido
 * falhou e a releitura mostra que ele valeu, é isso que se diz. Que não há link só se afirma quando
 * não há dúvida: ela pode ser deste pedido ou de uma criação antes dele.
 */
function desfechoDe({ ultimo, emDuvida }: Operacao, temLink: boolean): Desfecho | null {
  if (ultimo === null || ultimo.estado === "pending" || sessaoExpirou(ultimo.erro)) return null;
  const { acao, desistiu } = ultimo.pedido;
  const comErro = ultimo.estado === "error";

  if (temLink) {
    if (acao === "criar" && !desistiu) return deuCerto("Link criado.");
    if (!comErro) {
      return falha(
        "Há outro link no ar. Ele veio de outra aba ou de uma criação que tinha ficado sem resposta.",
      );
    }
    return falha(
      acao === "revogar"
        ? "Não foi possível revogar. O link pode continuar no ar. Tente de novo."
        : "Não foi possível cancelar a criação. O link pode estar no ar.",
    );
  }

  if (emDuvida) {
    if (acao === "revogar") {
      return falha(
        "Link revogado, mas uma criação anterior ficou sem resposta. Outro link pode estar no ar: se ele aparecer aqui, revogue.",
      );
    }
    return falha(
      desistiu
        ? "Não foi possível confirmar o cancelamento. O link pode estar no ar: se ele aparecer aqui, revogue."
        : "Não foi possível confirmar a criação. O link pode estar no ar: se ele não aparecer aqui, tente de novo.",
    );
  }

  if (acao === "revogar") return deuCerto("Link revogado. Ele não abre mais.");
  if (desistiu) return deuCerto("Criação cancelada. Nenhum link ficou no ar.");
  if (comErro) return falha("Não foi possível criar o link. Tente de novo.");
  return falha("O link criado saiu do ar. Se ainda precisar dele, crie outro.");
}

/**
 * O link público somente leitura da conversa: criar, copiar e revogar. Só quem está na conversa
 * (o dono) vê este botão e o diálogo dele.
 */
export function Compartilhar({ conversa }: { conversa: Conversa }) {
  const [aberto, setAberto] = useState(false);
  const operacao = useLinkPublico(conversa);
  /** O botão que recebe o foco ao abrir: a ação do passo em que o diálogo está. */
  const principal = useRef<HTMLButtonElement>(null);
  const temLink = conversa.compartilhamento !== null;
  const desfecho = desfechoDe(operacao, temLink);
  /** Pode haver um link no ar sem a pessoa saber: ela saiu antes de o diálogo mostrar o que houve. */
  const avisar = desfecho !== null && !operacao.visto && (temLink || operacao.emDuvida);

  function mudar(abrir: boolean) {
    if (abrir) operacao.abrir();
    else operacao.fechar();
    setAberto(abrir);
  }

  function focarAoAbrir(evento: Event) {
    if (!principal.current || principal.current.disabled) return;
    evento.preventDefault();
    principal.current.focus();
  }

  return (
    <>
      {/* Fora do diálogo, basta o aviso: o que houve e o que fazer estão nele. Em tela estreita ele
          fica em duas linhas, para não empurrar os outros botões para fora. */}
      {!aberto && avisar ? (
        <p
          role="alert"
          className="px-1 text-sm text-danger max-sm:w-21 max-sm:leading-4 sm:whitespace-nowrap"
        >
          O link pode estar no ar
        </p>
      ) : null}
      <Dialogo
        aberto={aberto}
        aoMudar={mudar}
        aoAbrir={focarAoAbrir}
        titulo="Compartilhar conversa"
        descricao="Quem tiver o link vê uma cópia somente leitura, sem entrar no sistema. As perguntas aparecem resumidas, e nomes, documentos e números longos são ocultados."
        gatilho={
          <Botao variante="quieto" tamanho="sm" className="max-sm:size-10 max-sm:px-0">
            <IconeCompartilhar />
            <span className="max-sm:sr-only">Compartilhar</span>
          </Botao>
        }
      >
        <Passos conversa={conversa} operacao={operacao} desfecho={desfecho} principal={principal} />
      </Dialogo>
    </>
  );
}

interface PropsDosPassos {
  conversa: Conversa;
  operacao: Operacao;
  desfecho: Desfecho | null;
  principal: RefObject<HTMLButtonElement | null>;
}

/**
 * O conteúdo do diálogo. É um componente à parte porque só existe com o diálogo aberto: o endereço
 * do link depende do navegador, e a conversa também é montada no servidor. Cada abertura começa do
 * começo, sem a confirmação nem os avisos da vez anterior.
 */
function Passos({ conversa, operacao, desfecho, principal }: PropsDosPassos) {
  const { ultimo } = operacao;
  const link = conversa.compartilhamento;
  const emCurso = ultimo?.estado === "pending" ? ultimo.pedido : null;
  /** O pedido que ficou para trás quando a pessoa começou outra ação: não se fala mais dele. */
  const [passado, setPassado] = useState<object | null>(null);
  /** O token que a pessoa pediu para revogar e ainda não confirmou: vale para esse link só. */
  const [aRevogar, setARevogar] = useState<string | null>(null);
  const [copia, setCopia] = useState<Copia | null>(null);
  const idDaPergunta = useId();
  const raiz = useRef<HTMLDivElement>(null);
  const campo = useRef<HTMLInputElement>(null);
  const botaoRevogar = useRef<HTMLButtonElement>(null);

  // Com um pedido em curso, a tela é a dele. Sem nenhum, é a do link que existe (ou não).
  let passo = emCurso?.acao ?? (link === null ? "criar" : "copiar");
  if (passo === "copiar" && aRevogar === link?.token) passo = "revogar";

  const passoAnterior = useRef(passo);
  useEffect(() => {
    const anterior = passoAnterior.current;
    passoAnterior.current = passo;
    if (anterior === passo) return;
    // O controle que tinha o foco saiu da tela com o passo dele. Quem já foi para outro controle
    // do diálogo (o de fechar) fica lá.
    const dialogo = raiz.current?.closest<HTMLElement>('[role="dialog"]') ?? null;
    if (document.activeElement !== document.body && document.activeElement !== dialogo) return;
    // Depois de revogar, o foco vai para o diálogo, e não para "Criar link": um Enter a mais
    // criaria outro link público.
    if (passo === "criar") dialogo?.focus();
    else if (anterior === "revogar") botaoRevogar.current?.focus();
    else principal.current?.focus();
  }, [passo, principal]);

  useEffect(() => {
    if (copia?.estado !== "recente") return;
    // O temporizador é desta cópia: outra cópia, ou outro link, não herda o dela.
    const espera = setTimeout(
      () => setCopia((atual) => (atual === copia ? { ...copia, estado: "feita" } : atual)),
      COPIADO_MS,
    );
    return () => clearTimeout(espera);
  }, [copia]);

  async function copiar(endereco: string) {
    try {
      await navigator.clipboard.writeText(endereco);
      setCopia({ endereco, estado: "recente" });
    } catch {
      // Sem permissão ou fora de contexto seguro: o link fica selecionado, a um atalho de distância.
      campo.current?.focus();
      campo.current?.select();
      setCopia({ endereco, estado: "negada" });
    }
  }

  const resultado = operacao.visto || ultimo?.pedido === passado ? null : desfecho;
  const erro = resultado?.falhou ? (
    <p role="alert" className="text-sm text-danger">
      {resultado.texto}
    </p>
  ) : null;
  let aviso = resultado?.falhou ? null : resultado?.texto;

  let conteudo;
  if (passo === "criar") {
    const temResposta = conversa.mensagens.some((mensagem) => mensagem.papel === "assistant");
    conteudo = (
      <>
        <p className="text-base text-fg">
          O link mostra a conversa como ela está agora. O que for perguntado depois não entra nele.
        </p>
        {temResposta ? null : (
          <p className="text-sm text-fg-muted">Esta conversa ainda não tem resposta para compartilhar.</p>
        )}
        {erro}
        <div className="flex justify-end">
          <Botao
            ref={principal}
            variante="primario"
            className={NO_TOQUE}
            disabled={!temResposta}
            aria-busy={emCurso !== null}
            onClick={(evento) => {
              // O segundo clique de um clique duplo em "Revogar link" cai aqui: não cria outro.
              if (evento.detail > 1 && ultimo?.pedido.acao === "revogar") return;
              operacao.criar();
            }}
          >
            {emCurso === null ? "Criar link" : emCurso.desistiu ? "Cancelando…" : "Criando link…"}
          </Botao>
        </div>
      </>
    );
  } else if (passo === "revogar") {
    aviso = null;
    conteudo = (
      <div role="group" aria-labelledby={idDaPergunta} className="flex animate-fade-in flex-col gap-4">
        <div className="flex flex-col gap-1.5">
          <h3 id={idDaPergunta} className="text-base font-medium text-fg-strong">
            Revogar o link?
          </h3>
          <p className="text-sm text-fg-muted">
            Quem tiver o link deixa de ver a conversa na hora. Não dá para desfazer: um link novo terá outro
            endereço.
          </p>
        </div>
        {erro}
        <div className="flex justify-end gap-2">
          <Botao
            ref={emCurso ? undefined : principal}
            className={NO_TOQUE}
            disabled={emCurso !== null}
            onClick={() => setARevogar(null)}
          >
            Voltar
          </Botao>
          <Botao
            ref={emCurso ? principal : undefined}
            variante="perigo"
            className={NO_TOQUE}
            aria-busy={emCurso !== null}
            onClick={operacao.revogar}
          >
            {emCurso ? "Revogando…" : "Revogar link"}
          </Botao>
        </div>
      </div>
    );
  } else if (link !== null) {
    const endereco = enderecoPublico(link.token, window.location.origin);
    const mudouDepois = Date.parse(conversa.atualizada_em) > Date.parse(link.criado_em);
    // A confirmação é do endereço que foi copiado: com outro link na tela, ela não vale.
    const copiado = copia?.endereco === endereco ? copia.estado : null;
    if (copiado !== null) {
      aviso =
        copiado === "negada"
          ? "Não foi possível copiar. O link está selecionado: use o atalho de copiar do teclado."
          : "Link copiado.";
    }
    conteudo = (
      <>
        <div className="flex flex-col gap-1.5">
          <Campo
            ref={campo}
            rotulo="Link público"
            readOnly
            value={endereco}
            className="font-mono"
            onFocus={(evento) => evento.currentTarget.select()}
          />
          <p className="text-sm text-fg-muted">
            Criado em {DATA.format(new Date(link.criado_em))}.
            {mudouDepois
              ? " A conversa mudou depois disso, e o link continua mostrando a versão daquele momento. Para compartilhar a atual, revogue este link e crie outro."
              : null}
          </p>
        </div>
        {erro}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Botao
            ref={botaoRevogar}
            variante="quieto"
            className={NO_TOQUE}
            onClick={() => {
              setARevogar(link.token);
              setPassado(ultimo?.pedido ?? null);
              setCopia(null);
            }}
          >
            Revogar link
          </Botao>
          <Botao
            ref={principal}
            variante="primario"
            className={NO_TOQUE}
            onClick={() => void copiar(endereco)}
          >
            {copiado === "recente" ? <IconeFeito /> : <IconeCopiar />}
            {copiado === "recente" ? "Copiado" : "Copiar link"}
          </Botao>
        </div>
      </>
    );
  }

  return (
    <div ref={raiz} className="flex flex-col gap-4">
      {conteudo}
      {/* Sempre na tela, para o leitor de tela anunciar o que entra nele. Vazio, sai só da vista:
          `display: none` o tiraria também da árvore de acessibilidade. */}
      <p role="status" className="text-sm text-fg-muted empty:sr-only">
        {aviso}
      </p>
    </div>
  );
}
