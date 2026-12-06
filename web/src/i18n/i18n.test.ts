import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "../app/App";
import { formatByteComparison, formatBytes, formatCount, formatDateTime } from "../format";
import { RECIPE_TITLES } from "../recipes/titles";
import { axeViolations } from "../test/axe";
import { preloadRoutes } from "../test/appRoutes";
import { problemResponse } from "../test/fakeApi";
import { PT_BR_TEXT, TEXT } from "../text";
import { EN_TEXT } from "./en";
import {
  detectInitialLocale,
  getEnCatalog,
  getLocale,
  LOCALE_STORAGE_KEY,
  setLocale,
} from "./locale";

await preloadRoutes(
  "/",
  "/historico",
  "/bancada/csv-janitor",
  "/termos",
  "/privacidade",
  "/acesso/guia-da-api",
);

function mockUnauthenticatedApi(): void {
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(() => Promise.resolve(problemResponse(401, "AUTHENTICATION_REQUIRED"))),
  );
}

function isUnknownArray(value: unknown): value is readonly unknown[] {
  return Array.isArray(value);
}

function isRecord(value: unknown): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null;
}

function collectShape(node: unknown, prefix = ""): readonly string[] {
  if (typeof node === "function") {
    return [`${prefix}:function`];
  }
  if (isUnknownArray(node)) {
    return [
      `${prefix}:array(${String(node.length)})`,
      ...node.flatMap((item, index) => collectShape(item, `${prefix}[${String(index)}]`)),
    ];
  }
  if (!isRecord(node)) {
    return [`${prefix}:${typeof node}`];
  }
  return Object.keys(node)
    .sort()
    .flatMap((key) => collectShape(node[key], prefix === "" ? key : `${prefix}.${key}`));
}

afterEach(async () => {
  await setLocale("pt-BR");
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
});

describe("locale detection and safe storage", () => {
  it("usa o valor válido salvo em gs-locale antes de navigator.language", () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, "en");
    expect(detectInitialLocale(() => window.localStorage, "pt-BR")).toBe("en");

    window.localStorage.setItem(LOCALE_STORAGE_KEY, "pt-BR");
    expect(detectInitialLocale(() => window.localStorage, "en-US")).toBe("pt-BR");
  });

  it("ignora valor inválido no storage e usa navigator.language", () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, "fr-FR");
    expect(detectInitialLocale(() => window.localStorage, "en-GB")).toBe("en");
    expect(detectInitialLocale(() => window.localStorage, "pt-PT")).toBe("pt-BR");
  });

  it("não falha quando localStorage lança SecurityError ao ler ou gravar", async () => {
    const throwingStorage = (): Storage => {
      throw new DOMException("blocked", "SecurityError");
    };

    expect(detectInitialLocale(throwingStorage, "en-US")).toBe("en");
    await setLocale("en", throwingStorage);
    expect(getLocale()).toBe("en");
    expect(document.documentElement.lang).toBe("en");
  });

  it("mantém html[lang] e gs-locale sincronizados ao alternar", async () => {
    await setLocale("en");
    expect(getLocale()).toBe("en");
    expect(getEnCatalog()).toBe(EN_TEXT);
    expect(document.documentElement.lang).toBe("en");
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("en");

    await setLocale("pt-BR");
    expect(getLocale()).toBe("pt-BR");
    expect(document.documentElement.lang).toBe("pt-BR");
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("pt-BR");
  });
});

describe("reactive TEXT catalog and formatters", () => {
  it("EN_TEXT possui exatamente a mesma estrutura e chaves que PT_BR_TEXT", () => {
    expect(collectShape(EN_TEXT)).toEqual(collectShape(PT_BR_TEXT));
    expect(PT_BR_TEXT.locale).toBe("pt-BR");
    expect(EN_TEXT.locale).toBe("en-US");
    expect(PT_BR_TEXT.run.results.roles.source_preview).toBe("pré-visualização da entrada");
    expect(EN_TEXT.run.results.roles.source_preview).toBe("source preview");
  });

  it("capturas de sub-objetos de TEXT e RECIPE_TITLES refletem o idioma ativo", async () => {
    const homeTexts = TEXT.home;
    expect(homeTexts.title).toBe(PT_BR_TEXT.home.title);
    expect(TEXT.locale).toBe("pt-BR");
    expect(RECIPE_TITLES["csv-janitor"]).toBe("CSV Janitor");

    await setLocale("en");
    expect(homeTexts.title).toBe(EN_TEXT.home.title);
    expect(TEXT.locale).toBe("en-US");
    expect(TEXT.csvJanitor.inRow("Filters", "Column")).toBe("Filters, column");
    expect(RECIPE_TITLES["image-forge"]).toBe("Image Forge");
  });

  it("format.ts resolve Intl.NumberFormat e DateTimeFormat dinamicamente por chamada", async () => {
    expect(formatBytes(1_536)).toBe("1,5 KB");
    expect(formatCount(1_200)).toBe("1.200");
    expect(formatByteComparison(1_024, 1_536)).toEqual(["1 KB", "1,5 KB"]);
    const ptDate = formatDateTime("2026-10-21T12:00:00Z");

    await setLocale("en");
    expect(formatBytes(1_536)).toBe("1.5 KB");
    expect(formatCount(1_200)).toBe("1,200");
    expect(formatByteComparison(1_024, 1_536)).toEqual(["1 KB", "1.5 KB"]);
    expect(formatDateTime("2026-10-21T12:00:00Z")).not.toBe(ptDate);
  });
});

describe("UI locale switching without changing URLs", () => {
  it("alterna PT | EN na Oficina sem mudar a URL e passa no axe", async () => {
    mockUnauthenticatedApi();
    window.history.pushState({}, "", "/");
    const user = userEvent.setup();

    const { container } = await (async () => {
      const rendered = await import("@testing-library/react").then((rtl) =>
        rtl.render(createElement(App)),
      );
      return rendered;
    })();

    expect(
      await screen.findByRole("heading", { level: 1, name: PT_BR_TEXT.home.title }),
    ).toBeVisible();
    const switcher = screen.getByRole("group", { name: PT_BR_TEXT.i18n.label });
    expect(within(switcher).getByRole("button", { name: /^PT/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(within(switcher).getByRole("button", { name: /^EN/ })).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    await user.click(within(switcher).getByRole("button", { name: /^EN/ }));

    expect(
      await screen.findByRole("heading", { level: 1, name: EN_TEXT.home.title }),
    ).toBeVisible();
    expect(window.location.pathname).toBe("/");
    expect(document.documentElement.lang).toBe("en");
    expect(screen.getByRole("navigation", { name: EN_TEXT.layout.navLabel })).toBeVisible();
    expect(screen.getByRole("link", { name: EN_TEXT.history.navLink })).toBeVisible();
    expect(screen.getByRole("link", { name: EN_TEXT.legal.termsTitle })).toBeVisible();
    expect(within(switcher).getByRole("button", { name: /^EN/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(await axeViolations(container)).toEqual([]);
  });

  it("atualiza o título da aba nas rotas e na Bancada ao trocar o idioma", async () => {
    mockUnauthenticatedApi();
    window.history.pushState({}, "", "/bancada/csv-janitor");
    const user = userEvent.setup();

    const { render } = await import("@testing-library/react");
    render(createElement(App));

    await waitFor(() => {
      expect(document.title).toBe("Bancada: CSV Janitor · GoblinShift");
    });

    await user.click(screen.getByRole("button", { name: /^EN/ }));

    await waitFor(() => {
      expect(document.title).toBe("Workbench: CSV Janitor · GoblinShift");
    });
    expect(window.location.pathname).toBe("/bancada/csv-janitor");
  });

  it("exibe aviso em inglês nos Termos de Uso mantendo o corpo em português e passa no axe", async () => {
    mockUnauthenticatedApi();
    window.history.pushState({}, "", "/termos");
    const user = userEvent.setup();

    const { render } = await import("@testing-library/react");
    const { container } = render(createElement(App));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Termos de Uso do GoblinShift" }),
    ).toBeVisible();
    expect(screen.queryByRole("note")).toBeNull();

    await user.click(screen.getByRole("button", { name: /^EN/ }));

    const notice = await screen.findByRole("note");
    expect(notice).toHaveTextContent(/v6/i);
    expect(notice).toHaveTextContent(/Portuguese/i);
    expect(
      screen.getByRole("heading", { level: 1, name: "Termos de Uso do GoblinShift" }),
    ).toBeVisible();
    expect(
      screen.getByRole("heading", { level: 2, name: "1. Quem oferece o serviço" }),
    ).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("documenta a CLI gs em PT-BR e EN no Guia da API e passa no axe", async () => {
    mockUnauthenticatedApi();
    window.history.pushState({}, "", "/acesso/guia-da-api");
    const user = userEvent.setup();

    const { render } = await import("@testing-library/react");
    const { container } = render(createElement(App));

    expect(
      await screen.findByRole("heading", { level: 2, name: PT_BR_TEXT.apiGuide.cliHeading }),
    ).toBeVisible();
    const ptCliRegion = screen.getByRole("region", { name: PT_BR_TEXT.apiGuide.cliCommandLabel });
    expect(ptCliRegion).toHaveAttribute("tabindex", "0");
    expect(ptCliRegion.textContent).toContain("GS_API_KEY");
    expect(ptCliRegion.textContent).toContain("gs recipes");
    expect(ptCliRegion.textContent).toContain("gs run");
    expect(ptCliRegion.textContent).toContain("--wait --out");
    expect(ptCliRegion.textContent).toContain("gs status");
    expect(ptCliRegion.textContent).toContain("gs download");
    expect(ptCliRegion.textContent).toContain("gs reuse");

    await user.click(screen.getByRole("button", { name: /^EN/ }));

    expect(
      await screen.findByRole("heading", { level: 2, name: EN_TEXT.apiGuide.cliHeading }),
    ).toBeVisible();
    expect(screen.getByRole("region", { name: EN_TEXT.apiGuide.cliCommandLabel })).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);
  });
});
