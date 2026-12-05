// Jornadas com sessão sintética: payload analítico, correlação e falha isolada do transporte.
import type { Page } from "@playwright/test";

import {
  clientTelemetryBatchSchema,
  type ClientTelemetryBatch,
  type ClientTelemetryEvent,
  TELEMETRY_PATH,
} from "../../src/telemetry/contract";
import { CSV_FILES } from "../fixtures/files";
import { BancadaPage } from "../pages/BancadaPage";
import { ExecucaoPage } from "../pages/ExecucaoPage";
import { fulfillProblem } from "../support/fakeAccount";
import type { FakeApi } from "../support/fakeApi";
import { holdRequest } from "../support/held";
import { expect, test } from "../support/test";

test.use({ auth: "none" });

const ALLOWED_FIELDS = new Set([
  "stage",
  "outcome",
  "duration_ms",
  "observation",
  "request_id",
  "run_id",
  "failure_kind",
  "error_code",
]);
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PACKAGE_DOWNLOAD = "Baixar csv-janitor.zip (pacote com todos os arquivos)";

function events(api: FakeApi): ClientTelemetryEvent[] {
  return api.clientTelemetry.flatMap((batch) => batch.events);
}

function assertClosedBatches(batches: readonly ClientTelemetryBatch[], apiKey: string): void {
  for (const batch of batches) {
    expect(Object.keys(batch).sort()).toEqual(["events", "version"]);
    expect(batch.version).toBe(1);
    expect(batch.events.length).toBeGreaterThan(0);
    expect(batch.events.length).toBeLessThanOrEqual(8);
    expect(Buffer.byteLength(JSON.stringify(batch), "utf8")).toBeLessThanOrEqual(4096);
    for (const event of batch.events) {
      expect(Object.keys(event).every((key) => ALLOWED_FIELDS.has(key))).toBe(true);
      expect(Number.isInteger(event.duration_ms)).toBe(true);
      expect(event.duration_ms).toBeGreaterThanOrEqual(0);
      expect(event.duration_ms).toBeLessThanOrEqual(86_400_000);
    }
  }
  const serialized = JSON.stringify(batches);
  for (const privateValue of [
    apiKey,
    CSV_FILES[0].name,
    "ana@example.com",
    "ANALYTICS_PRIVATE_CANARY",
  ]) {
    expect(serialized.includes(privateValue), "nenhum conteúdo privado na telemetria").toBe(false);
  }
}

async function runJourney(page: Page, api: FakeApi): Promise<ExecucaoPage> {
  await api.signIn();
  const workbench = new BancadaPage(page);
  await workbench.open("csv-janitor");
  await workbench.addFiles([CSV_FILES[0]]);
  await workbench.run();
  const execution = new ExecucaoPage(page);
  await execution.waitForStatus("Concluída");
  expect(api.createdRuns).toHaveLength(1);
  return execution;
}

test("envio, processamento e resultado correlacionados; download continua nativo @fake-api", async ({
  page,
  fakeApi,
  apiKey,
}) => {
  const references = {
    upload: new Set<string>(),
    processing: new Set<string>(),
    result: new Set<string>(),
  };
  page.on("response", (response) => {
    const path = new URL(response.url()).pathname;
    const id = response.headers()["x-request-id"];
    if (id === undefined) return;
    if (/\/uploads\/[^/]+\/content$/.test(path)) references.upload.add(id);
    if (/\/runs(?:\/[0-9a-f-]{36})?$/.test(path)) references.processing.add(id);
    if (/\/runs\/[^/]+\/results$/.test(path)) references.result.add(id);
  });
  await runJourney(page, fakeApi);
  const link = page.getByRole("link", { name: PACKAGE_DOWNLOAD, exact: true });
  await expect(link).toHaveAttribute("href", /\/api\/v1\/artifacts\/[^/]+\/download$/);
  expect(await link.getAttribute("download")).toBeNull();
  const [download] = await Promise.all([page.waitForEvent("download"), link.click()]);
  expect(await download.failure()).toBeNull();
  await expect
    .poll(() => events(fakeApi).map((event) => `${event.stage}:${event.outcome}`), {
      timeout: 12_000,
    })
    .toEqual(
      expect.arrayContaining([
        "upload:success",
        "processing:success",
        "result:success",
        "result:download_started",
      ]),
    );
  for (const stage of ["upload", "processing", "result"] as const) {
    const event = events(fakeApi).find(
      (candidate) => candidate.stage === stage && candidate.outcome === "success",
    );
    expect(event?.observation).toBe("complete");
    expect(event?.request_id).toMatch(UUID);
    expect(references[stage].has(event?.request_id ?? "")).toBe(true);
  }
  const started = events(fakeApi).filter((event) => event.outcome === "download_started");
  expect(started).toHaveLength(1);
  expect(started[0]).toMatchObject({ stage: "result", duration_ms: 0, observation: "partial" });
  expect(fakeApi.account.csrfFailures).toEqual([]);
  assertClosedBatches(fakeApi.clientTelemetry, apiKey);
});

test("falha de rede antes do upload não inventa sucesso ou Run @fake-api", async ({
  page,
  fakeApi,
  apiKey,
}) => {
  await fakeApi.signIn();
  await page.route("**/api/v1/uploads", (route) => route.abort("failed"));
  const workbench = new BancadaPage(page);
  await workbench.open("csv-janitor");
  await page.getByLabel("Escolher arquivos").setInputFiles([CSV_FILES[0]]);
  await expect
    .poll(
      () =>
        events(fakeApi).some(
          (event) => event.stage === "upload" && event.outcome === "technical_failure",
        ),
      {
        timeout: 12_000,
      },
    )
    .toBe(true);
  await expect(workbench.runButton()).toBeEnabled();
  await workbench.runButton().click();
  await expect(
    page.getByRole("alert").filter({
      hasText: "Arquivos de entrada: remova ou envie de novo os arquivos que falharam.",
    }),
  ).toBeVisible();
  expect(fakeApi.createdRuns).toHaveLength(0);
  expect(events(fakeApi).some((event) => event.outcome === "success")).toBe(false);
  assertClosedBatches(fakeApi.clientTelemetry, apiKey);
});

test("recusa de regra preserva o código e os arquivos enviados @fake-api", async ({
  page,
  fakeApi,
}) => {
  await fakeApi.signIn();
  await page.route("**/api/v1/runs", async (route) => {
    if (route.request().method() === "POST") {
      await fulfillProblem(route, { status: 429, code: "QUOTA_EXCEEDED" });
    } else await route.fallback();
  });
  const workbench = new BancadaPage(page);
  await workbench.open("csv-janitor");
  await workbench.addFiles([CSV_FILES[0]]);
  await workbench.runButton().click();
  await expect
    .poll(
      () =>
        events(fakeApi).some(
          (event) => event.outcome === "rejected" && event.error_code === "QUOTA_EXCEEDED",
        ),
      {
        timeout: 12_000,
      },
    )
    .toBe(true);
  await expect(workbench.entry(CSV_FILES[0].name)).toContainText("Enviado");
  expect(fakeApi.createdRuns).toHaveLength(0);
});

test("consulta direta interrompida relata somente segmento parcial @fake-api", async ({
  page,
  fakeApi,
}) => {
  await fakeApi.signIn();
  const runId = fakeApi.seedRun({ status: "running" });
  await page.route(`**/api/v1/runs/${runId}`, (route) => route.abort("failed"));
  await new ExecucaoPage(page).open(runId);
  await expect
    .poll(
      () =>
        events(fakeApi).some(
          (event) => event.stage === "processing" && event.outcome === "technical_failure",
        ),
      {
        timeout: 12_000,
      },
    )
    .toBe(true);
  expect(events(fakeApi).filter((event) => event.stage === "processing")).toEqual([
    expect.objectContaining({ observation: "partial", failure_kind: "network" }),
  ]);
  expect(events(fakeApi).find((event) => event.stage === "processing")?.run_id ?? null).toBeNull();
});

test("cancelamento observado é parcial quando a execução foi aberta diretamente @fake-api", async ({
  page,
  fakeApi,
}) => {
  await fakeApi.signIn();
  const runId = fakeApi.seedRun({ status: "queued" });
  const execution = new ExecucaoPage(page);
  await execution.open(runId);
  await page.getByRole("button", { name: "Cancelar execução" }).click();
  await page
    .getByRole("dialog", { name: "Cancelar esta execução?" })
    .getByRole("button", { name: "Cancelar execução" })
    .click();
  await execution.waitForStatus("Cancelada");
  await expect
    .poll(
      () =>
        events(fakeApi).some(
          (event) => event.stage === "processing" && event.outcome === "canceled",
        ),
      {
        timeout: 12_000,
      },
    )
    .toBe(true);
  expect(events(fakeApi).find((event) => event.outcome === "canceled")).toMatchObject({
    run_id: runId,
    observation: "partial",
  });
});

for (const failure of ["503", "429", "network"] as const) {
  test(`analítica ${failure} não bloqueia envio, execução ou resultado @fake-api`, async ({
    page,
    fakeApi,
    apiKey,
  }) => {
    const attempts: ClientTelemetryBatch[] = [];
    await page.route(`**${TELEMETRY_PATH}`, async (route) => {
      const body: unknown = route.request().postDataJSON();
      attempts.push(clientTelemetryBatchSchema.parse(body));
      if (failure === "network") await route.abort("internetdisconnected");
      else await route.fulfill({ status: Number(failure), body: "ANALYTICS_PRIVATE_CANARY" });
    });
    await runJourney(page, fakeApi);
    await expect.poll(() => attempts.length, { timeout: 12_000 }).toBeGreaterThan(0);
    expect(fakeApi.clientTelemetry).toHaveLength(0);
    await expect(page.getByRole("link", { name: PACKAGE_DOWNLOAD, exact: true })).toBeVisible();
    await expect(page.getByText("ANALYTICS_PRIVATE_CANARY")).toHaveCount(0);
    assertClosedBatches(attempts, apiKey);
  });
}

test("timeout analítico não bloqueia a jornada nem gera sucesso de entrega @fake-api", async ({
  page,
  fakeApi,
}) => {
  const held = holdRequest(page, `**${TELEMETRY_PATH}`, "POST");
  const failed = page.waitForEvent("requestfailed", {
    predicate: (request) => new URL(request.url()).pathname === TELEMETRY_PATH,
    timeout: 12_000,
  });
  await runJourney(page, fakeApi);
  const route = await held;
  await failed;
  await route.abort("timedout");
  expect(fakeApi.clientTelemetry).toHaveLength(0);
  await expect(page.getByRole("link", { name: PACKAGE_DOWNLOAD, exact: true })).toBeVisible();
});
