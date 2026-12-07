import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../i18n/context";
import { setLocale } from "../i18n/locale";
import { axeViolations } from "../test/axe";
import { QuickStartStrip } from "./QuickStartStrip";

const DISMISSED_KEY = "gs-onboarding-dismissed";

function renderStrip() {
  return render(
    <I18nProvider>
      <main>
        <h1>Oficina</h1>
        <QuickStartStrip />
      </main>
    </I18nProvider>,
  );
}

afterEach(async () => {
  vi.restoreAllMocks();
  window.localStorage.clear();
  await setLocale("pt-BR");
});

describe("QuickStartStrip", () => {
  it("renderiza os 3 passos numerados em lista ordenada sem violações do axe", async () => {
    const { container } = renderStrip();

    const region = screen.getByRole("region", { name: "Como começar em 3 passos" });
    expect(region).toBeVisible();
    const list = within(region).getByRole("list");
    expect(list.tagName).toBe("OL");
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(within(region).getByRole("button", { name: "Ocultar guia" })).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("oculta a faixa ao clicar em Ocultar guia e persiste em localStorage", async () => {
    const user = userEvent.setup();
    renderStrip();

    await user.click(screen.getByRole("button", { name: "Ocultar guia" }));

    expect(screen.queryByRole("region", { name: "Como começar em 3 passos" })).toBeNull();
    expect(window.localStorage.getItem(DISMISSED_KEY)).toBe("1");
  });

  it("inicia oculta quando localStorage['gs-onboarding-dismissed'] === '1'", () => {
    window.localStorage.setItem(DISMISSED_KEY, "1");
    renderStrip();

    expect(screen.queryByRole("region", { name: "Como começar em 3 passos" })).toBeNull();
  });

  it("funciona normalmente se localStorage.getItem e setItem lançarem SecurityError", async () => {
    const securityError = new DOMException("blocked", "SecurityError");
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw securityError;
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw securityError;
    });
    const user = userEvent.setup();

    renderStrip();

    const region = screen.getByRole("region", { name: "Como começar em 3 passos" });
    expect(region).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Ocultar guia" }));
    expect(screen.queryByRole("region", { name: "Como começar em 3 passos" })).toBeNull();
  });

  it("atualiza os textos ao vivo quando o idioma alterna entre PT-BR e EN sem remontar os itens", async () => {
    renderStrip();
    const ptRegion = screen.getByRole("region", { name: "Como começar em 3 passos" });
    expect(ptRegion).toBeVisible();
    const ptItems = within(ptRegion).getAllByRole("listitem");

    await setLocale("en");

    const enRegion = await screen.findByRole("region", { name: "Get started in 3 steps" });
    expect(enRegion).toBeVisible();
    expect(within(enRegion).getByRole("button", { name: "Dismiss guide" })).toBeVisible();
    const enItems = within(enRegion).getAllByRole("listitem");
    expect(enItems).toHaveLength(3);
    expect(enItems[0]).toBe(ptItems[0]);
    expect(enItems[1]).toBe(ptItems[1]);
    expect(enItems[2]).toBe(ptItems[2]);
  });

  it("chama onDismissed uma vez ao ocultar a faixa", async () => {
    const user = userEvent.setup();
    const onDismissed = vi.fn();
    render(
      <I18nProvider>
        <main>
          <h1>Oficina</h1>
          <QuickStartStrip onDismissed={onDismissed} />
        </main>
      </I18nProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Ocultar guia" }));

    expect(onDismissed).toHaveBeenCalledTimes(1);
  });
});
