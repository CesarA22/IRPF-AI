import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { curva, duracao } from "@/lib/motion";

const css = readFileSync(path.join(import.meta.dirname, "theme.css"), "utf8");

type Cor = { l: number; c: number; h: number };

const cores = new Map<string, Cor>();
for (const [, nome, l, c, h] of css.matchAll(/--color-([a-z-]+):\s*oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)/g)) {
  cores.set(nome!, { l: Number(l), c: Number(c), h: Number(h) });
}

/** OKLCH -> sRGB linear (matrizes do OKLab, Björn Ottosson). */
function srgbLinear({ l, c, h }: Cor): [number, number, number] {
  const a = c * Math.cos((h * Math.PI) / 180);
  const b = c * Math.sin((h * Math.PI) / 180);
  const l3 = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m3 = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s3 = (l - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [
    4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3,
    -1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3,
    -0.0041960863 * l3 - 0.7034186147 * m3 + 1.707614701 * s3,
  ];
}

function luminancia(nome: string): number {
  const cor = cores.get(nome);
  if (!cor) throw new Error(`token --color-${nome} não existe em theme.css`);
  const [r, g, b] = srgbLinear(cor).map((canal) => Math.min(Math.max(canal, 0), 1)) as [
    number,
    number,
    number,
  ];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Razão de contraste da WCAG 2.x entre dois tokens. */
function contraste(a: string, b: string): number {
  const [clara, escura] = [luminancia(a), luminancia(b)].sort((x, y) => y - x) as [number, number];
  return (clara + 0.05) / (escura + 0.05);
}

const SUPERFICIES = ["sunken", "canvas", "raised", "overlay"];

/** Texto sobre fundo, como o app usa. Todos precisam de 4,5:1 (AA para texto normal). */
const PARES_DE_TEXTO: [string, string][] = [
  ...SUPERFICIES.flatMap((fundo) =>
    ["fg-strong", "fg", "fg-muted", "fg-subtle"].map((texto): [string, string] => [texto, fundo]),
  ),
  ["fg", "hover"],
  ["fg-muted", "hover"], // selo neutro, linha sob o ponteiro
  ["fg-strong", "active"], // conversa aberta na lista
  ["fg", "active"],
  ["on-brand", "brand"],
  ["on-brand", "brand-hover"],
  ["on-brand", "brand-active"],
  ["on-brand", "danger-solid"],
  ["accent", "canvas"],
  ["accent", "sunken"],
  ["accent", "raised"],
  ["accent", "accent-bg"], // marcador de fonte
  ["accent-strong", "accent-bg"],
  ["accent-strong", "accent-line"], // marcador sob o ponteiro
  ["canvas", "accent"], // marcador da fonte em foco
  ["success", "canvas"],
  ["success", "success-bg"],
  ["warning", "canvas"],
  ["warning", "warning-bg"], // selo "proposto"
  ["danger", "canvas"],
  ["danger", "sunken"],
  ["danger", "raised"],
  ["danger", "overlay"], // erro dentro do diálogo
  ["danger", "danger-bg"],
];

/** Limite de controle, anel de foco e os vidros do símbolo: 3:1 (WCAG 1.4.11). */
const PARES_NAO_TEXTUAIS: [string, string][] = [
  ...["sunken", "canvas", "raised"].flatMap((fundo): [string, string][] => [
    ["line-strong", fundo],
    ["focus", fundo],
  ]),
  ...["sunken", "canvas"].flatMap((fundo) =>
    ["brand-hover", "accent", "accent-strong"].map((vidro): [string, string] => [vidro, fundo]),
  ),
];

describe("paleta", () => {
  it("declara todas as cores em OKLCH", () => {
    const declaradas = [...css.matchAll(/--color-[a-z-]+:\s*([^;]+);/g)].map(([, valor]) => valor!);
    expect(declaradas.length).toBeGreaterThan(30);
    for (const valor of declaradas) expect(valor).toMatch(/^oklch\(/);
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i);
  });

  it("cabe no sRGB, sem corte de gama", () => {
    for (const [nome, cor] of cores) {
      for (const canal of srgbLinear(cor)) {
        expect(canal, `--color-${nome}`).toBeGreaterThanOrEqual(-0.001);
        expect(canal, `--color-${nome}`).toBeLessThanOrEqual(1.001);
      }
    }
  });

  it.each(PARES_DE_TEXTO)("%s sobre %s tem contraste AA (4,5:1)", (texto, fundo) => {
    expect(contraste(texto, fundo)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(PARES_NAO_TEXTUAIS)("%s sobre %s tem 3:1", (linha, fundo) => {
    expect(contraste(linha, fundo)).toBeGreaterThanOrEqual(3);
  });

  it("deixa fg-disabled abaixo de AA de propósito: só para controle desabilitado", () => {
    expect(contraste("fg-disabled", "canvas")).toBeLessThan(4.5);
    expect(contraste("fg-disabled", "canvas")).toBeGreaterThanOrEqual(3);
  });

  it("mantém os cinzas azulados: mesmo matiz, croma baixo", () => {
    for (const nome of [...SUPERFICIES, "hover", "active", "line", "fg", "fg-muted", "fg-subtle"]) {
      const cor = cores.get(nome)!;
      expect(cor.h, nome).toBe(258);
      expect(cor.c, nome).toBeGreaterThan(0);
      expect(cor.c, nome).toBeLessThanOrEqual(0.03);
    }
  });
});

describe("movimento", () => {
  const ms = (segundos: number) => `${Math.round(segundos * 1000)}ms`;
  const bezier = (pontos: readonly number[]) => `cubic-bezier(${pontos.join(", ")})`;

  it("usa as mesmas curvas no CSS e no Motion", () => {
    expect(css).toContain(`--ease-standard: ${bezier(curva.padrao)};`);
    expect(css).toContain(`--ease-exit: ${bezier(curva.saida)};`);
    expect(css).toContain(`--default-transition-duration: ${ms(duracao.rapida)};`);
  });

  it("só anima com as três durações do sistema (150, 200 e 250 ms)", () => {
    const permitidas = new Set(Object.values(duracao).map(ms));
    const animacoes = [...css.matchAll(/--animate-([a-z-]+):\s*[a-z-]+ ([\d.]+m?s)/g)];
    expect(animacoes.length).toBeGreaterThan(5);
    for (const [, nome, tempo] of animacoes) {
      if (nome === "pulse-soft") continue; // laço do esqueleto, não é transição
      expect(permitidas, `--animate-${nome}`).toContain(tempo);
    }
  });
});
