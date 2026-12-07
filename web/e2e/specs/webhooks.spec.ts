// Jornada de Webhooks no Acesso: criar, revelar segredo uma vez, copiar sem vazar,
// enviar ping de teste, inspecionar entregas, pausar/reativar, rotacionar segredo, excluir e
// validar acessibilidade WCAG 2.2 AA em desktop e mobile nos temas claro e escuro.
import { AcessoPage } from "../pages/AcessoPage";
import { expectNoWcagViolations } from "../support/axe";
import { expectFitsDeviceWidth } from "../support/reflow";
import { expect, test, THEMES, useTheme } from "../support/test";

test.use({ auth: "none" });

test("jornada completa de webhook: criar, copiar segredo uma vez, ping de teste, entregas, pausar/reativar, rotacionar e excluir @fake-api", async ({
  page,
  context,
  fakeApi,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const consoleTexts: string[] = [];
  page.on("console", (message) => consoleTexts.push(message.text()));

  await fakeApi.signIn();
  const acesso = new AcessoPage(page);
  await acesso.open();

  const section = acesso.section("Webhooks");
  await expect(section.getByRole("heading", { name: "Nenhum webhook configurado" })).toBeVisible();

  await section.getByRole("button", { name: "Novo webhook" }).click();
  const form = section.getByRole("form", { name: "Novo webhook" });
  await form.getByLabel("URL de destino (HTTPS)").fill("https://hooks.example.com/goblinshift");
  await form.getByRole("button", { name: "Criar webhook" }).click();

  const reveal = page.getByRole("region", {
    name: "Webhook criado: https://hooks.example.com/goblinshift",
  });
  await expect(reveal).toBeVisible();
  const [createdSecret = ""] = fakeApi.issuedWebhookSecrets;
  expect(createdSecret).toMatch(/^whsec_/);
  await expect(reveal.getByLabel("Segredo de assinatura (HMAC)")).toHaveValue(createdSecret);

  await reveal.getByRole("button", { name: "Copiar segredo" }).click();
  await expect(reveal.getByRole("status")).toHaveText("Segredo copiado.");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(createdSecret);

  const canary = createdSecret.slice(createdSecret.indexOf("CANARY-"));
  const stored = await page.evaluate(() =>
    JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage), location.href]),
  );
  expect(stored).not.toContain(canary);
  expect(JSON.stringify(await context.cookies())).not.toContain(canary);
  expect(consoleTexts.join("\n")).not.toContain(canary);

  await reveal.getByRole("button", { name: "Já copiei" }).click();
  await expect(page.getByLabel("Segredo de assinatura (HMAC)")).toHaveCount(0);

  await page.reload();
  const reloadedSection = acesso.section("Webhooks");
  await expect(
    reloadedSection.getByText("https://hooks.example.com/goblinshift", { exact: true }),
  ).toBeVisible();
  expect(await page.content()).not.toContain(canary);

  // Enviar ping de teste e ver última entrega + painel de entregas
  await reloadedSection
    .getByRole("button", {
      name: "Enviar teste para o webhook https://hooks.example.com/goblinshift",
    })
    .click();
  await expect(reloadedSection.getByText("HTTP 200").first()).toBeVisible();
  await expect(reloadedSection.getByText("48 ms").first()).toBeVisible();

  await reloadedSection
    .getByRole("button", { name: "Entregas do webhook https://hooks.example.com/goblinshift" })
    .click();
  const deliveries = reloadedSection.getByRole("list", {
    name: "Entregas de https://hooks.example.com/goblinshift",
  });
  await expect(deliveries).toBeVisible();
  await expect(deliveries.getByText("webhook.test")).toBeVisible();
  await expect(deliveries.getByText("Tentativa 1/5")).toBeVisible();

  // Pausar e reativar
  await reloadedSection
    .getByRole("button", { name: "Pausar o webhook https://hooks.example.com/goblinshift" })
    .click();
  await expect(reloadedSection.getByText("Pausado", { exact: true })).toBeVisible();
  await reloadedSection
    .getByRole("button", { name: "Reativar o webhook https://hooks.example.com/goblinshift" })
    .click();
  await expect(reloadedSection.getByText("Ativo", { exact: true })).toBeVisible();

  // Rotacionar segredo
  await reloadedSection
    .getByRole("button", {
      name: "Rotacionar segredo do webhook https://hooks.example.com/goblinshift",
    })
    .click();
  const rotateDialog = page.getByRole("dialog", {
    name: "Rotacionar o segredo de https://hooks.example.com/goblinshift?",
  });
  await rotateDialog.getByRole("button", { name: "Rotacionar segredo" }).click();

  const rotatedReveal = page.getByRole("region", {
    name: "Segredo rotacionado: https://hooks.example.com/goblinshift",
  });
  await expect(rotatedReveal).toBeVisible();
  const rotatedSecret = fakeApi.issuedWebhookSecrets[1] ?? "";
  expect(rotatedSecret).not.toBe(createdSecret);
  await expect(rotatedReveal.getByLabel("Segredo de assinatura (HMAC)")).toHaveValue(rotatedSecret);
  await rotatedReveal.getByRole("button", { name: "Já copiei" }).click();

  // Excluir endpoint
  await reloadedSection
    .getByRole("button", { name: "Excluir o webhook https://hooks.example.com/goblinshift" })
    .click();
  const deleteDialog = page.getByRole("dialog", {
    name: "Excluir o webhook https://hooks.example.com/goblinshift?",
  });
  await deleteDialog.getByRole("button", { name: "Excluir webhook" }).click();
  await expect(
    reloadedSection.getByRole("heading", { name: "Nenhum webhook configurado" }),
  ).toBeVisible();
});

for (const theme of THEMES) {
  test(`webhooks e entregas no desktop passam no axe em tema ${theme} @fake-api`, async ({
    page,
    fakeApi,
  }) => {
    await useTheme(page, theme);
    await fakeApi.signIn();
    const acesso = new AcessoPage(page);
    await acesso.open();

    const section = acesso.section("Webhooks");
    await section.getByRole("button", { name: "Novo webhook" }).click();
    const form = section.getByRole("form", { name: "Novo webhook" });
    await form.getByLabel("URL de destino (HTTPS)").fill("https://hooks.example.com/a11y");
    await form.getByRole("button", { name: "Criar webhook" }).click();
    await page
      .getByRole("region", { name: "Webhook criado: https://hooks.example.com/a11y" })
      .getByRole("button", { name: "Já copiei" })
      .click();
    await section
      .getByRole("button", { name: "Enviar teste para o webhook https://hooks.example.com/a11y" })
      .click();
    await section
      .getByRole("button", { name: "Entregas do webhook https://hooks.example.com/a11y" })
      .click();
    await expect(
      section.getByRole("list", { name: "Entregas de https://hooks.example.com/a11y" }),
    ).toBeVisible();

    await expectNoWcagViolations(page, `webhooks-desktop-${theme}`);
  });

  test(`webhooks no mobile 390x844 sem overflow horizontal e axe limpo em tema ${theme} @mobile @fake-api`, async ({
    page,
    fakeApi,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await useTheme(page, theme);
    await fakeApi.signIn();
    const acesso = new AcessoPage(page);
    await acesso.open();

    const section = acesso.section("Webhooks");
    await section.getByRole("button", { name: "Novo webhook" }).click();
    const form = section.getByRole("form", { name: "Novo webhook" });
    await form
      .getByLabel("URL de destino (HTTPS)")
      .fill("https://hooks.example.com/very/long/webhook/endpoint/path/for/mobile");
    await form.getByRole("button", { name: "Criar webhook" }).click();
    await page
      .getByRole("region", {
        name: "Webhook criado: https://hooks.example.com/very/long/webhook/endpoint/path/for/mobile",
      })
      .getByRole("button", { name: "Já copiei" })
      .click();
    await section
      .getByRole("button", {
        name: "Enviar teste para o webhook https://hooks.example.com/very/long/webhook/endpoint/path/for/mobile",
      })
      .click();
    await section
      .getByRole("button", {
        name: "Entregas do webhook https://hooks.example.com/very/long/webhook/endpoint/path/for/mobile",
      })
      .click();

    await expect(
      section.getByRole("list", {
        name: "Entregas de https://hooks.example.com/very/long/webhook/endpoint/path/for/mobile",
      }),
    ).toBeVisible();

    await expectFitsDeviceWidth(page, "overflow horizontal na seção de webhooks a 390px");
    await expectNoWcagViolations(page, `webhooks-mobile-${theme}`);
  });
}
