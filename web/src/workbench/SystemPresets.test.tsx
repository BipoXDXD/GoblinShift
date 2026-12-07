import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SystemPreset } from "../catalog/api";
import { setLocale } from "../i18n/locale";
import { axeViolations } from "../test/axe";
import { catalogVersion } from "../test/catalog";
import { SystemPresets } from "./SystemPresets";

const PRESETS: readonly SystemPreset[] = catalogVersion("image-forge").system_presets;
const MEDIA_MILL_PRESETS: readonly SystemPreset[] = catalogVersion("media-mill").system_presets;

afterEach(async () => {
  await setLocale("pt-BR");
});

describe("SystemPresets", () => {
  it("uma linha de botões com o título e a dica", () => {
    render(<SystemPresets presets={PRESETS} onApply={vi.fn()} />);

    const group = screen.getByRole("group", { name: "Ajustes prontos" });
    expect(group).toHaveAccessibleDescription(
      "Preenchem o formulário; você pode mudar antes de executar.",
    );
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Web 1600",
      "E-mail 1024",
      "Redes 1080",
      "AVIF 1600",
    ]);
  });

  it("mostra os 4 ajustes prontos do Media Mill v3 em PT-BR e EN", async () => {
    const { rerender } = render(<SystemPresets presets={MEDIA_MILL_PRESETS} onApply={vi.fn()} />);

    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Podcast MP3 mono",
      "Grade 3x3 WebP",
      "Clipe WebM 720p",
      "Áudio FLAC sem perdas",
    ]);

    await setLocale("en");
    rerender(<SystemPresets presets={MEDIA_MILL_PRESETS} onApply={vi.fn()} />);

    expect(screen.getByRole("group", { name: "Quick presets" })).toBeVisible();
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Mono MP3 podcast",
      "3x3 WebP storyboard",
      "720p WebM clip",
      "Lossless FLAC audio",
    ]);
  });

  it("clicar entrega o ajuste escolhido", async () => {
    const onApply = vi.fn<(preset: SystemPreset) => void>();
    const user = userEvent.setup();
    render(<SystemPresets presets={PRESETS} onApply={onApply} />);

    await user.click(screen.getByRole("button", { name: "Redes 1080" }));

    expect(onApply).toHaveBeenCalledExactlyOnceWith(PRESETS[2]);
  });

  it("sem ajustes, não mostra nada", () => {
    const { container } = render(<SystemPresets presets={[]} onApply={vi.fn()} />);

    expect(container).toBeEmptyDOMElement();
  });

  it("não tem violações do axe", async () => {
    render(<SystemPresets presets={PRESETS} onApply={vi.fn()} />);

    expect(await axeViolations(document.body)).toEqual([]);
  });
});
