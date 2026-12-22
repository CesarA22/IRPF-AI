import { isIP } from "node:net";

/**
 * IP do cliente, como a borda da hospedagem informou no `X-Real-IP`. No Railway é esse o header
 * que a documentação garante; o `X-Forwarded-For` não é usado, porque nada garante que a borda o
 * mande nem que descarte o que o navegador escreveu nele.
 *
 * Só vale um endereço IP sozinho. Qualquer outra coisa (vazio, lista, nome, porta) é descartada:
 * melhor a API ficar com o endereço de quem conectou do que com um valor duvidoso.
 */
export function ipDoCliente(xRealIp: string | null): string | null {
  const valor = (xRealIp ?? "").trim();
  return isIP(valor) !== 0 ? valor : null;
}

/**
 * Leva o IP do cliente da requisição recebida para a que vai à API. A API limita tentativas de
 * login por IP e lê o `X-Real-IP`; o `X-Forwarded-For` vai com o mesmo valor, para quem ainda o
 * leia. Os dois são sempre sobrescritos, ou removidos se não há IP válido: o que o navegador
 * mandou nesses headers nunca chega à API.
 */
export function levarIpDoCliente(origem: Pick<Headers, "get">, destino: Headers): void {
  const ip = ipDoCliente(origem.get("x-real-ip"));
  if (ip === null) {
    destino.delete("x-real-ip");
    destino.delete("x-forwarded-for");
    return;
  }
  destino.set("x-real-ip", ip);
  destino.set("x-forwarded-for", ip);
}
