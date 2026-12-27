"use client";

import { AlertDialog } from "radix-ui";
import { useId, useRef, useState } from "react";
import { Botao } from "@/components/ui/botao";
import type { ConversaResumo } from "@/lib/api/tipos";
import { tituloLegivel } from "@/lib/chat/cpf";
import { useSaidas } from "@/lib/chat/provedor";
import { useSoGestoInteiro } from "@/lib/gesto-inteiro";
import { useAnunciar } from "./anuncios";
import { focarNoAviso } from "./aviso-de-saida";
import { focarNaLista } from "./linhas";

const FALHOU = "Não foi possível confirmar a exclusão. Tente de novo.";
const NO_TOQUE = "pointer-coarse:h-10";

/**
 * Confirma a exclusão e só fecha com a resposta da API. O foco começa em "Voltar".
 *
 * É um só para a página, e não um por barra: a barra que abriu a pergunta pode sair com a janela que muda de
 * largura, e a resposta ainda precisa de onde aparecer.
 */
export function ConfirmarExclusao({ conversa }: { conversa: ConversaResumo }) {
  const saidas = useSaidas();
  const anunciar = useAnunciar();
  const idDaFalha = useId();
  const soGestoInteiro = useSoGestoInteiro();
  const [aberto, setAberto] = useState(true);
  const [fase, setFase] = useState<"pergunta" | "excluindo" | "falhou">("pergunta");
  /**
   * A pessoa já respondeu, e só a falha volta a perguntar. O diálogo continua na página, com o foco, enquanto
   * a animação de saída corre: uma tecla ou um toque a mais não é outra resposta.
   */
  const respondida = useRef(false);
  const desfecho = useRef({ excluida: false, peloTeclado: false });
  const excluindo = fase === "excluindo";

  function desistir() {
    if (respondida.current) return;
    respondida.current = true;
    setAberto(false);
  }

  async function excluir(peloTeclado: boolean) {
    if (respondida.current) return;
    respondida.current = true;
    setFase("excluindo");
    const resultado = await saidas.excluir(conversa);
    if (resultado === "nada") return;
    if (resultado === "naoSaiu") {
      respondida.current = false;
      setFase("falhou");
      return anunciar(FALHOU);
    }
    desfecho.current = { excluida: true, peloTeclado };
    setAberto(false);
  }

  function aoSair() {
    const { excluida, peloTeclado } = desfecho.current;
    if (!excluida) return focarNaLista(conversa.id, "button");
    if (peloTeclado && focarNoAviso(conversa.id)) return;
    focarNaLista(null);
    anunciar(`Conversa excluída. Dá para desfazer no fim da lista. ${tituloLegivel(conversa.titulo)}`);
  }

  return (
    <AlertDialog.Root open={aberto} onOpenChange={desistir}>
      <AlertDialog.Portal>
        {/* Acima da gaveta do celular, de onde ele também abre. */}
        <AlertDialog.Overlay
          {...soGestoInteiro}
          data-confirmacao
          className="fixed inset-0 z-50 grid grid-cols-[minmax(0,1fr)] place-items-center overflow-y-auto bg-scrim p-4 data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in"
        >
          <AlertDialog.Content
            onCloseAutoFocus={aoSair}
            className="flex w-full max-w-dialogo flex-col gap-4 rounded-lg bg-overlay p-5 shadow-overlay outline-none data-[state=closed]:animate-fade-out data-[state=open]:animate-pop-in"
          >
            <div className="flex flex-col gap-1.5">
              <AlertDialog.Title className="text-lg font-semibold text-fg-strong">
                Excluir a conversa?
              </AlertDialog.Title>
              <AlertDialog.Description className="text-sm wrap-anywhere text-fg-muted">
                “{tituloLegivel(conversa.titulo)}” sai da lista
                {conversa.compartilhada ? ", e o link público dela deixa de abrir" : ""}. Dá para desfazer
                logo em seguida; depois, não.
              </AlertDialog.Description>
            </div>
            {fase === "falhou" ? (
              <p id={idDaFalha} className="text-sm text-danger">
                {FALHOU}
              </p>
            ) : null}
            <div className="flex justify-end gap-2">
              <AlertDialog.Cancel asChild>
                <Botao className={NO_TOQUE} disabled={excluindo}>
                  Voltar
                </Botao>
              </AlertDialog.Cancel>
              <Botao
                variante="perigo"
                className={NO_TOQUE}
                aria-busy={excluindo}
                aria-describedby={fase === "falhou" ? idDaFalha : undefined}
                onClick={({ detail }) => void excluir(detail === 0)}
              >
                {excluindo ? "Excluindo…" : "Excluir conversa"}
              </Botao>
            </div>
          </AlertDialog.Content>
        </AlertDialog.Overlay>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
