import { describe, expect, it } from "vitest";

import { catalogVersion } from "../../test/catalog";
import { downloadsDetoxSettings } from "./settings";

const version = catalogVersion("downloads-detox");

describe("downloadsDetoxSettings", () => {
  it("defaults e máximos vêm do catálogo", () => {
    expect(downloadsDetoxSettings(version)).toEqual({
      defaults: {
        deduplicate: true,
        group_by: "kind",
        name_mode: "preserve",
        name_prefix: "file",
        name_case: "preserve",
        name_template: "",
      },
      limits: { maxPrefixChars: 40, maxTemplateChars: 80 },
    });
  });

  it("os valores seguem o catálogo", () => {
    const settings = downloadsDetoxSettings({
      ...version,
      defaults: {
        ...version.defaults,
        group_by: "none",
        name_prefix: "doc",
        name_case: "slug",
        name_template: "{index}-{name}",
      },
      parameters_schema: {
        properties: {
          name_prefix: { maxLength: 12 },
          name_template: { anyOf: [{ type: "string", maxLength: 60 }, { type: "null" }] },
        },
      },
    });

    expect(settings?.defaults).toMatchObject({
      group_by: "none",
      name_prefix: "doc",
      name_case: "slug",
      name_template: "{index}-{name}",
    });
    expect(settings?.limits).toEqual({ maxPrefixChars: 12, maxTemplateChars: 60 });
  });

  it.each([
    ["agrupamento desconhecido", { defaults: { ...version.defaults, group_by: "date" } }],
    ["padronização desconhecida", { defaults: { ...version.defaults, name_case: "camel" } }],
    ["default ausente", { defaults: { deduplicate: true } }],
    [
      "schema sem maxLength",
      {
        parameters_schema: {
          properties: {
            name_prefix: {},
            name_template: { anyOf: [{ type: "string", maxLength: 80 }, { type: "null" }] },
          },
        },
      },
    ],
    [
      "maxLength zero",
      {
        parameters_schema: {
          properties: {
            name_prefix: { maxLength: 0 },
            name_template: { anyOf: [{ type: "string", maxLength: 80 }, { type: "null" }] },
          },
        },
      },
    ],
  ])("catálogo incompatível (%s) → null", (_, override) => {
    expect(downloadsDetoxSettings({ ...version, ...override })).toBeNull();
  });
});
