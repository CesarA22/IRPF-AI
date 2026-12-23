import { vi } from "vitest";
import type { Conversador } from "@/lib/chat/conversador";

/**
 * O `vi.waitFor` com mais folga. Um turno inteiro passa por rede simulada, temporizadores e
 * cache; em máquina carregada, o segundo que o `vi.waitFor` dá por padrão não basta.
 */
export const aguardar: typeof vi.waitFor = (verificar, opcoes) =>
  vi.waitFor(verificar, typeof opcoes === "number" ? opcoes : { timeout: 4000, ...opcoes });

/**
 * Espera o turno entrar em verificação (na tentativa dada, se dada). É uma fase de passagem, e a
 * espera resolve no próprio aviso: a sondagem do `vi.waitFor` pode olhar depois de ela já ter
 * passado, e o teste falharia só em máquina carregada.
 */
export function verificando(conversador: Conversador, turnoId: string, tentativa?: number): Promise<void> {
  const chegou = () => {
    const turno = conversador.turno(turnoId);
    return turno?.fase === "verificando" && (tentativa === undefined || turno.tentativa === tentativa);
  };
  return new Promise((resolver) => {
    if (chegou()) return resolver();
    const largar = conversador.assinar(() => {
      if (!chegou()) return;
      largar();
      resolver();
    });
  });
}
