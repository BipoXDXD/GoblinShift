import { describe, expect, it } from "vitest";

import {
  THEME_COLORS,
  applyThemeColor,
  parsePreference,
  readPreference,
  resolveTheme,
  writePreference,
} from "./theme";

describe("resolveTheme", () => {
  it.each([
    ["system", false, "light"],
    ["system", true, "dark"],
    ["light", false, "light"],
    ["light", true, "light"],
    ["dark", false, "dark"],
    ["dark", true, "dark"],
  ] as const)("%s com sistema escuro = %s → %s", (preference, systemPrefersDark, expected) => {
    expect(resolveTheme(preference, systemPrefersDark)).toBe(expected);
  });
});

describe("parsePreference", () => {
  it.each(["system", "light", "dark"] as const)("aceita %s", (value) => {
    expect(parsePreference(value)).toBe(value);
  });

  it.each([null, "", "Dark", "sepia", " dark"])("valor desconhecido %j vira system", (value) => {
    expect(parsePreference(value)).toBe("system");
  });
});

describe("preferência gravada", () => {
  it("getter bloqueado segue o sistema e não impede a escolha temporária", () => {
    const storage = {
      get localStorage(): Storage {
        throw new DOMException("bloqueado", "SecurityError");
      },
    };
    expect(readPreference(() => storage.localStorage)).toBe("system");
    expect(() => {
      writePreference(() => storage.localStorage, "dark");
    }).not.toThrow();
  });

  it("sem nada gravado, segue o sistema", () => {
    expect(readPreference(() => window.localStorage)).toBe("system");
  });

  it("grava e lê a mesma escolha", () => {
    writePreference(() => window.localStorage, "dark");

    expect(window.localStorage.getItem("gs-theme")).toBe("dark");
    expect(readPreference(() => window.localStorage)).toBe("dark");
  });

  it("armazenamento bloqueado na leitura segue o sistema", () => {
    expect(readPreference(blockedStorage)).toBe("system");
  });

  it("armazenamento bloqueado na gravação não derruba a troca de tema", () => {
    expect(() => {
      writePreference(blockedStorage, "light");
    }).not.toThrow();
  });
});

function blockedStorage(): Pick<Storage, "getItem" | "setItem"> {
  const blocked = (): never => {
    throw new DOMException("bloqueado", "SecurityError");
  };
  return { getItem: blocked, setItem: blocked };
}

describe("THEME_COLORS e applyThemeColor", () => {
  it("alinha as cores aos tokens --surface claro e escuro", () => {
    expect(THEME_COLORS).toEqual({ light: "#fbf8f3", dark: "#231813" });
  });

  it("atualiza o conteúdo da meta theme-color no documento", () => {
    const doc = document.implementation.createHTMLDocument();
    const meta = doc.createElement("meta");
    meta.name = "theme-color";
    meta.content = "#000000";
    doc.head.append(meta);

    applyThemeColor(doc, "light");
    expect(meta.getAttribute("content")).toBe("#fbf8f3");

    applyThemeColor(doc, "dark");
    expect(meta.getAttribute("content")).toBe("#231813");
  });

  it("não falha quando a meta theme-color não existe no documento", () => {
    const doc = document.implementation.createHTMLDocument();
    expect(() => {
      applyThemeColor(doc, "light");
    }).not.toThrow();
  });
});
