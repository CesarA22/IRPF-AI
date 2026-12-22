/**
 * Verificação de saúde para a hospedagem: diz só que o servidor do web está de pé.
 *
 * Não lê a requisição nem chama a API, de propósito. A hospedagem repete esta chamada enquanto o
 * serviço está no ar e reinicia quem falha; se a resposta dependesse da API, uma queda dela
 * derrubaria o web junto. Como nada aqui varia, o Next gera a resposta no build e a repete.
 *
 * Abre sem sessão (ver `rotaPublica`) e não diz nada do ambiente: nem versão, nem endereço.
 */
export async function GET(): Promise<Response> {
  return Response.json({ status: "ok" }, { headers: { "cache-control": "no-store" } });
}
