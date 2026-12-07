// Auditoria desktop + mobile (390×844 / 400 px) + axe WCAG 2.2 AA em PT-BR e EN.
// Verifica 0 erros de console, 0 violações WCAG 2.2 AA, 0 overflow horizontal e alternância
// ao vivo de idioma (PT-BR <-> EN) nas principais telas da aplicação.
import type { Page } from "@playwright/test";

import { expectNoWcagViolations } from "../support/axe";
import type { FakeApi } from "../support/fakeApi";
import { expectFitsDeviceWidth } from "../support/reflow";
import { seedRunHistory } from "../support/screens";
import { expect, test, THEMES, useTheme } from "../support/test";

const MOBILE_390 = { width: 390, height: 844 } as const;

interface AuditRoute {
  readonly name: string;
  readonly ptHeading: RegExp;
  readonly enHeading: RegExp;
  readonly open: (page: Page, api: FakeApi) => Promise<void>;
}

const AUDIT_ROUTES: readonly AuditRoute[] = [
  {
    name: "Oficina",
    ptHeading: /^Arquivos em lote, limpos pelas goblins da oficina\.$/,
    enHeading: /^Batch files, tidied by the workshop goblins\.$/,
    open: async (page, api) => {
      seedRunHistory(api);
      await page.goto("/");
    },
  },
  {
    name: "Bancada (CSV Janitor)",
    ptHeading: /^Bancada: CSV Janitor$/,
    enHeading: /^Workbench: CSV Janitor$/,
    open: async (page) => {
      await page.goto("/bancada/csv-janitor");
    },
  },
  {
    name: "Bancada (Image Forge)",
    ptHeading: /^Bancada: Image Forge$/,
    enHeading: /^Workbench: Image Forge$/,
    open: async (page) => {
      await page.goto("/bancada/image-forge");
    },
  },
  {
    name: "Bancada (PDF Press)",
    ptHeading: /^Bancada: PDF Press$/,
    enHeading: /^Workbench: PDF Press$/,
    open: async (page) => {
      await page.goto("/bancada/pdf-press");
    },
  },
  {
    name: "Bancada (Downloads Detox)",
    ptHeading: /^Bancada: Downloads Detox$/,
    enHeading: /^Workbench: Downloads Detox$/,
    open: async (page) => {
      await page.goto("/bancada/downloads-detox");
    },
  },
  {
    name: "Bancada (Media Mill)",
    ptHeading: /^Bancada: Media Mill$/,
    enHeading: /^Workbench: Media Mill$/,
    open: async (page) => {
      await page.goto("/bancada/media-mill");
    },
  },
  {
    name: "Histórico",
    ptHeading: /^Histórico$/,
    enHeading: /^History$/,
    open: async (page, api) => {
      seedRunHistory(api, 4);
      await page.goto("/historico");
    },
  },
  {
    name: "Execução concluída com avisos",
    ptHeading: /^Execução$/,
    enHeading: /^Run$/,
    open: async (page, api) => {
      const runId = api.seedRun({
        status: "succeeded_with_warnings",
        recipe_id: "image-forge",
        recipe_version: 3,
        progress: { phase: null, processed: 1, total: 1 },
        summary: { inputs: 1, ok: 1, rejected: 0, duplicates: 0, outputs: 1 },
        items: [
          {
            position: 0,
            upload_id: "7d3c2a1e-0000-4000-8000-000000000010",
            original_name: "foto.png",
            status: "ok",
            error_code: null,
            warnings: ["IMAGE_TARGET_SIZE_UNMET"],
            notices: [],
            counts: {},
            duplicate_of: null,
            formula_cells: null,
            comparison: {
              kind: "image",
              width_before: 1600,
              height_before: 900,
              width_after: 1600,
              height_after: 900,
              format_before: "png",
              format_after: "avif",
              bytes_before: 100_000,
              bytes_after: 42_000,
            },
          },
        ],
      });
      await page.goto(`/execucoes/${runId}`);
    },
  },
  {
    name: "Acesso",
    ptHeading: /^Acesso$/,
    enHeading: /^Access$/,
    open: async (page, api) => {
      api.account.seedKey();
      await api.signIn();
      await page.goto("/acesso");
    },
  },
  {
    name: "Entrar",
    ptHeading: /^Entrar no GoblinShift$/,
    enHeading: /^Sign in to GoblinShift$/,
    open: async (page) => {
      await page.goto("/entrar");
    },
  },
  {
    name: "Guia da API",
    ptHeading: /^Usar a API com chave$/,
    enHeading: /^Using the API with a key$/,
    open: async (page) => {
      await page.goto("/acesso/guia-da-api");
    },
  },
  {
    name: "Créditos",
    ptHeading: /^Créditos$/,
    enHeading: /^Credits$/,
    open: async (page) => {
      await page.goto("/creditos");
    },
  },
  {
    name: "Estado",
    ptHeading: /^Estado do serviço$/,
    enHeading: /^Service status$/,
    open: async (page) => {
      await page.route("**/api/v1/status", (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            api: "up",
            processing: "normal",
            queue: "free",
            checked_at: "2026-12-07T12:00:00Z",
          }),
        }),
      );
      await page.goto("/estado");
    },
  },
  {
    name: "Termos de Uso",
    ptHeading: /^Termos de Uso do GoblinShift$/,
    enHeading: /^Termos de Uso do GoblinShift$/,
    open: async (page) => {
      await page.goto("/termos");
    },
  },
  {
    name: "Aviso de Privacidade",
    ptHeading: /^Aviso de Privacidade do GoblinShift$/,
    enHeading: /^Aviso de Privacidade do GoblinShift$/,
    open: async (page) => {
      await page.goto("/privacidade");
    },
  },
  {
    name: "Acessibilidade",
    ptHeading: /^Declaração de Acessibilidade do GoblinShift$/,
    enHeading: /^Declaração de Acessibilidade do GoblinShift$/,
    open: async (page) => {
      await page.goto("/acessibilidade");
    },
  },
];

function trackErrors(page: Page): { readonly errors: string[] } {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(`console.error: ${message.text()}`);
    }
  });
  page.on("pageerror", (error) => {
    errors.push(`pageerror: ${error.message}`);
  });
  return { errors };
}

async function assertCleanAudit(
  page: Page,
  errors: readonly string[],
  marker: string,
): Promise<void> {
  await expectFitsDeviceWidth(page, `overflow horizontal em ${marker}`);
  await expectNoWcagViolations(page, marker);
  expect(errors, `erros de console/página em ${marker}`).toEqual([]);
}

for (const theme of THEMES) {
  for (const route of AUDIT_ROUTES) {
    test(`auditoria EN (${theme}) em ${route.name}: axe WCAG 2.2 AA, sem overflow e 0 erros @fake-api`, async ({
      page,
      fakeApi,
    }, testInfo) => {
      const { errors } = trackErrors(page);
      await useTheme(page, theme);
      await page.addInitScript(() => {
        window.localStorage.setItem("gs-locale", "en");
      });
      if (testInfo.project.name === "mobile") {
        await page.setViewportSize(MOBILE_390);
      }

      await route.open(page, fakeApi);

      await expect(page.locator("html")).toHaveAttribute("lang", "en");
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(route.enHeading);
      if (
        route.name === "Termos de Uso" ||
        route.name === "Aviso de Privacidade" ||
        route.name === "Acessibilidade"
      ) {
        await expect(page.getByRole("heading", { level: 1 })).toHaveAttribute("lang", "pt-BR");
      }
      await assertCleanAudit(page, errors, `${testInfo.project.name}-en-${theme}-${route.name}`);
    });
  }
}

for (const theme of THEMES) {
  for (const route of AUDIT_ROUTES) {
    test(`auditoria PT-BR (${theme}) em ${route.name} (desktop e mobile 390×844): axe WCAG 2.2 AA, sem overflow e 0 erros @fake-api`, async ({
      page,
      fakeApi,
    }, testInfo) => {
      const { errors } = trackErrors(page);
      await useTheme(page, theme);
      if (testInfo.project.name === "mobile") {
        await page.setViewportSize(MOBILE_390);
      }

      await route.open(page, fakeApi);

      await expect(page.locator("html")).toHaveAttribute("lang", "pt-BR");
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(route.ptHeading);
      await assertCleanAudit(page, errors, `${testInfo.project.name}-pt-${theme}-${route.name}`);
    });
  }
}

test("alternância ao vivo PT-BR <-> EN em desktop e mobile (390×844): sem overflow, 0 axe, 0 erros @fake-api", async ({
  page,
  fakeApi,
}, testInfo) => {
  const { errors } = trackErrors(page);
  if (testInfo.project.name === "mobile") {
    await page.setViewportSize(MOBILE_390);
  }
  seedRunHistory(fakeApi);

  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", "pt-BR");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await assertCleanAudit(page, errors, `${testInfo.project.name}-switch-pt-home`);

  // Alterna para EN no cabeçalho.
  await page.getByRole("button", { name: "EN — English", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(
    "Batch files, tidied by the workshop goblins.",
  );
  await expect(page.getByRole("link", { name: "History", exact: true })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  expect(await page.evaluate(() => window.localStorage.getItem("gs-locale"))).toBe("en");
  await assertCleanAudit(page, errors, `${testInfo.project.name}-switch-en-home`);

  // Navega para a Bancada em EN, dispara erro de validação e alterna de volta para PT-BR.
  await page.goto("/bancada/csv-janitor");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Workbench: CSV Janitor");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("Fix the items below before continuing.")).toBeVisible();
  await assertCleanAudit(page, errors, `${testInfo.project.name}-switch-en-workbench`);

  await page.getByRole("button", { name: "PT — Português (Brasil)", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "pt-BR");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Bancada: CSV Janitor");
  await expect(page.getByRole("button", { name: "Executar", exact: true })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Principal" })).toBeVisible();
  expect(await page.evaluate(() => window.localStorage.getItem("gs-locale"))).toBe("pt-BR");
  await assertCleanAudit(page, errors, `${testInfo.project.name}-switch-pt-workbench`);
});

test("mobile 400px: alternância de idioma no cabeçalho sem overflow e com toque acessível @mobile @fake-api", async ({
  page,
  fakeApi,
}) => {
  const { errors } = trackErrors(page);
  seedRunHistory(fakeApi);
  await page.goto("/");

  await expectFitsDeviceWidth(page, "overflow em mobile 400px (PT-BR)");
  const enButton = page.getByRole("button", { name: "EN — English", exact: true });
  const box = await enButton.boundingBox();
  expect(box).not.toBeNull();
  expect(box?.width ?? 0).toBeGreaterThanOrEqual(44);
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);

  await enButton.click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expectFitsDeviceWidth(page, "overflow em mobile 400px (EN)");
  await expectNoWcagViolations(page, "mobile-400-en");
  expect(errors).toEqual([]);
});
