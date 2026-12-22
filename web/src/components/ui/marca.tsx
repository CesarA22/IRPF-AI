/** Marca do produto: três nós ligados (o grafo) sobre o azul de marca. */
export function Marca() {
  return (
    <span className="inline-flex items-center gap-2">
      <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden focusable="false">
        <rect width="20" height="20" rx="5" className="fill-brand" />
        <path
          d="M10 6.4 6.1 13.4h7.8L10 6.4Z"
          className="stroke-on-brand"
          strokeWidth="1.2"
          strokeLinejoin="round"
          fill="none"
        />
        <circle cx="10" cy="6.4" r="1.7" className="fill-on-brand" />
        <circle cx="6.1" cy="13.4" r="1.7" className="fill-on-brand" />
        <circle cx="13.9" cy="13.4" r="1.7" className="fill-on-brand" />
      </svg>
      <span className="text-base font-semibold tracking-tight text-fg-strong">IRPF AI</span>
    </span>
  );
}
