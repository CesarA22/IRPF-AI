/** A API trata onze ou mais dígitos seguidos como possível documento e recusa o id (422). */
const PARECE_DOCUMENTO = /[0-9]{11}/;

/**
 * Id de um turno, gerado no navegador: hex de 32, único por pergunta.
 *
 * É ele que torna o reenvio seguro. A mesma pergunta reenviada com o mesmo id nunca vira um
 * segundo turno: a API reemite a resposta gravada ou responde de novo no mesmo lugar.
 *
 * Cerca de 5% dos UUID têm onze dígitos seguidos; nesse caso sorteia outro.
 */
export function novoTurnoId(sortear: () => string = () => crypto.randomUUID()): string {
  for (;;) {
    const id = sortear().replaceAll("-", "");
    if (!PARECE_DOCUMENTO.test(id)) return id;
  }
}
