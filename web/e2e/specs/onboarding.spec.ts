// Onboarding pós-abertura (PR 2): QuickStartStrip na Oficina e "Testar exemplo" -> aviso
// contextual de amostra na Bancada, em PT-BR/EN, claro/escuro, desktop e mobile 390×844 (WCAG 2.2 AA).
import { BancadaPage } from "../pages/BancadaPage";
import { expectNoWcagViolations } from "../support/axe";
import { expectFitsDeviceWidth } from "../support/reflow";
import { expect, test, THEMES, useTheme } from "../support/test";

const MOBILE_390 = { width: 390, height: 844 } as const;
const DISMISSED_STORAGE_KEY = "gs-onboarding-dismissed";

for (const theme of THEMES) {
  test(`QuickStartStrip (${theme}): visível na 1ª visita em PT-BR e EN, sem violações axe, e permanece oculta após recarregar @fake-api`, async ({
    page,
  }, testInfo) => {
    await useTheme(page, theme);
    if (testInfo.project.name === "mobile") {
      await page.setViewportSize(MOBILE_390);
    }

    await page.goto("/");
    const ptHeading = page.getByRole("heading", { level: 2, name: "Como começar em 3 passos" });
    await expect(ptHeading).toBeVisible();
    await expect(page.getByRole("button", { name: "Ocultar guia", exact: true })).toBeVisible();
    await expectFitsDeviceWidth(page, `quickstart-pt-${theme}-${testInfo.project.name}`);
    await expectNoWcagViolations(page, `quickstart-pt-${theme}-${testInfo.project.name}`);

    await page.getByRole("button", { name: "EN — English", exact: true }).click();
    const enHeading = page.getByRole("heading", { level: 2, name: "Get started in 3 steps" });
    await expect(enHeading).toBeVisible();
    const dismissButton = page.getByRole("button", { name: "Dismiss guide", exact: true });
    await expect(dismissButton).toBeVisible();
    await expectFitsDeviceWidth(page, `quickstart-en-${theme}-${testInfo.project.name}`);
    await expectNoWcagViolations(page, `quickstart-en-${theme}-${testInfo.project.name}`);

    await dismissButton.click();
    await expect(enHeading).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 2, name: "Recipes" })).toBeFocused();
    expect(
      await page.evaluate((key) => window.localStorage.getItem(key), DISMISSED_STORAGE_KEY),
    ).toBe("1");

    await page.reload();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(enHeading).toHaveCount(0);
    await expect(ptHeading).toHaveCount(0);
  });

  test(`Testar exemplo no cartão (${theme}): abre Bancada com amostra e aviso contextual dispensável @fake-api`, async ({
    page,
  }, testInfo) => {
    await useTheme(page, theme);
    if (testInfo.project.name === "mobile") {
      await page.setViewportSize(MOBILE_390);
    }

    await page.goto("/");
    await page.getByRole("link", { name: "Testar exemplo de Media Mill" }).click();

    await expect(page).toHaveURL(/\/bancada\/media-mill$/);
    const bancada = new BancadaPage(page);
    await expect(
      bancada.entry("exemplo-clipe.webm").getByText("Enviado", { exact: true }),
    ).toHaveCount(1);

    const statusNotice = page
      .getByRole("region", { name: /^(Parâmetros|Parameters)$/ })
      .getByRole("status");
    await expect(statusNotice).toContainText(
      "Arquivo de exemplo carregado. Escolha um ajuste pronto abaixo (opcional) ou ajuste os parâmetros e clique em Executar.",
    );
    await expectFitsDeviceWidth(page, `sample-guide-pt-${theme}-${testInfo.project.name}`);
    await expectNoWcagViolations(page, `sample-guide-pt-${theme}-${testInfo.project.name}`);

    await page.getByRole("button", { name: "EN — English", exact: true }).click();
    await expect(statusNotice).toContainText(
      "Sample file loaded. Pick a quick preset below (optional) or adjust the parameters and click Run.",
    );
    await expectNoWcagViolations(page, `sample-guide-en-${theme}-${testInfo.project.name}`);

    await statusNotice.getByRole("button", { name: "Dismiss notice", exact: true }).click();
    await expect(statusNotice).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 2, name: "Parameters" })).toBeFocused();
  });
}

test("Testar exemplo em receita sem ajustes prontos: exibe aviso sem menção a presets e oculta ao clicar em Ocultar aviso @fake-api", async ({
  page,
}, testInfo) => {
  if (testInfo.project.name === "mobile") {
    await page.setViewportSize(MOBILE_390);
  }

  await page.goto("/");
  await page.getByRole("link", { name: "Testar exemplo de CSV Janitor" }).click();

  await expect(page).toHaveURL(/\/bancada\/csv-janitor$/);
  const bancada = new BancadaPage(page);
  await expect(
    bancada.entry("exemplo-clientes.csv").getByText("Enviado", { exact: true }),
  ).toHaveCount(1);

  const statusNotice = page
    .getByRole("region", { name: /^(Parâmetros|Parameters)$/ })
    .getByRole("status");
  await expect(statusNotice).toContainText(
    "Arquivo de exemplo carregado. Revise os parâmetros abaixo e clique em Executar.",
  );
  await expectNoWcagViolations(page, `sample-guide-no-presets-${testInfo.project.name}`);

  await statusNotice.getByRole("button", { name: "Ocultar aviso", exact: true }).click();
  await expect(statusNotice).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 2, name: "Parâmetros" })).toBeFocused();
});
