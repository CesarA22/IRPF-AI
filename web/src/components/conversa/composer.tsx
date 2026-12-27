"use client";

import {
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  type Ref,
} from "react";
import { IconeEnviar, IconeParar } from "@/components/ui/icones";
import { Teclas } from "@/components/ui/tecla";
import { cx } from "@/lib/cx";
import { focoEmUso } from "@/lib/foco";

const ALTURA_MAXIMA = 200;
/** O teto da API para uma pergunta, em caracteres (`CHAT_MAX_QUESTION_CHARS`, no padrão). */
const LIMITE = 2_000;

/** Quantos caracteres a pergunta tem, contados como a API conta, se ela passou do limite. */
function excesso(pergunta: string): number | null {
  // `length` conta unidades de 16 bits, que nunca são menos que os caracteres.
  if (pergunta.length <= LIMITE) return null;
  const total = [...pergunta].length;
  return total > LIMITE ? total : null;
}

/** O lembrete que fica sob o campo quando não há nada mais urgente a dizer. */
export function LembreteDoComposer() {
  return <p>Toda resposta cita as fontes e passa por verificação. Na dúvida, o assistente se abstém.</p>;
}

/** O que a tela pode pedir ao campo da pergunta. */
export interface ControleDoComposer {
  /** Se o campo ainda tem `aSubstituir`, o texto fica selecionado: o que for digitado toma o lugar. */
  focar(aSubstituir?: string | null): void;
  /**
   * Tira a seleção que `focar` pôs na pergunta `enviada`: o que for digitado continua o texto. A que a
   * pessoa fez em outro texto fica.
   */
  desmarcar(enviada: string): void;
}

interface Props {
  /** Para a tela levar o foco ao campo depois de uma ação cujo botão some. */
  ref?: Ref<ControleDoComposer>;
  valor: string;
  aoMudar: (valor: string) => void;
  /** Recebe a pergunta já sem espaços nas pontas. */
  aoEnviar: (pergunta: string) => void;
  /** Há uma pergunta sendo respondida: dá para escrever a próxima, mas não para enviar. */
  ocupado?: boolean;
  /** Interrompe a resposta em andamento. Com ela, o botão de enviar vira o de parar enquanto ocupado. */
  aoParar?: () => void;
  /** O que aparece sob o campo, no lugar do lembrete: o andamento do envio ou o motivo da falha. */
  aviso?: ReactNode;
  focarAoAbrir?: boolean;
}

/** Campo da pergunta. Enter envia; Shift+Enter quebra a linha; cresce até um teto e rola. */
export function Composer({
  ref,
  valor,
  aoMudar,
  aoEnviar,
  ocupado = false,
  aoParar,
  aviso,
  focarAoAbrir = false,
}: Props) {
  const id = useId();
  const campo = useRef<HTMLTextAreaElement>(null);
  const botao = useRef<HTMLButtonElement>(null);
  const idDoLimite = useId();
  const pergunta = valor.trim();
  const passou = excesso(pergunta);
  const podeEnviar = pergunta !== "" && !ocupado && passou === null;
  const parando = ocupado && aoParar !== undefined;
  // A tela pode demorar a abrir, e a pessoa já estar escrevendo um nome na lista. Tirá-la de lá gravaria
  // o nome pela metade.
  const [pegarOFoco] = useState(() => focarAoAbrir && !focoEmUso());

  useImperativeHandle(
    ref,
    () => ({
      focar: (aSubstituir) => {
        campo.current?.focus();
        if (campo.current?.value.trim() === aSubstituir) campo.current?.select();
      },
      desmarcar: (enviada) => {
        if (campo.current?.value.trim() !== enviada) return;
        const { selectionStart, selectionEnd, value } = campo.current;
        if (selectionStart !== 0 || selectionEnd !== value.length) return;
        campo.current.setSelectionRange(value.length, value.length);
      },
    }),
    [],
  );

  // A resposta terminou com o foco no botão de parar, que volta a ser o de enviar e pode ficar
  // desabilitado: o foco vai para o campo, em vez de se perder. O navegador tira o foco de um
  // botão que fica desabilitado sem avisar, e por isso quem lembra onde ele estava é esta ref.
  const focoNoBotao = useRef(false);
  useEffect(() => {
    if (parando || !focoNoBotao.current || !botao.current?.disabled) return;
    focoNoBotao.current = false;
    // Só quando o foco ficou sem dono: se a pessoa já o levou a outro lugar, ele fica lá.
    const ativo = document.activeElement;
    if (ativo === botao.current || ativo === document.body) campo.current?.focus();
  }, [parando]);

  useLayoutEffect(() => {
    const elemento = campo.current;
    if (!elemento) return;
    elemento.style.height = "auto";
    elemento.style.height = `${Math.min(elemento.scrollHeight, ALTURA_MAXIMA)}px`;
  }, [valor]);

  function enviar(evento?: FormEvent) {
    evento?.preventDefault();
    if (podeEnviar) aoEnviar(pergunta);
  }

  function aoClicar(evento: MouseEvent<HTMLButtonElement>) {
    // O botão troca de papel no próprio clique, e o segundo clique de um clique duplo cai no papel
    // que o primeiro deixou: pararia o que acabou de ser enviado, ou enviaria o rascunho logo
    // depois de parar. Ele não conta em nenhum dos dois papéis.
    if (evento.detail > 1) {
      evento.preventDefault();
      return;
    }
    // No papel de enviar, o clique segue para o envio do formulário.
    if (!parando) return;
    // Parar devolve o botão ao papel de enviar ainda dentro do clique. Sem cancelar a ação padrão,
    // o navegador submeteria o formulário com o botão já como enviar, e o rascunho sairia sozinho.
    evento.preventDefault();
    aoParar();
  }

  function aoPressionarOBotao(evento: KeyboardEvent<HTMLButtonElement>) {
    // Tecla presa: cada repetição do Enter seria outro clique, no papel que o anterior deixou.
    // Cancelado o keydown, o navegador não gera o clique. Só o primeiro Enter vale.
    if (evento.repeat) evento.preventDefault();
  }

  function aoPressionar(evento: KeyboardEvent<HTMLTextAreaElement>) {
    // O Enter que confirma e o Esc que cancela uma composição (IME) são do teclado, não do campo.
    if (evento.nativeEvent.isComposing) return;
    if (evento.key === "Escape" && parando) {
      evento.preventDefault();
      aoParar();
      return;
    }
    if (evento.key === "Enter" && !evento.shiftKey) {
      evento.preventDefault();
      enviar();
    }
  }

  return (
    <div>
      <form
        onSubmit={enviar}
        className="flex flex-col rounded-lg border border-line-strong bg-raised transition-[border-color,box-shadow] focus-within:border-focus focus-within:shadow-[0_0_0_1px_var(--color-focus)] pointer-coarse:flex-row pointer-coarse:items-end"
      >
        <label htmlFor={id} className="sr-only">
          Pergunta
        </label>
        <textarea
          ref={campo}
          id={id}
          rows={1}
          value={valor}
          autoFocus={pegarOFoco}
          onChange={(evento) => aoMudar(evento.target.value)}
          onKeyDown={aoPressionar}
          placeholder="Faça uma pergunta"
          aria-invalid={passou !== null}
          aria-describedby={passou === null ? undefined : idDoLimite}
          // `flex-1` só na linha (toque): na coluna ele faz o navegador ignorar a altura, e o campo não cresce.
          className="block w-full min-w-0 resize-none bg-transparent px-4 pt-3 pb-1 text-md text-fg placeholder:text-fg-subtle focus-visible:outline-none pointer-coarse:flex-1 pointer-coarse:py-3 pointer-coarse:text-lg"
        />
        <div className="flex items-center justify-between gap-3 pt-1 pr-2 pb-2 pl-4 pointer-coarse:p-1">
          <p className="flex items-center gap-1.5 text-xs text-fg-subtle pointer-coarse:hidden">
            {parando ? (
              <>
                <Teclas teclas={["Esc"]} /> interrompe
              </>
            ) : (
              <>
                <Teclas teclas={["Enter"]} /> envia
                <span aria-hidden className="text-fg-disabled">
                  ·
                </span>
                <Teclas teclas={["Shift", "Enter"]} /> quebra a linha
              </>
            )}
          </p>
          {/* Um botão só, que troca de papel: o foco de quem clicou em enviar continua nele. */}
          <button
            ref={botao}
            type={parando ? "button" : "submit"}
            disabled={!parando && !podeEnviar}
            aria-label={parando ? "Parar resposta" : "Enviar pergunta"}
            onClick={aoClicar}
            onKeyDown={aoPressionarOBotao}
            onFocus={() => (focoNoBotao.current = true)}
            onBlur={() => (focoNoBotao.current = false)}
            className={cx(
              "inline-flex size-8 shrink-0 items-center justify-center rounded-sm transition-colors pointer-coarse:size-10",
              parando
                ? "border border-line-strong bg-raised text-fg hover:bg-hover active:bg-active"
                : "bg-brand text-on-brand enabled:hover:bg-brand-hover enabled:active:bg-brand-active disabled:bg-active disabled:text-fg-disabled",
            )}
          >
            {parando ? <IconeParar tamanho={14} className="fill-current" /> : <IconeEnviar />}
          </button>
        </div>
      </form>
      <div className="mt-2 flex min-h-4 flex-col items-center text-center text-xs text-fg-subtle">
        {/* Com o texto longo demais, o aviso da tela sai da vista, mas não da página: a região do
            andamento que some e volta já preenchida nem sempre é anunciada. */}
        {aviso ? (
          <div className={passou === null ? "contents" : "sr-only"}>{aviso}</div>
        ) : passou === null ? (
          <LembreteDoComposer />
        ) : null}
        {passou === null ? null : (
          <p className="text-danger">
            {/* O alerta não muda enquanto a pessoa corta o texto: o leitor de tela o anuncia uma vez. */}
            <span id={idDoLimite} role="alert">
              A pergunta passou do limite de {LIMITE.toLocaleString("pt-BR")} caracteres.
            </span>{" "}
            <span className="tabular-nums">Ela tem {passou.toLocaleString("pt-BR")}.</span>
          </p>
        )}
      </div>
    </div>
  );
}
