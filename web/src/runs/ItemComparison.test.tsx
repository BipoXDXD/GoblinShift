import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { setLocale } from "../i18n/locale";
import { axeViolations } from "../test/axe";
import { ItemComparison } from "./ItemComparison";

describe("ItemComparison", () => {
  afterEach(async () => {
    await setLocale("pt-BR");
  });
  it("mostra o delta % menor com tokens semânticos de pátina quando o tamanho reduz", async () => {
    const { container } = render(
      <ItemComparison
        comparison={{
          kind: "image",
          width_before: 2400,
          height_before: 1200,
          width_after: 1600,
          height_after: 800,
          format_before: "mpo",
          format_after: "jpeg",
          bytes_before: 5_242_880,
          bytes_after: 838_861,
        }}
      />,
    );

    const group = screen.getByRole("group", { name: "Antes e depois" });
    const badge = within(group).getByText("84% menor");
    expect(badge).toHaveClass("bg-success-bg", "text-success-fg", "tabular-nums");
    expect(await axeViolations(container)).toEqual([]);
  });

  it("mostra o delta % maior com tokens semânticos de âmbar quando o tamanho aumenta", async () => {
    const { container } = render(
      <ItemComparison
        comparison={{
          kind: "image",
          width_before: 800,
          height_before: 600,
          width_after: 800,
          height_after: 600,
          format_before: "jpeg",
          format_after: "png",
          bytes_before: 100_000,
          bytes_after: 120_000,
        }}
      />,
    );

    const badge = screen.getByText("20% maior");
    expect(badge).toHaveClass("bg-warning-bg", "text-warning-fg", "tabular-nums");
    expect(await axeViolations(container)).toEqual([]);
  });

  it("omite o selo de delta quando o tamanho é igual, zero na origem ou ausente", () => {
    const { rerender } = render(
      <ItemComparison
        comparison={{
          kind: "image",
          width_before: 800,
          height_before: 600,
          width_after: 800,
          height_after: 600,
          format_before: "png",
          format_after: "png",
          bytes_before: 10_000,
          bytes_after: 10_000,
        }}
      />,
    );

    expect(screen.queryByText(/% (menor|maior)/)).toBeNull();

    rerender(
      <ItemComparison
        comparison={{
          kind: "pdf",
          pages_before: 3,
          pages_after: 3,
          bytes_before: 0,
          bytes_after: 100,
        }}
      />,
    );

    expect(screen.queryByText(/% (menor|maior)/)).toBeNull();
  });

  it("não renderiza nada quando mídia não tem dimensões nem áudio", () => {
    const { container } = render(
      <ItemComparison
        comparison={{
          kind: "media",
          width_before: 1920,
          height_before: 1080,
          width_after: null,
          height_after: null,
          audio_before: null,
          audio_after: null,
          duration_before_ms: null,
          duration_after_ms: null,
        }}
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it("traduz os selos % menor/% maior quando o idioma é en", async () => {
    await setLocale("en");
    const { rerender } = render(
      <ItemComparison
        comparison={{
          kind: "image",
          width_before: 2400,
          height_before: 1200,
          width_after: 1600,
          height_after: 800,
          format_before: "mpo",
          format_after: "jpeg",
          bytes_before: 5_242_880,
          bytes_after: 838_861,
        }}
      />,
    );

    expect(screen.getByText("84% smaller")).toBeVisible();

    rerender(
      <ItemComparison
        comparison={{
          kind: "image",
          width_before: 800,
          height_before: 600,
          width_after: 800,
          height_after: 600,
          format_before: "jpeg",
          format_after: "png",
          bytes_before: 100_000,
          bytes_after: 120_000,
        }}
      />,
    );

    expect(screen.getByText("20% larger")).toBeVisible();
  });

  it("mostra AVIF na comparação de formato", () => {
    render(
      <ItemComparison
        comparison={{
          kind: "image",
          width_before: 1600,
          height_before: 900,
          width_after: 1600,
          height_after: 900,
          format_before: "jpeg",
          format_after: "avif",
          bytes_before: 500_000,
          bytes_after: 150_000,
        }}
      />,
    );

    expect(screen.getByText("AVIF")).toBeInTheDocument();
  });
});
