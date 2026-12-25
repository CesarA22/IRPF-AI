import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ComponentType } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { conversaDeExemplo, ID_DEMO } from "../../../mocks/dados.ts";
import { ContextoDoShell } from "@/components/shell/contexto";
import type { Citacao, Conversa, Mensagem } from "@/lib/api/tipos";
import { renderizar } from "@/test/render";
import { AGORA, handlers, servidor } from "@/test/servidor";
import { TelaConversa } from "./tela-conversa";

/**
 * O que foi desenhado, na ordem: os ids de cada mensagem, pelo turno e papel, e as fontes do
 * painel. Numa conversa longa, redesenhar tudo a cada tecla e a cada evento atrasa a digitação.
 */
const desenhos = vi.hoisted(() => ({ mensagens: new Map<string, number[]>(), fontes: [] as string[] }));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

vi.mock("./mensagens", async (importar) => {
  const real = await importar<typeof import("./mensagens")>();
  function contado<P extends { mensagem: Mensagem }>(Original: ComponentType<P>) {
    return function Contado(props: P) {
      const { turno_id, papel, id } = props.mensagem;
      const chave = `${turno_id}:${papel}`;
      desenhos.mensagens.set(chave, [...(desenhos.mensagens.get(chave) ?? []), id]);
      return <Original {...props} />;
    };
  }
  return { ...real, Resposta: contado(real.Resposta), MensagemDoUsuario: contado(real.MensagemDoUsuario) };
});

vi.mock("./fonte", async (importar) => {
  const real = await importar<typeof import("./fonte")>();
  return {
    ...real,
    descreverFonte: (citacao: Citacao) => {
      desenhos.fontes.push(citacao.ref);
      return real.descreverFonte(citacao);
    },
  };
});

// Sem pausa entre as teclas: em máquina carregada, a pausa padrão estoura o prazo do teste.
const teclado = userEvent.setup({ delay: null });
const COM_FOLGA = { timeout: 4000 };

const campo = () => screen.getByLabelText("Pergunta");
const respostas = () => screen.queryAllByRole("article", { name: "Resposta do assistente" });
const painel = () => screen.getByRole("complementary", { name: "Fontes da resposta", hidden: true });

function abrir(conversa: Conversa = conversaDeExemplo(ID_DEMO, AGORA)!) {
  renderizar(
    <ContextoDoShell
      value={{ lateralAberta: true, alternarLateral: vi.fn(), abrirMenu: vi.fn(), depoisDoMenu: vi.fn() }}
    >
      <TelaConversa id={conversa.id} inicial={conversa} />
    </ContextoDoShell>,
  );
}

/** A conversa de exemplo com o turno dela repetido: duas respostas que citam as mesmas fontes. */
function comDuasRespostas(): Conversa {
  const conversa = conversaDeExemplo(ID_DEMO, AGORA)!;
  const repetidas = conversa.mensagens.map((m) => ({ ...m, id: m.id + 100, turno_id: `${m.turno_id}-2` }));
  return { ...conversa, mensagens: [...conversa.mensagens, ...repetidas] };
}

/** O que já foi desenhado até aqui. */
const foto = () => ({ mensagens: new Map(desenhos.mensagens), fontes: [...desenhos.fontes] });

describe("TelaConversa: o que é redesenhado", () => {
  beforeEach(() => {
    desenhos.mensagens.clear();
    desenhos.fontes.length = 0;
  });

  it("digitar não redesenha as mensagens nem as fontes", async () => {
    abrir();
    const antes = foto();
    expect(antes.mensagens.size).toBe(2);
    expect(antes.fontes).toHaveLength(9);

    await teclado.type(campo(), "E os imóveis?");

    expect(campo()).toHaveValue("E os imóveis?");
    expect(foto()).toEqual(antes);
  });

  it("enviar uma pergunta e receber a resposta não redesenha as mensagens que já estavam", async () => {
    servidor.use(...handlers("sempre", { intervaloDoChatMs: 5 }));
    abrir();
    const antes = foto();

    await teclado.type(campo(), "E quais itens estão sem documento?{Enter}");
    await waitFor(() => expect(respostas()).toHaveLength(2), COM_FOLGA);
    // A releitura do fim do turno também chegou: a resposta nova passou a ter o id da API.
    const nova = () => [...desenhos.mensagens].filter(([chave]) => !antes.mensagens.has(chave));
    await waitFor(() => expect(nova().map(([, ids]) => ids.at(-1)! > 0)).toEqual([true, true]), COM_FOLGA);

    for (const [chave, ids] of antes.mensagens) expect(desenhos.mensagens.get(chave)).toEqual(ids);
  });

  it("destacar uma fonte redesenha só a resposta dela, e no painel só a fonte", async () => {
    const conversa = comDuasRespostas();
    servidor.use(http.get("*/v1/conversas/:id", () => HttpResponse.json(conversa)));
    abrir(conversa);
    const antes = foto();
    const primeira = respostas()[0]!;

    await teclado.click(within(primeira).getAllByRole("button", { name: /^Fonte 3/ })[0]!);

    expect(within(painel()).getByRole("heading", { name: "Imóvel" }).closest("li")).toHaveAttribute(
      "aria-current",
      "true",
    );
    const redesenhadas = [...desenhos.mensagens].filter(
      ([chave, ids]) => ids.length > antes.mensagens.get(chave)!.length,
    );
    expect(redesenhadas.map(([chave]) => chave)).toEqual([`${conversa.mensagens[0]!.turno_id}:assistant`]);
    expect(desenhos.fontes.slice(antes.fontes.length)).toEqual(["TipoItem:TI-IMOVEL"]);
  });
});
