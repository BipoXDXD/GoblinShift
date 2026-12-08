import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setLocale } from "../i18n/locale";
import { axeViolations } from "../test/axe";
import { forceClose } from "../test/dialog";
import { EN_TEXT } from "../i18n/en";
import { PT_BR_TEXT } from "../text";
import { InstallAppButton } from "./InstallAppButton";
import { InstallIosDialog } from "./InstallIosDialog";

function IosDialogHarness(): ReactElement {
  const [open, setOpen] = useState(false);
  return (
    <>
      <InstallAppButton
        placement="header"
        installing={false}
        onClick={() => {
          setOpen(true);
        }}
      />
      <InstallIosDialog
        open={open}
        onClose={() => {
          setOpen(false);
        }}
      />
    </>
  );
}

afterEach(async () => {
  await setLocale("pt-BR");
});

describe("InstallAppButton", () => {
  it.each(["header", "footer"] as const)(
    "placement=%s renderiza botão acessível com ícone decorativo, min-h-11 e troca ao vivo PT-BR <-> EN",
    async (placement) => {
      const onClick = vi.fn();
      const user = userEvent.setup();
      const { container } = render(
        <InstallAppButton placement={placement} installing={false} onClick={onClick} />,
      );

      const button = screen.getByRole("button", { name: PT_BR_TEXT.pwa.installAction });
      expect(button).toHaveClass("min-h-11");
      expect(button.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
      if (placement === "footer") {
        expect(button).toHaveClass("text-link", "underline");
      }

      await user.click(button);
      expect(onClick).toHaveBeenCalledTimes(1);

      await act(async () => {
        await setLocale("en");
      });
      expect(screen.getByRole("button", { name: EN_TEXT.pwa.installAction })).toBeVisible();
      expect(await axeViolations(container)).toEqual([]);
    },
  );

  it.each(["header", "footer"] as const)(
    "placement=%s com installing=true expõe aria-disabled=true, mostra texto de progresso e bloqueia clique",
    async (placement) => {
      const onClick = vi.fn();
      const user = userEvent.setup();
      render(<InstallAppButton placement={placement} installing onClick={onClick} />);

      const button = screen.getByRole("button", { name: PT_BR_TEXT.pwa.installing });
      expect(button).toHaveAttribute("aria-disabled", "true");

      await user.click(button);
      expect(onClick).not.toHaveBeenCalled();

      await act(async () => {
        await setLocale("en");
      });
      expect(screen.getByRole("button", { name: EN_TEXT.pwa.installing })).toBeVisible();
    },
  );
});

describe("InstallIosDialog", () => {
  it("fechado, não aparece para o leitor de tela", () => {
    render(<InstallIosDialog open={false} onClose={vi.fn()} />);

    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("abre modal acessível com 3 passos numerados, foco inicial em Entendi e zero violações axe", async () => {
    const user = userEvent.setup();
    const { container } = render(<IosDialogHarness />);

    await user.click(screen.getByRole("button", { name: PT_BR_TEXT.pwa.installAction }));

    const dialog = screen.getByRole("dialog", { name: PT_BR_TEXT.pwa.iosDialog.title });
    expect(dialog).toHaveAccessibleDescription(
      new RegExp(PT_BR_TEXT.pwa.iosDialog.lead.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")),
    );
    const list = within(dialog).getByRole("list");
    expect(list.tagName).toBe("OL");
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items.map((item) => item.textContent)).toEqual([...PT_BR_TEXT.pwa.iosDialog.steps]);

    const closeButton = within(dialog).getByRole("button", {
      name: PT_BR_TEXT.pwa.iosDialog.close,
    });
    expect(closeButton).toHaveClass("min-h-11");
    expect(closeButton).toHaveFocus();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("troca textos ao vivo entre PT-BR e EN com o diálogo aberto e passa no axe", async () => {
    const user = userEvent.setup();
    const { container } = render(<IosDialogHarness />);
    await user.click(screen.getByRole("button", { name: PT_BR_TEXT.pwa.installAction }));

    await act(async () => {
      await setLocale("en");
    });

    const dialog = screen.getByRole("dialog", { name: EN_TEXT.pwa.iosDialog.title });
    expect(dialog).toHaveAccessibleDescription(
      new RegExp(EN_TEXT.pwa.iosDialog.lead.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")),
    );
    const items = within(within(dialog).getByRole("list")).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([...EN_TEXT.pwa.iosDialog.steps]);
    expect(within(dialog).getByRole("button", { name: EN_TEXT.pwa.iosDialog.close })).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("clicar em Entendi ou fechar pelo navegador (Esc) devolve o foco ao botão que abriu", async () => {
    const user = userEvent.setup();
    render(<IosDialogHarness />);

    const trigger = screen.getByRole("button", { name: PT_BR_TEXT.pwa.installAction });
    await user.click(trigger);
    await user.click(screen.getByRole("button", { name: PT_BR_TEXT.pwa.iosDialog.close }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(trigger).toHaveFocus();

    await user.click(trigger);
    const dialog = screen.getByRole("dialog");
    act(() => {
      forceClose(dialog);
    });

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(trigger).toHaveFocus();
  });
});
