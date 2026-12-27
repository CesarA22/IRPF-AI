"use client";

import { AlertDialog } from "radix-ui";
import { useEffect, useEffectEvent, useId, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { muitasTentativas } from "@/components/login/tentativas";
import { Botao } from "@/components/ui/botao";
import { Campo } from "@/components/ui/campo";
import { ErroApi, irParaLogin, sessaoExpirou } from "@/lib/api/cliente";
import { useCriarSenha, useSair, useSessao, useTemporariaDigitada } from "@/lib/api/sessao";
import {
  MINIMO_UTIL,
  recusaDaSenha,
  SENHA_MAXIMA,
  SENHA_MINIMA,
  tamanhoDaSenha,
  type RecusaDaSenha,
} from "@/lib/senha";
import { useAnunciar } from "./anuncios";

const TITULO = "Crie a sua senha";
const NO_TOQUE = "pointer-coarse:h-10";
const REGRA = `Pelo menos ${SENHA_MINIMA} caracteres. Uma frase com espaços serve.`;
/** O que a pessoa lê para cada recusa (ADR 0015). A da senha comum só vem da API, que tem a lista. */
const RECUSAS: Record<RecusaDaSenha | "senha_comum", string> = {
  senha_curta: `Use pelo menos ${SENHA_MINIMA} caracteres, e pelo menos ${MINIMO_UTIL} que não sejam espaços.`,
  senha_longa: `Use até ${SENHA_MAXIMA} caracteres.`,
  senha_comum: "É fácil de adivinhar. Escolha outra, como uma frase que só você usaria.",
  senha_igual_usuario: "A senha não pode ter o seu nome nem o seu usuário.",
  senha_igual_temporaria: "A senha nova não pode ser a temporária nem conter a temporária.",
  senha_igual_atual: "A senha nova não pode ser a de agora nem conter a de agora.",
  validation_error: "Há um caractere que a senha não aceita. Digite de novo, sem colar.",
};
const ehRecusa = (codigo: string): codigo is keyof typeof RECUSAS => Object.hasOwn(RECUSAS, codigo);

type NomeDoCampo = "temporaria" | "nova" | "repetida";

/** O que a tela diz quando a troca falha, e em que campo. Sem campo, é do envio. */
function lerFalha(erro: Error): { campo: NomeDoCampo | null; porque: string } {
  if (!(erro instanceof ErroApi) || erro.status >= 500)
    return {
      campo: null,
      porque: "Não foi possível confirmar, e a senha pode já ser a nova. Tente de novo.",
    };
  if (ehRecusa(erro.codigo)) return { campo: "nova", porque: RECUSAS[erro.codigo] };
  if (erro.codigo === "senha_atual_incorreta")
    return {
      campo: "temporaria",
      porque: "Não confere. Se você já criou a sua senha, saia e entre com ela.",
    };
  if (erro.codigo === "muitas_tentativas") return { campo: null, porque: muitasTentativas(erro) };
  return { campo: null, porque: "Não foi possível trocar a senha agora. Tente de novo em instantes." };
}

/** Enquanto a pessoa escreve. Ela não vê o que digitou, e contar 15 caracteres de cabeça é difícil. */
function quantoFalta(senha: string): string {
  const faltam = SENHA_MINIMA - tamanhoDaSenha(senha);
  if (senha === "") return REGRA;
  if (faltam > 0) return faltam === 1 ? "Falta 1 caractere." : `Faltam ${faltam} caracteres.`;
  return "Tamanho suficiente.";
}

/**
 * A senha que veio de quem administra só serve para criar outra (ADR 0015). O diálogo abre sobre o app, que não
 * pede nada à API até a troca. Ele não fecha com Esc nem com um clique fora: ou a pessoa cria a senha, ou sai.
 */
export function CriarSenha() {
  const { data: sessao } = useSessao();
  const anunciar = useAnunciar();
  return (
    <AlertDialog.Root open={sessao?.troca_de_senha_obrigatoria === true}>
      <AlertDialog.Portal>
        <AlertDialog.Overlay
          // Um clique fora não tira o foco do campo.
          onMouseDown={(evento) => {
            if (evento.target === evento.currentTarget) evento.preventDefault();
          }}
          className="fixed inset-0 z-50 grid grid-cols-[minmax(0,1fr)] place-items-center overflow-y-auto bg-scrim p-4 data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in"
        >
          <AlertDialog.Content
            onOpenAutoFocus={(evento) => {
              evento.preventDefault();
              if (evento.currentTarget instanceof HTMLElement)
                evento.currentTarget.querySelector<HTMLElement>("input:not([hidden])")?.focus();
            }}
            onCloseAutoFocus={(evento) => {
              evento.preventDefault();
              document.querySelector<HTMLElement>("#conteudo textarea")?.focus();
              anunciar("Senha criada.");
            }}
            className="flex w-full max-w-dialogo flex-col gap-5 rounded-lg bg-overlay p-5 shadow-overlay outline-none data-[state=closed]:animate-fade-out data-[state=open]:animate-pop-in"
          >
            <div className="flex flex-col gap-1.5">
              <AlertDialog.Title className="text-lg font-semibold text-fg-strong">{TITULO}</AlertDialog.Title>
              <AlertDialog.Description className="text-sm text-fg-muted">
                Você entrou com uma senha temporária. Escolha a sua para continuar.
              </AlertDialog.Description>
            </div>
            <Formulario />
          </AlertDialog.Content>
        </AlertDialog.Overlay>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

function Formulario() {
  const anunciar = useAnunciar();
  const sessao = useSessao();
  const criar = useCriarSenha();
  const sair = useSair(() => undefined, "troca");
  const digitada = useTemporariaDigitada();
  const idDaFalha = useId();
  const formulario = useRef<HTMLFormElement>(null);
  const [senhas, setSenhas] = useState({ temporaria: digitada ?? "", nova: "", repetida: "" });
  /** O campo da temporária: quem acabou de digitá-la só o vê se a API a recusar. */
  const [comTemporaria, setComTemporaria] = useState(digitada === null);
  const [aVista, setAVista] = useState(false);
  /** Os campos que a pessoa já terminou de preencher. Nos outros, nada aparece em vermelho. */
  const [conferidos, setConferidos] = useState<readonly NomeDoCampo[]>([]);
  /** As do último envio: o que a API recusou vale enquanto o campo tem aquele texto. */
  const [enviadas, setEnviadas] = useState(senhas);
  // Trocada a senha, o diálogo ainda fica na tela enquanto sai.
  const salvando = criar.isPending || criar.isSuccess;

  const { usuario = "", nome = "" } = sessao.data ?? {};
  const recusa = recusaDaSenha(senhas.nova, { usuario, nome, temporaria: senhas.temporaria });
  // Com a sessão terminada, a página já está indo ao login.
  const falha = criar.error && !sessaoExpirou(criar.error) ? lerFalha(criar.error) : null;
  if (falha?.campo === "temporaria" && !comTemporaria) setComTemporaria(true);
  const daApi = (campo: NomeDoCampo) =>
    falha?.campo === campo && enviadas[campo] === senhas[campo] ? falha.porque : null;
  const erros = {
    temporaria: daApi("temporaria"),
    nova: recusa ? RECUSAS[recusa] : daApi("nova"),
    repetida: senhas.nova === senhas.repetida ? null : "As duas senhas não são iguais.",
  };
  const erroDe = (campo: NomeDoCampo) => (conferidos.includes(campo) ? erros[campo] : null);

  const propsDe = (campo: NomeDoCampo) => ({
    name: campo,
    type: aVista ? "text" : "password",
    value: senhas[campo],
    required: true,
    autoCapitalize: "none",
    spellCheck: false,
    onChange: ({ target }: ChangeEvent<HTMLInputElement>) => {
      setSenhas({ ...senhas, [campo]: target.value });
      // Com a nova pela metade, a repetição está sempre diferente.
      setConferidos(conferidos.filter((c) => c !== campo && !(campo === "nova" && c === "repetida")));
    },
    onBlur: () => {
      if (senhas[campo] !== "") setConferidos([...conferidos, campo]);
    },
  });

  /** O motivo é lido quando o foco entra no campo. Quem já está nele não o ouviria. */
  function voltarAo(campo: NomeDoCampo, porque: string) {
    const alvo = formulario.current?.elements.namedItem(campo);
    if (alvo === document.activeElement) anunciar(porque);
    else if (alvo instanceof HTMLElement) alvo.focus();
  }

  const aoFalhar = useEffectEvent((erro: Error) => {
    if (sessaoExpirou(erro)) return irParaLogin();
    const { campo, porque } = lerFalha(erro);
    if (campo) voltarAo(campo, porque);
  });
  // Depois de o motivo aparecer no campo: é com ele que o leitor de tela o lê quando o foco chega.
  useEffect(() => {
    if (criar.error) aoFalhar(criar.error);
  }, [criar.error]);

  function aoEnviar(evento: FormEvent<HTMLFormElement>) {
    evento.preventDefault();
    if (salvando || sair.pedindo) return;
    setConferidos(["temporaria", "nova", "repetida"]);
    if (recusa) voltarAo("nova", RECUSAS[recusa]);
    else if (erros.repetida) voltarAo("repetida", erros.repetida);
    else {
      setEnviadas(senhas);
      criar.pedir({ senha_atual: senhas.temporaria, senha_nova: senhas.nova });
    }
  }

  // O último pedido é o que a tela conta: sair apaga a falha da troca.
  const naoSaiu = criar.isIdle && sair.falhou && !sair.pedindo;
  const doEnvio = naoSaiu
    ? "Não foi possível sair. Tente de novo."
    : falha?.campo === null
      ? falha.porque
      : null;

  return (
    // O envio é por JavaScript. Se o navegador enviasse por conta própria, o POST não poria a senha na URL.
    <form
      ref={formulario}
      aria-label={TITULO}
      method="post"
      onSubmit={aoEnviar}
      className="flex flex-col gap-3"
    >
      {/* Para o gerenciador de senhas saber de quem é a senha nova. */}
      <input type="text" name="usuario" autoComplete="username" value={usuario} readOnly hidden />
      {comTemporaria ? (
        <Campo
          rotulo="Senha temporária"
          autoComplete="current-password"
          erro={erroDe("temporaria")}
          linhasDaAjuda={2}
          {...propsDe("temporaria")}
        />
      ) : null}
      <Campo
        rotulo="Senha nova"
        autoComplete="new-password"
        ajuda={quantoFalta(senhas.nova)}
        erro={erroDe("nova")}
        linhasDaAjuda={2}
        acao={
          <button
            type="button"
            onClick={() => setAVista(!aVista)}
            className="rounded-xs text-sm text-fg-muted transition-colors hover:text-fg pointer-coarse:-my-2.5 pointer-coarse:h-10"
          >
            {aVista ? "Ocultar" : "Mostrar"} <span className="sr-only">as senhas</span>
          </button>
        }
        {...propsDe("nova")}
      />
      {/* O lugar do que falta na repetição é também o do que falhou no envio: nada se move quando um deles vem. */}
      <div className="flex flex-col gap-1.5">
        <Campo
          rotulo="Repita a senha nova"
          autoComplete="new-password"
          aria-invalid={erroDe("repetida") ? true : undefined}
          aria-describedby={erroDe("repetida") ? idDaFalha : undefined}
          {...propsDe("repetida")}
        />
        <p id={idDaFalha} role="alert" className="min-h-10 text-sm text-danger">
          {erroDe("repetida") ?? doEnvio}
        </p>
      </div>
      <div className="flex justify-end gap-2">
        <Botao
          variante="quieto"
          className={NO_TOQUE}
          aria-disabled={salvando || sair.pedindo}
          onClick={() => {
            if (salvando) return;
            criar.reset();
            sair.pedir();
          }}
        >
          Sair
        </Botao>
        <Botao
          variante="primario"
          className={NO_TOQUE}
          type="submit"
          aria-disabled={salvando || sair.pedindo}
          aria-describedby={doEnvio ? idDaFalha : undefined}
        >
          {salvando ? "Salvando…" : "Salvar e continuar"}
        </Botao>
      </div>
    </form>
  );
}
