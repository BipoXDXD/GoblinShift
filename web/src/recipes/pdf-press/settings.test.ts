import { describe, expect, it } from "vitest";

import { catalogVersion } from "../../test/catalog";
import { pdfPressSettings } from "./settings";

const version = catalogVersion("pdf-press");

describe("pdfPressSettings", () => {
  it("defaults e tetos da v3 vêm do catálogo", () => {
    expect(version.version).toBe(3);
    expect(pdfPressSettings(version)).toEqual({
      defaults: {
        operation: "merge",
        split_mode: "pages",
        pages_per_document: "1",
        split_ranges: "",
        rotation: 0,
        compression: "none",
        strip_metadata: true,
        cards: [],
      },
      limits: { maxPages: 200, maxRanges: 400, maxSplitRanges: 200, maxOutputPages: 400 },
    });
  });

  it("preset v1/v2 sobre os defaults da v3 abre com as opções novas no default", () => {
    const v1Preset = { operation: "split", pages_per_document: 5 };

    expect(
      pdfPressSettings({ ...version, defaults: { ...version.defaults, ...v1Preset } })?.defaults,
    ).toEqual({
      operation: "split",
      split_mode: "pages",
      pages_per_document: "5",
      split_ranges: "",
      rotation: 0,
      compression: "none",
      strip_metadata: true,
      cards: [],
    });
  });

  it("preset v3 com split_ranges abre no modo de intervalos", () => {
    const settings = pdfPressSettings({
      ...version,
      defaults: {
        ...version.defaults,
        operation: "split",
        split_ranges: [
          { first_page: 1, last_page: 3 },
          { first_page: 8, last_page: null },
        ],
      },
    });

    expect(settings?.defaults).toMatchObject({
      operation: "split",
      split_mode: "ranges",
      split_ranges: "1-3, 8-",
    });
  });

  it.each([
    ["operação desconhecida", { defaults: { ...version.defaults, operation: "rotate" } }],
    ["seleção já preenchida", { defaults: { ...version.defaults, select: [] } }],
    ["rotação fora dos ângulos", { defaults: { ...version.defaults, rotation: 45 } }],
    ["compressão desconhecida", { defaults: { ...version.defaults, compression: "lossy" } }],
    [
      "catálogo da v1/v2, sem split_ranges",
      {
        defaults: {
          operation: "merge",
          pages_per_document: 1,
          select: null,
          rotation: 0,
          compression: "none",
          strip_metadata: true,
        },
      },
    ],
    ["schema sem máximo do grupo", { parameters_schema: { properties: {} } }],
    ["limites sem o teto de saída", { limits: {} }],
  ])("catálogo incompatível (%s) → null", (_, override) => {
    expect(pdfPressSettings({ ...version, ...override })).toBeNull();
  });
});
