import { cx } from "@/lib/cx";

/**
 * O símbolo do produto: meia rosácea, a bandeira de vitral em leque sobre a porta, que também é um sol
 * nascendo. A caixa do desenho não tem sobra: embaixo dela está a base, que assenta na linha do texto.
 *
 * Cinco vidros entre os raios 4,3 e 10,6, com 8° entre eles, o meio disco e a base. O favicon
 * (`src/app/icon.svg`) tem o mesmo desenho em uma cor só; o teste confere que os dois não se afastam.
 */
const VIDROS = [
  ["fill-brand-hover", "M0 10.6A10.6 10.6 0 0 1 1.38 5.36L6.86 8.48A4.3 4.3 0 0 0 6.3 10.6Z"],
  ["fill-accent", "M2.2 4.13A10.6 10.6 0 0 1 6.49 0.83L8.93 6.64A4.3 4.3 0 0 0 7.19 7.98Z"],
  ["fill-accent-strong", "M7.89 0.35A10.6 10.6 0 0 1 13.31 0.35L11.7 6.44A4.3 4.3 0 0 0 9.5 6.44Z"],
  ["fill-accent", "M14.71 0.83A10.6 10.6 0 0 1 19 4.13L14.01 7.98A4.3 4.3 0 0 0 12.27 6.64Z"],
  ["fill-brand-hover", "M19.82 5.36A10.6 10.6 0 0 1 21.2 10.6L14.9 10.6A4.3 4.3 0 0 0 14.34 8.48Z"],
  ["fill-accent-strong", "M8.2 10.6a2.4 2.4 0 0 1 4.8 0Z"],
] as const;

/**
 * A altura vem de quem usa, perto da altura das maiúsculas do texto ao lado. A largura não dá pixels inteiros,
 * e o navegador recortaria o desenho no pixel de baixo: o recorte fica desligado.
 */
export function Simbolo({ className }: { className: string }) {
  return (
    <svg
      viewBox="0 0 21.2 14.5"
      aria-hidden
      focusable="false"
      className={cx("w-auto shrink-0 overflow-visible", className)}
    >
      {VIDROS.map(([cor, desenho]) => (
        <path key={desenho} d={desenho} className={cor} />
      ))}
      <rect y="12.8" width="21.2" height="1.7" rx="0.85" className="fill-accent" />
    </svg>
  );
}

/** O símbolo ao lado do nome do produto. */
export function Marca() {
  return (
    <span className="inline-flex items-baseline gap-2">
      <Simbolo className="h-3" />
      <span className="text-base font-semibold tracking-tight text-fg-strong">IRPF AI</span>
    </span>
  );
}
