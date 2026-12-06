// Comparador visual antes/depois (D18) e reuso zero-copy de saída como entrada na Bancada
// (?upload=<uuid>).
import { PREVIEW_JPEG, THUMBNAIL_JPEG } from "../fixtures/files";
import { BancadaPage } from "../pages/BancadaPage";
import { ExecucaoPage } from "../pages/ExecucaoPage";
import { expectNoWcagViolations } from "../support/axe";
import type { SeededOutput } from "../support/fakeApi";
import { expect, test } from "../support/test";

const COMPARABLE_PHOTO: SeededOutput = {
  name: "foto.png",
  body: Buffer.from("png-processado"),
  preview: { name: "foto.jpg", body: PREVIEW_JPEG, contentType: "image/jpeg" },
  sourcePreview: { name: "foto-antes.jpg", body: THUMBNAIL_JPEG, contentType: "image/jpeg" },
};

const SINGLE_PHOTO: SeededOutput = {
  name: "sem-antes.png",
  body: Buffer.from("png-sem-source-preview"),
  preview: { name: "sem-antes.jpg", body: PREVIEW_JPEG, contentType: "image/jpeg" },
};

test("comparador antes/depois: alterna modos, decodifica as duas imagens e passa no axe @fake-api", async ({
  page,
  fakeApi,
}) => {
  const execucao = new ExecucaoPage(page);
  await execucao.open(
    fakeApi.seedRun({ status: "succeeded", recipe_id: "image-forge" }, [COMPARABLE_PHOTO]),
  );

  const beforeImg = page.getByRole("img", { name: "Original de foto.png" });
  const afterImg = page.getByRole("img", { name: "Processado de foto.png" });
  await expect(beforeImg).toBeVisible();
  await expect(afterImg).toBeVisible();
  await expect
    .poll(() => beforeImg.evaluate((element: HTMLImageElement) => element.naturalWidth))
    .toBeGreaterThan(0);
  await expect
    .poll(() => afterImg.evaluate((element: HTMLImageElement) => element.naturalWidth))
    .toBeGreaterThan(0);

  // Nem preview nem source_preview viram links de download.
  await expect(page.getByRole("link", { name: /^Baixar / })).toHaveCount(1);
  await expect(page.getByRole("link", { name: /foto-antes\.jpg/ })).toHaveCount(0);

  const slider = page.getByRole("slider", {
    name: "Divisória entre antes e depois de foto.png",
  });
  await expect(slider).toHaveAttribute("aria-valuenow", "50");
  await expectNoWcagViolations(page, "before-after-split");

  // Alterna para Lado a lado e volta para Divisória.
  await page.getByRole("button", { name: "Lado a lado", exact: true }).click();
  await expect(slider).toHaveCount(0);
  await expect(page.getByRole("img", { name: "Original de foto.png" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Processado de foto.png" })).toBeVisible();
  await expectNoWcagViolations(page, "before-after-side-by-side");

  await page.getByRole("button", { name: "Divisória", exact: true }).click();
  await expect(slider).toBeVisible();
});

test("comparador antes/depois: opera a divisória pelo teclado @keyboard @fake-api", async ({
  page,
  fakeApi,
}) => {
  const execucao = new ExecucaoPage(page);
  await execucao.open(
    fakeApi.seedRun({ status: "succeeded", recipe_id: "image-forge" }, [COMPARABLE_PHOTO]),
  );

  const slider = page.getByRole("slider", {
    name: "Divisória entre antes e depois de foto.png",
  });
  await slider.focus();
  await expect(slider).toBeFocused();
  await expect(slider).toHaveAttribute("aria-valuenow", "50");

  await page.keyboard.press("ArrowRight");
  await expect(slider).toHaveAttribute("aria-valuenow", "55");

  await page.keyboard.press("Shift+ArrowLeft");
  await expect(slider).toHaveAttribute("aria-valuenow", "54");

  await page.keyboard.press("Home");
  await expect(slider).toHaveAttribute("aria-valuenow", "0");

  await page.keyboard.press("End");
  await expect(slider).toHaveAttribute("aria-valuenow", "100");
});

test("execução sem source_preview cai no preview simples sem imagem quebrada @fake-api", async ({
  page,
  fakeApi,
}) => {
  const execucao = new ExecucaoPage(page);
  await execucao.open(
    fakeApi.seedRun({ status: "succeeded", recipe_id: "image-forge" }, [SINGLE_PHOTO]),
  );

  const image = page.getByRole("img", { name: "Pré-visualização de sem-antes.png" });
  await expect(image).toBeVisible();
  await expect
    .poll(() => image.evaluate((element: HTMLImageElement) => element.naturalWidth))
    .toBeGreaterThan(0);
  await expect(page.getByRole("slider")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Lado a lado" })).toHaveCount(0);
});

test("reuso de saída abre Bancada com ?upload=<id> pronto e executa sem reenviar bytes @fake-api", async ({
  page,
  fakeApi,
}) => {
  let uploadPutCount = 0;
  page.on("request", (request) => {
    if (request.method() === "PUT" && /\/api\/v1\/uploads\/[^/]+\/content$/.test(request.url())) {
      uploadPutCount += 1;
    }
  });

  const execucao = new ExecucaoPage(page);
  await execucao.open(
    fakeApi.seedRun({ status: "succeeded", recipe_id: "image-forge" }, [COMPARABLE_PHOTO]),
  );

  await page.getByRole("button", { name: "Usar em outra receita…" }).click();
  await page.getByRole("menuitem", { name: "Downloads Detox" }).click();

  await expect(page).toHaveURL(/\/bancada\/downloads-detox\?upload=[0-9a-f-]+$/);
  const bancada = new BancadaPage(page);
  await expect(bancada.entry("foto.png").getByText("Enviado", { exact: true })).toBeVisible();
  expect(uploadPutCount).toBe(0);
  await expectNoWcagViolations(page, "reuse-workbench");

  await bancada.runButton().click();
  await expect(page).toHaveURL(/\/execucoes\/[0-9a-f-]+$/);
  await execucao.waitForStatus("Concluída");
  expect(fakeApi.createdRuns).toHaveLength(1);
  expect(fakeApi.createdRuns[0]?.recipe_id).toBe("downloads-detox");
});

test("?upload=<id> inexistente mostra aviso claro e mantém a Bancada utilizável @fake-api", async ({
  page,
}) => {
  await page.goto("/bancada/downloads-detox?upload=00000000-0000-4000-8000-000000000404");

  await expect(page.getByRole("alert")).toContainText(
    "Este arquivo reutilizado não está mais disponível ou já expirou",
  );
  await expect(page.getByLabel("Escolher arquivos")).toBeEnabled();
});
