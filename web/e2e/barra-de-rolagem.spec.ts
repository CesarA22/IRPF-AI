import { expect, test } from "@playwright/test";
import { entrar, semPrazoNosAvisos } from "./apoio.ts";

// O navegador dos testes esconde a barra de rolagem. Esta é a do Windows, que ocupa espaço.
test.use({
  launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] },
  viewport: { width: 1366, height: 420 },
});

test("a barra de rolagem aparece nos avisos das conversas excluídas, e nenhum botão anda para o lado", async ({
  page,
}) => {
  await semPrazoNosAvisos(page);
  await entrar(page);
  const medidas = [];
  for (const nome of ["Tipos de ativo por contribuinte", "Cálculo do imposto devido"]) {
    await page.getByRole("link", { name: nome }).hover();
    await page.getByRole("button", { name: `Opções de ${nome}` }).click();
    await page.getByRole("menuitem", { name: "Excluir" }).click();
    await page.getByRole("button", { name: "Excluir conversa" }).click();
    const aviso = page.getByRole("group", { name: nome });
    await expect(aviso).toBeVisible();
    medidas.push(
      await aviso.evaluate((no) => {
        const pilha = no.parentElement!.parentElement!;
        const [doAviso, doBotao] = [no, no.querySelector("button")!].map((x) => x.getBoundingClientRect());
        return {
          barra: pilha.offsetWidth - pilha.clientWidth,
          deitada: pilha.offsetHeight - pilha.clientHeight,
          folga: pilha.getBoundingClientRect().left + pilha.clientWidth - doAviso!.right,
          lugar: [doAviso!.left, doAviso!.right, doBotao!.left, doBotao!.right],
        };
      }),
    );
  }
  const [sem, com] = medidas;
  expect(sem!.barra).toBe(0);
  expect(com!.barra).toBeGreaterThan(0);
  expect(com!.lugar).toEqual(sem!.lugar);
  // Ela não cobre o aviso nem traz outra, na horizontal.
  expect(com!.folga).toBeGreaterThanOrEqual(0);
  expect(com!.deitada).toBe(0);
});
