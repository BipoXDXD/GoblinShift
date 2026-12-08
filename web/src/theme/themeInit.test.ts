import { describe, expect, it } from "vitest";

import indexHtml from "../../index.html?raw";
import script from "../../public/theme-init.js?raw";

// O script do <head> roda antes do React e precisa decidir igual a resolveTheme e parsePreference.
// Roda com localStorage, matchMedia e document próprios, no lugar dos globais da página.
// eslint-disable-next-line @typescript-eslint/no-implied-eval -- executa o arquivo publicado, sem cópia
const themeInit = new Function("localStorage", "matchMedia", "document", script);

interface InitResult {
  readonly theme: string;
  readonly themeColor: string | null;
}

function runThemeInit(
  storage: Pick<Storage, "getItem">,
  systemPrefersDark: boolean,
  withMeta = true,
): InitResult {
  const doc = document.implementation.createHTMLDocument();
  let meta: HTMLMetaElement | null = null;
  if (withMeta) {
    meta = doc.createElement("meta");
    meta.name = "theme-color";
    meta.content = "#231813";
    doc.head.append(meta);
  }
  const matchMedia = (query: string) => ({
    matches: query === "(prefers-color-scheme: dark)" && systemPrefersDark,
  });
  Reflect.apply(themeInit, undefined, [storage, matchMedia, doc]);
  return {
    theme: doc.documentElement.dataset["theme"] ?? "nenhum",
    themeColor: meta?.getAttribute("content") ?? null,
  };
}

function themeAfterInit(storage: Pick<Storage, "getItem">, systemPrefersDark: boolean): string {
  const dataset: Record<string, string> = {};
  const matchMedia = (query: string) => ({
    matches: query === "(prefers-color-scheme: dark)" && systemPrefersDark,
  });
  Reflect.apply(themeInit, undefined, [storage, matchMedia, { documentElement: { dataset } }]);
  return dataset["theme"] ?? "nenhum";
}

function storageWith(stored: string | null): Pick<Storage, "getItem"> {
  return { getItem: (key) => (key === "gs-theme" ? stored : null) };
}

describe("theme-init.js", () => {
  it.each([
    [null, false, "light", "#fbf8f3"],
    [null, true, "dark", "#231813"],
    ["system", false, "light", "#fbf8f3"],
    ["system", true, "dark", "#231813"],
    ["light", true, "light", "#fbf8f3"],
    ["dark", false, "dark", "#231813"],
    ["sepia", true, "dark", "#231813"],
  ] as const)(
    "gravado %j, sistema escuro = %s → %s (%s)",
    (stored, systemPrefersDark, expectedTheme, expectedColor) => {
      expect(themeAfterInit(storageWith(stored), systemPrefersDark)).toBe(expectedTheme);
      expect(runThemeInit(storageWith(stored), systemPrefersDark)).toEqual({
        theme: expectedTheme,
        themeColor: expectedColor,
      });
    },
  );

  it.each([
    [false, "light", "#fbf8f3"],
    [true, "dark", "#231813"],
  ] as const)(
    "armazenamento bloqueado, sistema escuro = %s → %s (%s)",
    (systemPrefersDark, expectedTheme, expectedColor) => {
      const blocked = {
        getItem: (): never => {
          throw new DOMException("bloqueado", "SecurityError");
        },
      };
      expect(themeAfterInit(blocked, systemPrefersDark)).toBe(expectedTheme);
      expect(runThemeInit(blocked, systemPrefersDark)).toEqual({
        theme: expectedTheme,
        themeColor: expectedColor,
      });
    },
  );

  it("não falha quando a tag meta theme-color não existe no documento", () => {
    expect(runThemeInit(storageWith("light"), true, false)).toEqual({
      theme: "light",
      themeColor: null,
    });
  });
});

describe("index.html: meta tags PWA e theme-color", () => {
  const parsed = new DOMParser().parseFromString(indexHtml, "text/html");

  it.each([
    ["theme-color", "#231813"],
    ["mobile-web-app-capable", "yes"],
    ["apple-mobile-web-app-capable", "yes"],
    ["apple-mobile-web-app-title", "GoblinShift"],
    ["apple-mobile-web-app-status-bar-style", "default"],
  ])('declara <meta name="%s" content="%s">', (name, expectedContent) => {
    const meta = parsed.querySelector(`meta[name="${name}"]`);
    expect(meta?.getAttribute("content")).toBe(expectedContent);
  });

  it("coloca meta theme-color antes de /theme-init.js e não usa script inline (CSP)", () => {
    const headNodes = [...parsed.head.children];
    const themeColorIndex = headNodes.findIndex(
      (node) => node.tagName === "META" && node.getAttribute("name") === "theme-color",
    );
    const themeInitIndex = headNodes.findIndex(
      (node) => node.tagName === "SCRIPT" && node.getAttribute("src") === "/theme-init.js",
    );
    expect(themeColorIndex).toBeGreaterThanOrEqual(0);
    expect(themeInitIndex).toBeGreaterThan(themeColorIndex);

    for (const scriptTag of parsed.querySelectorAll("script")) {
      expect(scriptTag.getAttribute("src")).toBeTruthy();
      expect(scriptTag.textContent.trim()).toBe("");
    }
  });
});
