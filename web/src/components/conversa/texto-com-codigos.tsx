import { textoLegivel } from "@/lib/chat/cpf";

/** Código do grafo no meio do texto: `TI-IMOVEL`, `CT-001`, `V03`. */
const CODIGO = /([A-Z]{1,4}(?:-[A-Z0-9]+)+|\bV\d{2}\b)/;

/**
 * Texto com os códigos em mono e sem quebra no meio: o navegador quebraria `CT-001` depois do
 * hífen. O texto não muda (copiar e colar devolve o código igual), a não ser o pseudônimo de CPF,
 * que aparece como `[CPF]`.
 */
export function TextoComCodigos({ texto }: { texto: string }) {
  return textoLegivel(texto)
    .split(CODIGO)
    .map((parte, i) =>
      i % 2 === 1 ? (
        <span key={i} className="font-mono text-[0.92em] whitespace-nowrap">
          {parte}
        </span>
      ) : (
        parte
      ),
    );
}
