import { describe, expect, it } from "vitest";
import { lerSse, type BlocoSse } from "./sse";

const codificador = new TextEncoder();

/** Um corpo que entrega exatamente os pedaços dados, um por leitura. */
function corpo(pedacos: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controle) {
      for (const pedaco of pedacos) {
        controle.enqueue(typeof pedaco === "string" ? codificador.encode(pedaco) : pedaco);
      }
      controle.close();
    },
  });
}

async function todos(stream: ReadableStream<Uint8Array>): Promise<BlocoSse[]> {
  const blocos: BlocoSse[] = [];
  for await (const bloco of lerSse(stream)) blocos.push(bloco);
  return blocos;
}

describe("lerSse", () => {
  it("entrega um bloco por evento, com o nome e o conteúdo de data", async () => {
    const blocos = await todos(
      corpo(['event: status\ndata: {"type":"status"}\n\nevent: done\ndata: {"type":"done"}\n\n']),
    );
    expect(blocos).toEqual([
      { evento: "status", dados: '{"type":"status"}' },
      { evento: "done", dados: '{"type":"done"}' },
    ]);
  });

  it("monta o bloco que chega partido em qualquer ponto", async () => {
    const texto = 'event: token\ndata: {"text":"ação"}\n\n';
    for (let corte = 1; corte < texto.length; corte += 1) {
      const blocos = await todos(corpo([texto.slice(0, corte), texto.slice(corte)]));
      expect(blocos, `corte em ${corte}`).toEqual([{ evento: "token", dados: '{"text":"ação"}' }]);
    }
  });

  it("não quebra o caractere acentuado que chega dividido entre dois pedaços", async () => {
    const bytes = codificador.encode("data: verificação\n\n");
    // "ç" ocupa dois bytes: o corte cai no meio dele.
    const meio = bytes.indexOf(0xc3) + 1;
    const blocos = await todos(corpo([bytes.slice(0, meio), bytes.slice(meio)]));
    expect(blocos).toEqual([{ evento: "message", dados: "verificação" }]);
  });

  it("aceita as três quebras de linha da especificação, mesmo com o par CR LF dividido", async () => {
    expect(await todos(corpo(["event: a\r\ndata: 1\r\n\r\n"]))).toEqual([{ evento: "a", dados: "1" }]);
    expect(await todos(corpo(["event: a\rdata: 1\r\r"]))).toEqual([{ evento: "a", dados: "1" }]);
    expect(await todos(corpo(["event: a\r", "\ndata: 1\r", "\n\r", "\n"]))).toEqual([
      { evento: "a", dados: "1" },
    ]);
  });

  it("entrega o evento encerrado por CR sem esperar o próximo pedaço", async () => {
    let controle!: ReadableStreamDefaultController<Uint8Array>;
    const origem = new ReadableStream<Uint8Array>({ start: (c) => void (controle = c) });
    const leitura = lerSse(origem);

    // A origem continua aberta: o evento precisa sair já, sem outro byte.
    controle.enqueue(codificador.encode("data: teste\r\r"));
    await expect(leitura.next()).resolves.toEqual({
      done: false,
      value: { evento: "message", dados: "teste" },
    });

    // O LF que completa o par chega no pedaço seguinte e não conta como linha em branco.
    controle.enqueue(codificador.encode("\ndata: um\r"));
    controle.enqueue(codificador.encode("\ndata: dois\r"));
    controle.enqueue(codificador.encode("\n\r"));
    await expect(leitura.next()).resolves.toEqual({
      done: false,
      value: { evento: "message", dados: "um\ndois" },
    });

    controle.close();
    await expect(leitura.next()).resolves.toEqual({ done: true, value: undefined });
  });

  it("junta várias linhas de data com quebra de linha e tira só um espaço depois dos dois-pontos", async () => {
    expect(await todos(corpo(["data: um\ndata:  dois\ndata:tres\n\n"]))).toEqual([
      { evento: "message", dados: "um\n dois\ntres" },
    ]);
  });

  it("ignora comentário, campo desconhecido e bloco sem data", async () => {
    const blocos = await todos(
      corpo([": batimento\n\nid: 7\nretry: 100\nevent: vazio\n\nevent: status\ndata: x\n\n"]),
    );
    expect(blocos).toEqual([{ evento: "status", dados: "x" }]);
  });

  it("descarta o bloco que ficou incompleto quando o stream termina", async () => {
    expect(await todos(corpo(["event: done\ndata: 1\n\nevent: token\ndata: pela meta"]))).toEqual([
      { evento: "done", dados: "1" },
    ]);
  });

  it("repassa a falha de leitura a quem consome", async () => {
    const falha = new TypeError("conexão caiu");
    const stream = new ReadableStream<Uint8Array>({
      start(controle) {
        controle.enqueue(codificador.encode("data: 1\n\n"));
      },
      pull(controle) {
        controle.error(falha);
      },
    });
    const vistos: BlocoSse[] = [];
    await expect(
      (async () => {
        for await (const bloco of lerSse(stream)) vistos.push(bloco);
      })(),
    ).rejects.toBe(falha);
    expect(vistos).toEqual([{ evento: "message", dados: "1" }]);
  });

  it("cancela o corpo quando quem consome para antes do fim", async () => {
    let cancelado = false;
    const stream = new ReadableStream<Uint8Array>({
      start(controle) {
        controle.enqueue(codificador.encode("data: 1\n\ndata: 2\n\n"));
      },
      cancel() {
        cancelado = true;
      },
    });
    for await (const bloco of lerSse(stream)) {
      expect(bloco.dados).toBe("1");
      break;
    }
    expect(cancelado).toBe(true);
  });
});
