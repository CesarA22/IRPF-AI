"use client";

import { useRouter } from "next/navigation";
import { useEffect, useEffectEvent, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { useAnunciar } from "@/components/shell/anuncios";
import { Botao } from "@/components/ui/botao";
import { Campo } from "@/components/ui/campo";
import { ErroApi, sessaoExpirou } from "@/lib/api/cliente";
import { useCriarSenha, useSair, useSessao } from "@/lib/api/sessao";
import { useHidratado } from "@/lib/hooks/use-hidratado";
import {
  MINIMO_UTIL,
  recusaDaSenha,
  SENHA_MAXIMA,
  SENHA_MINIMA,
  tamanhoDaSenha,
  type RecusaDaSenha,
} from "@/lib/senha";
import { Coluna, Falha } from "./coluna";
import { muitasTentativas } from "./tentativas";

const TITULO = "Crie a sua senha";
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
      porque: "Não foi possível confirmar a troca, e a senha pode já ser a nova. Tente de novo.",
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

interface PropsDaSenha {
  /** A temporária que a pessoa acabou de digitar para entrar. Sem ela, o formulário a pede. */
  digitada?: string;
  /** Volta ao login e diz por quê. */
  aoVoltar: (motivo: string) => void;
}

/** A senha que veio de quem administra só serve para criar outra: o app não abre antes disso (ADR 0015). */
export function CriarSenha({ digitada, aoVoltar }: PropsDaSenha) {
  const router = useRouter();
  const anunciar = useAnunciar();
  const hidratado = useHidratado();
  const sessao = useSessao();
  const criar = useCriarSenha();
  const sair = useSair(() => undefined);
  const formulario = useRef<HTMLFormElement>(null);
  const [senhas, setSenhas] = useState({ temporaria: digitada ?? "", nova: "", repetida: "" });
  const [aVista, setAVista] = useState(false);
  /** Os campos que a pessoa já terminou de preencher. Nos outros, nada aparece em vermelho. */
  const [conferidos, setConferidos] = useState<readonly NomeDoCampo[]>([]);
  /** As do último envio: o que a API recusou vale enquanto o campo tem aquele texto. */
  const [enviadas, setEnviadas] = useState(senhas);

  // Vale também para quem abre esta tela sem precisar dela.
  const emDia = sessao.data?.troca_de_senha_obrigatoria === false;
  useEffect(() => {
    if (emDia) router.replace("/");
  }, [emDia, router]);
  const salvando = criar.isPending || emDia;

  const { usuario = "", nome = "" } = sessao.data ?? {};
  const recusa = recusaDaSenha(senhas.nova, { usuario, nome, temporaria: senhas.temporaria });
  // Com a sessão terminada, a tela já está saindo daqui.
  const falha = criar.error && !sessaoExpirou(criar.error) ? lerFalha(criar.error) : null;
  const daApi = (campo: NomeDoCampo) =>
    falha?.campo === campo && enviadas[campo] === senhas[campo] ? falha.porque : null;
  const erros = {
    temporaria: daApi("temporaria"),
    nova: recusa ? RECUSAS[recusa] : daApi("nova"),
    repetida: senhas.nova === senhas.repetida ? null : "As duas senhas não são iguais.",
  };

  const propsDe = (campo: NomeDoCampo) => ({
    name: campo,
    type: aVista ? "text" : "password",
    value: senhas[campo],
    erro: conferidos.includes(campo) ? erros[campo] : null,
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
    const { campo, porque } = lerFalha(erro);
    if (sessaoExpirou(erro))
      aoVoltar("A sessão terminou. Se a senha nova não servir, entre com a temporária.");
    // Ela acabou de servir para entrar. A troca já foi feita, e a senha que vale pode não ser a deste envio.
    else if (campo === "temporaria" && digitada !== undefined)
      aoVoltar("A senha temporária não vale mais. Entre com a que você criou ou com a última que recebeu.");
    else if (campo) voltarAo(campo, porque);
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

  return (
    <Coluna titulo={TITULO} descricao="Você entrou com uma senha temporária. Escolha a sua para continuar.">
      {/* O nome do formulário é lido quando o foco entra nele: quem não vê a tela fica sabendo do passo. */}
      <form
        ref={formulario}
        aria-label={TITULO}
        method="post"
        onSubmit={aoEnviar}
        className="mt-8 flex flex-col gap-4"
      >
        {/* Para o gerenciador de senhas saber de quem é a senha nova. */}
        <input type="text" name="usuario" autoComplete="username" value={usuario} readOnly hidden />
        {digitada === undefined ? (
          <Campo
            rotulo="Senha temporária"
            autoComplete="current-password"
            autoFocus
            linhasDaAjuda={2}
            {...propsDe("temporaria")}
          />
        ) : null}
        <Campo
          rotulo="Senha nova"
          autoComplete="new-password"
          autoFocus={digitada !== undefined}
          ajuda={quantoFalta(senhas.nova)}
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
        <Campo rotulo="Repita a senha nova" autoComplete="new-password" {...propsDe("repetida")} />
        <div className="flex flex-col gap-3">
          <Botao
            variante="primario"
            tamanho="lg"
            type="submit"
            disabled={!hidratado}
            aria-disabled={salvando || sair.pedindo}
          >
            {salvando ? "Salvando…" : "Salvar e continuar"}
          </Botao>
          <Botao
            variante="quieto"
            tamanho="lg"
            disabled={!hidratado}
            aria-disabled={salvando || sair.pedindo}
            onClick={() => {
              if (salvando) return;
              criar.reset();
              sair.pedir();
            }}
          >
            Sair
          </Botao>
          <Falha>
            {naoSaiu ? "Não foi possível sair. Tente de novo." : falha?.campo === null ? falha.porque : null}
          </Falha>
        </div>
      </form>
    </Coluna>
  );
}
