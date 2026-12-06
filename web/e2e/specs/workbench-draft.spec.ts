// Rascunho pós-401 da Bancada (#442, F2): 401 ao Executar guarda parâmetros em sessionStorage
// (sem nomes nem ids de upload), e a volta do login os restaura com o aviso de origem.
import { CSV_FILES } from "../fixtures/files";
import { BancadaPage } from "../pages/BancadaPage";
import { expectNoWcagViolations } from "../support/axe";
import { expect, test, THEMES, useTheme } from "../support/test";

test.use({ auth: "none" });

for (const theme of THEMES) {
  test(`401 ao Executar guarda o rascunho e a volta do login o restaura, tema ${theme} @fake-api`, async ({
    page,
    context,
    fakeApi,
  }) => {
    await useTheme(page, theme);
    await fakeApi.signIn();
    const bancada = new BancadaPage(page);
    await bancada.open("csv-janitor");
    const [csv] = CSV_FILES;
    await bancada.addFiles([csv]);
    await bancada.choose("Delimitador dos arquivos de saída", "Ponto e vírgula (;)");
    await bancada.fill("Colunas sem espaços nas pontas", "email");

    // Sessão expira antes do Executar: o POST /runs recebe 401 AUTHENTICATION_REQUIRED.
    await context.clearCookies();
    await bancada.runButton().click();

    const prompt = page.getByRole("region", { name: "Entre para continuar" });
    await expect(prompt).toBeVisible();
    const rawDraft = await page.evaluate(() => sessionStorage.getItem("gs-rascunho:csv-janitor"));
    expect(rawDraft).not.toBeNull();
    expect(rawDraft).not.toContain(csv.name);

    await prompt.getByRole("link", { name: "Entrar com Google" }).click();

    await expect(page).toHaveURL(/\/bancada\/csv-janitor$/);
    await expect(
      page.getByText("Seus ajustes voltaram. Os arquivos precisam ser enviados de novo."),
    ).toBeVisible();
    await expect(page.getByLabel("Delimitador dos arquivos de saída")).toHaveValue(";");
    await expect(page.getByLabel("Colunas sem espaços nas pontas", { exact: true })).toHaveValue(
      "email",
    );
    expect(await page.evaluate(() => sessionStorage.getItem("gs-rascunho:csv-janitor"))).toBeNull();
    await expectNoWcagViolations(page, `workbench-draft-${theme}`);
  });
}
