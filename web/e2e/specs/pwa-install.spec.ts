// Instalação PWA (ADR 064): descoberta condicional ("Instalar app"), prompt nativo
// beforeinstallprompt, diálogo acessível no iOS Safari, meta theme-color claro/escuro e
// manifest.webmanifest com maskable, screenshots e shortcuts (WCAG 2.2 AA).
import type { Locator, Page } from "@playwright/test";
import { z } from "zod";

import { expectNoWcagViolations } from "../support/axe";
import { expectFitsDeviceWidth } from "../support/reflow";
import { expect, test, THEMES, useTheme } from "../support/test";

const MOBILE_390 = { width: 390, height: 844 } as const;
const IOS_SAFARI_UA =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1";

const THEME_COLORS = {
  light: "#fbf8f3",
  dark: "#231813",
} as const;

const manifestSchema = z.object({
  display: z.string(),
  icons: z.array(
    z.object({
      src: z.string(),
      sizes: z.string(),
      type: z.string(),
      purpose: z.string().optional(),
    }),
  ),
  screenshots: z.array(
    z.object({
      src: z.string(),
      sizes: z.string(),
      type: z.string(),
      form_factor: z.string(),
    }),
  ),
  shortcuts: z.array(
    z.object({
      name: z.string(),
      short_name: z.string(),
      url: z.string(),
      icons: z.array(
        z.object({
          src: z.string(),
          sizes: z.string(),
          type: z.string(),
        }),
      ),
    }),
  ),
});

function installButtons(page: Page): {
  header: (label?: RegExp) => Locator;
  footer: (label?: RegExp) => Locator;
} {
  const defaultPattern = /^(Instalar app|Install app)$/;
  return {
    header: (label = defaultPattern) =>
      page.getByRole("banner").getByRole("button", { name: label }),
    footer: (label = defaultPattern) =>
      page.getByRole("contentinfo").getByRole("button", { name: label }),
  };
}

async function setMobile390IfMobileProject(page: Page, projectName: string): Promise<void> {
  if (projectName === "mobile") {
    await page.setViewportSize(MOBILE_390);
  }
}

async function dispatchSyntheticBeforeInstallPrompt(
  page: Page,
  outcome: "accepted" | "dismissed" = "accepted",
): Promise<void> {
  await page.evaluate((chosenOutcome) => {
    const event = new Event("beforeinstallprompt", { cancelable: true });
    let promptCalls = 0;
    Object.defineProperty(window, "__installPromptCalls", {
      configurable: true,
      get: () => promptCalls,
    });
    Object.defineProperties(event, {
      platforms: { value: ["web"] },
      userChoice: { value: Promise.resolve({ outcome: chosenOutcome }) },
      prompt: {
        value: () => {
          promptCalls += 1;
          return Promise.resolve();
        },
      },
    });
    window.dispatchEvent(event);
  }, outcome);
}

async function mockDisplayModeMinimalUi(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const originalMatchMedia = window.matchMedia.bind(window);
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: (query: string): MediaQueryList => {
        const mql = originalMatchMedia(query);
        if (query === "(display-mode: minimal-ui)") {
          Object.defineProperty(mql, "matches", {
            configurable: true,
            get: () => true,
          });
        }
        return mql;
      },
    });
  });
}

async function mockIosSafari(page: Page): Promise<void> {
  await page.addInitScript((ua) => {
    Object.defineProperty(window.navigator, "userAgent", {
      configurable: true,
      get: () => ua,
    });
    Object.defineProperty(window.navigator, "platform", {
      configurable: true,
      get: () => "iPhone",
    });
  }, IOS_SAFARI_UA);
}

async function chooseTheme(page: Page, option: "Sistema" | "Claro" | "Escuro"): Promise<void> {
  const summary = page.getByText("Tema", { exact: true });
  await summary.click();
  await page.getByRole("radio", { name: option, exact: true }).check();
  await summary.click();
}

test("sem beforeinstallprompt, nenhum botão Instalar app aparece no cabeçalho nem no rodapé @fake-api", async ({
  page,
}, testInfo) => {
  await setMobile390IfMobileProject(page, testInfo.project.name);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  const buttons = installButtons(page);
  await expect(buttons.header()).toHaveCount(0);
  await expect(buttons.footer()).toHaveCount(0);

  await page.getByRole("button", { name: "EN — English", exact: true }).click();
  await expect(buttons.header()).toHaveCount(0);
  await expect(buttons.footer()).toHaveCount(0);
});

test("com display-mode minimal-ui ativo, não exibe botão morto mesmo com beforeinstallprompt @fake-api", async ({
  page,
}, testInfo) => {
  await mockDisplayModeMinimalUi(page);
  await setMobile390IfMobileProject(page, testInfo.project.name);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  await dispatchSyntheticBeforeInstallPrompt(page);

  const buttons = installButtons(page);
  await expect(buttons.header()).toHaveCount(0);
  await expect(buttons.footer()).toHaveCount(0);
});

for (const theme of THEMES) {
  test(`beforeinstallprompt sintético (${theme}): exibe botões no cabeçalho/rodapé, passa no axe/reflow PT-BR->EN e move foco para h1 ao instalar @fake-api`, async ({
    page,
  }, testInfo) => {
    await useTheme(page, theme);
    await setMobile390IfMobileProject(page, testInfo.project.name);
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

    await dispatchSyntheticBeforeInstallPrompt(page, "accepted");

    const buttons = installButtons(page);
    const headerPt = buttons.header(/^Instalar app$/);
    const footerPt = buttons.footer(/^Instalar app$/);
    await expect(headerPt).toBeVisible();
    await expect(footerPt).toBeVisible();
    await expectFitsDeviceWidth(page, `pwa-prompt-pt-${theme}-${testInfo.project.name}`);
    await expectNoWcagViolations(page, `pwa-prompt-pt-${theme}-${testInfo.project.name}`);

    await page.getByRole("button", { name: "EN — English", exact: true }).click();
    const headerEn = buttons.header(/^Install app$/);
    const footerEn = buttons.footer(/^Install app$/);
    await expect(headerEn).toBeVisible();
    await expect(footerEn).toBeVisible();
    await expectFitsDeviceWidth(page, `pwa-prompt-en-${theme}-${testInfo.project.name}`);
    await expectNoWcagViolations(page, `pwa-prompt-en-${theme}-${testInfo.project.name}`);

    const clickedButton = theme === "light" ? headerEn : footerEn;
    await clickedButton.click();

    await expect(buttons.header()).toHaveCount(0);
    await expect(buttons.footer()).toHaveCount(0);
    const promptCalls = await page.evaluate(
      () => (window as unknown as { __installPromptCalls: number }).__installPromptCalls,
    );
    expect(promptCalls).toBe(1);
    await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
    expect(await page.evaluate(() => document.activeElement === document.body)).toBe(false);
  });

  test(`iOS Safari (${theme}): exibe Instalar app, abre diálogo acessível com 3 passos e devolve o foco ao fechar @fake-api`, async ({
    page,
  }, testInfo) => {
    await useTheme(page, theme);
    await mockIosSafari(page);
    await setMobile390IfMobileProject(page, testInfo.project.name);
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

    const buttons = installButtons(page);
    const headerPt = buttons.header(/^Instalar app$/);
    await expect(headerPt).toBeVisible();
    await expect(buttons.footer(/^Instalar app$/)).toBeVisible();

    await headerPt.click();
    const dialogPt = page.getByRole("dialog", { name: "Instalar no iPhone ou iPad" });
    await expect(dialogPt).toBeVisible();
    await expect(dialogPt.locator("ol > li")).toHaveText([
      "Toque no botão Compartilhar na barra do Safari.",
      "Escolha Adicionar à Tela de Início.",
      "Toque em Adicionar para abrir o GoblinShift como app.",
    ]);
    await expectFitsDeviceWidth(page, `pwa-ios-pt-${theme}-${testInfo.project.name}`);
    await expectNoWcagViolations(page, `pwa-ios-pt-${theme}-${testInfo.project.name}`);

    await dialogPt.getByRole("button", { name: "Entendi", exact: true }).click();
    await expect(dialogPt).toHaveCount(0);
    await expect(headerPt).toBeFocused();

    await page.getByRole("button", { name: "EN — English", exact: true }).click();
    const headerEn = buttons.header(/^Install app$/);
    await expect(headerEn).toBeVisible();
    await headerEn.click();

    const dialogEn = page.getByRole("dialog", { name: "Install on iPhone or iPad" });
    await expect(dialogEn).toBeVisible();
    await expect(dialogEn.locator("ol > li")).toHaveText([
      "Tap the Share button in the Safari toolbar.",
      "Choose Add to Home Screen.",
      "Tap Add to open GoblinShift as an app.",
    ]);
    await expectFitsDeviceWidth(page, `pwa-ios-en-${theme}-${testInfo.project.name}`);
    await expectNoWcagViolations(page, `pwa-ios-en-${theme}-${testInfo.project.name}`);

    await page.keyboard.press("Escape");
    await expect(dialogEn).toHaveCount(0);
    await expect(headerEn).toBeFocused();
  });
}

for (const { stored, system, expectedTheme, expectedColor } of [
  { stored: "dark", system: "light", expectedTheme: "dark", expectedColor: THEME_COLORS.dark },
  { stored: "light", system: "dark", expectedTheme: "light", expectedColor: THEME_COLORS.light },
  { stored: null, system: "dark", expectedTheme: "dark", expectedColor: THEME_COLORS.dark },
  { stored: null, system: "light", expectedTheme: "light", expectedColor: THEME_COLORS.light },
] as const) {
  test(`meta theme-color sai ${expectedColor} na primeira carga via theme-init.js (preferência ${stored ?? "nenhuma"}, sistema ${system})`, async ({
    page,
  }) => {
    await page.route(/\/assets\/.*\.js(\?.*)?$/, (route) => route.abort());
    await page.emulateMedia({ colorScheme: system });
    await page.addInitScript((preference) => {
      if (preference !== null) {
        localStorage.setItem("gs-theme", preference);
      }
      requestAnimationFrame(() => {
        const root = document.documentElement;
        root.dataset["firstPaintTheme"] = root.dataset["theme"] ?? "";
        root.dataset["firstPaintThemeColor"] =
          document.querySelector('meta[name="theme-color"]')?.getAttribute("content") ?? "";
      });
    }, stored);

    await page.goto("/");
    const html = page.locator("html");
    await expect(html).toHaveAttribute("data-first-paint-theme", expectedTheme);
    await expect(html).toHaveAttribute("data-first-paint-theme-color", expectedColor);
  });
}

test("meta theme-color alterna entre #fbf8f3 e #231813 ao trocar tema no ThemeSwitcher", async ({
  page,
}) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/");
  const themeColor = page.locator('meta[name="theme-color"]');
  await expect(themeColor).toHaveAttribute("content", THEME_COLORS.dark);

  await chooseTheme(page, "Claro");
  await expect(themeColor).toHaveAttribute("content", THEME_COLORS.light);

  await chooseTheme(page, "Escuro");
  await expect(themeColor).toHaveAttribute("content", THEME_COLORS.dark);

  await page.emulateMedia({ colorScheme: "light" });
  await chooseTheme(page, "Sistema");
  await expect(themeColor).toHaveAttribute("content", THEME_COLORS.light);

  await page.emulateMedia({ colorScheme: "dark" });
  await expect(themeColor).toHaveAttribute("content", THEME_COLORS.dark);
});

test("manifest.webmanifest traz display minimal-ui, maskable, screenshots wide/narrow, shortcuts válidos e PNGs HTTP 200", async ({
  page,
}) => {
  const manifestResponse = await page.request.get("/manifest.webmanifest");
  expect(manifestResponse.status()).toBe(200);
  expect(manifestResponse.headers()["content-type"]).toBe("application/manifest+json");

  const parsed = manifestSchema.parse(JSON.parse(await manifestResponse.text()));
  expect(parsed.display).toBe("minimal-ui");
  expect(parsed.icons).toContainEqual({
    src: "/icon-maskable-512.png",
    sizes: "512x512",
    type: "image/png",
    purpose: "maskable",
  });
  expect(parsed.screenshots).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        src: "/pwa-wide.png",
        sizes: "1280x800",
        type: "image/png",
        form_factor: "wide",
      }),
      expect.objectContaining({
        src: "/pwa-narrow.png",
        sizes: "400x800",
        type: "image/png",
        form_factor: "narrow",
      }),
    ]),
  );
  expect(parsed.shortcuts.length).toBeGreaterThanOrEqual(4);
  for (const shortcut of parsed.shortcuts) {
    expect(shortcut.name.length).toBeGreaterThan(0);
    expect(shortcut.short_name.length).toBeGreaterThan(0);
    expect(shortcut.url).toMatch(/^\/[a-z0-9/-]+$/);
    expect(shortcut.icons.length).toBeGreaterThan(0);
  }

  for (const assetPath of ["/icon-maskable-512.png", "/pwa-wide.png", "/pwa-narrow.png"]) {
    const assetResponse = await page.request.get(assetPath);
    expect(assetResponse.status(), assetPath).toBe(200);
    expect(assetResponse.headers()["content-type"], assetPath).toBe("image/png");
  }
});
