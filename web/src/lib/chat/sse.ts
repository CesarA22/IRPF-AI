/**
 * Leitor de Server-Sent Events sobre `fetch`.
 *
 * O `EventSource` do navegador só faz GET e não manda header: não serve ao `/v1/chat`, que é um
 * POST com token de CSRF. Aqui o corpo da resposta é lido em pedaços e cada evento sai assim que
 * a linha em branco que o encerra chega.
 */

/** Um evento do stream: o nome (`event:`) e o conteúdo (`data:`), ainda como texto. */
export interface BlocoSse {
  evento: string;
  dados: string;
}

const LF = 10;
const CR = 13;

/**
 * Entrega um bloco por evento, conforme a especificação do formato:
 * - a linha termina em LF, CR ou CR LF, e o par pode chegar dividido entre dois pedaços;
 * - várias linhas `data:` do mesmo evento são unidas com quebra de linha;
 * - comentário (linha que começa com dois-pontos), campo desconhecido e evento sem `data` são
 *   ignorados;
 * - o evento que ficou sem a linha em branco quando o stream acaba é descartado.
 *
 * Falha de leitura (rede caiu, pedido abortado) sai como exceção para quem consome. Se quem
 * consome para antes do fim, o corpo é cancelado e a conexão é liberada.
 */
export async function* lerSse(corpo: ReadableStream<Uint8Array>): AsyncGenerator<BlocoSse, void, undefined> {
  const leitor = corpo.getReader();
  // `stream: true` guarda o começo de um caractere de mais de um byte até o resto chegar.
  const decodificador = new TextDecoder("utf-8");
  let pendente = "";
  let evento = "";
  let dados: string[] = [];

  /** Consome as linhas completas de `pendente` e entrega os eventos que elas encerram. */
  function* eventosProntos(fim: boolean): Generator<BlocoSse, void, undefined> {
    let inicio = 0;
    for (let i = 0; i < pendente.length; i += 1) {
      const codigo = pendente.charCodeAt(i);
      if (codigo !== LF && codigo !== CR) continue;
      // CR no fim do pedaço: o LF do par pode estar no próximo. No fim do stream, não há próximo.
      if (codigo === CR && i + 1 === pendente.length && !fim) break;
      const linha = pendente.slice(inicio, i);
      if (codigo === CR && pendente.charCodeAt(i + 1) === LF) i += 1;
      inicio = i + 1;

      if (linha === "") {
        if (dados.length > 0) yield { evento: evento || "message", dados: dados.join("\n") };
        evento = "";
        dados = [];
        continue;
      }
      if (linha.startsWith(":")) continue;
      const corte = linha.indexOf(":");
      const campo = corte === -1 ? linha : linha.slice(0, corte);
      let valor = corte === -1 ? "" : linha.slice(corte + 1);
      if (valor.startsWith(" ")) valor = valor.slice(1);
      if (campo === "event") evento = valor;
      else if (campo === "data") dados.push(valor);
    }
    pendente = pendente.slice(inicio);
  }

  try {
    for (;;) {
      const { done, value } = await leitor.read();
      if (done) {
        yield* eventosProntos(true);
        return;
      }
      pendente += decodificador.decode(value, { stream: true });
      yield* eventosProntos(false);
    }
  } finally {
    // Depois de uma falha de leitura o cancelamento também falha: não há mais o que liberar.
    await leitor.cancel().catch(() => undefined);
  }
}
