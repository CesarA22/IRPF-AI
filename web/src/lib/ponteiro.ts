/** O clique é de um ponteiro: o do teclado não tem contagem, e o da tecnologia assistiva diz o tipo vazio. */
export function dePonteiro(clique: MouseEvent): boolean {
  return clique.detail !== 0 && (clique as PointerEvent).pointerType !== "";
}

/**
 * Acha o gesto de cada clique, entre os ponteiros que já soltaram. Cada soltura vale um.
 *
 * O clique do dedo demora um instante, e outro ponteiro pode soltar nele: se o `pointerId` do clique é de quem
 * soltou, é dele. Se não, é do último, porque nem todo navegador o diz certo. No WebKit, o clique do toque diz ser
 * do mouse, e nos navegadores de antes de 2024 nenhum diz de quem é.
 */
export class Solturas<Gesto> {
  /** O gesto do último que soltou, mesmo que já tenha dado o clique. */
  ultimo: Gesto | undefined;
  private readonly semClique = new Map<number, Gesto>();

  guardar(pointerId: number, gesto: Gesto): void {
    this.ultimo = gesto;
    // Quem já estava aqui volta para o fim da ordem.
    this.semClique.delete(pointerId);
    this.semClique.set(pointerId, gesto);
  }

  /** `undefined`: ninguém soltou. */
  tirar(clique: MouseEvent): Gesto | undefined {
    const { pointerId, pointerType } = clique as PointerEvent;
    const ids = [...this.semClique.keys()];
    const dono = pointerType !== "mouse" && ids.includes(pointerId) ? pointerId : ids.at(-1);
    if (dono === undefined) return undefined;
    const gesto = this.semClique.get(dono);
    this.semClique.delete(dono);
    return gesto;
  }
}
