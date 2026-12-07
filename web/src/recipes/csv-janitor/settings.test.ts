import { describe, expect, it } from "vitest";

import { catalogVersion } from "../../test/catalog";
import { csvJanitorSettings } from "./settings";

const version = catalogVersion("csv-janitor");

describe("csvJanitorSettings", () => {
  it("defaults do catálogo viram os valores iniciais do formulário", () => {
    expect(csvJanitorSettings(version)?.defaults).toEqual({
      input_delimiter: ",",
      input_encoding: "utf-8",
      output_delimiter: ",",
      output_bom: false,
      trim_columns: "",
      collapse_whitespace_columns: "",
      case_rules: [],
      filters: [],
      deduplicate_by: "",
      deduplicate_normalized: false,
      output_columns: "",
      formula_guard: "none",
      sort_by: [],
      rename_columns: [],
      drop_empty_columns: false,
      fill_short_rows: false,
    });
  });

  it("listas, ordenação, renomeação e linhas dos defaults viram texto e linhas do formulário", () => {
    const settings = csvJanitorSettings({
      ...version,
      defaults: {
        ...version.defaults,
        input_delimiter: ";",
        trim_columns: ["a", "b"],
        input_encoding: "windows-1252",
        output_bom: true,
        collapse_whitespace_columns: ["obs"],
        output_columns: ["c"],
        case_rules: [{ column: "nome", mode: "upper" }],
        filters: [{ column: "status", op: "is_empty", value: null }],
        sort_by: [{ column: "valor", direction: "desc", numeric: true }],
        rename_columns: { nome: "nome_completo" },
        drop_empty_columns: true,
        fill_short_rows: true,
        deduplicate_normalized: true,
      },
    });

    expect(settings?.defaults).toMatchObject({
      input_delimiter: ";",
      trim_columns: "a\nb",
      input_encoding: "windows-1252",
      output_bom: true,
      collapse_whitespace_columns: "obs",
      output_columns: "c",
      case_rules: [{ column: "nome", mode: "upper" }],
      filters: [{ column: "status", op: "is_empty", value: "" }],
      sort_by: [{ column: "valor", direction: "desc", numeric: true }],
      rename_columns: [{ from: "nome", to: "nome_completo" }],
      drop_empty_columns: true,
      fill_short_rows: true,
      deduplicate_normalized: true,
    });
  });

  it("limites: colunas da tabela e máximos de filtros e ordenação do schema", () => {
    expect(csvJanitorSettings(version)?.limits).toEqual({
      maxColumns: 100,
      maxFilters: 5,
      maxSortKeys: 3,
    });
  });

  it("os limites seguem o catálogo", () => {
    const settings = csvJanitorSettings({
      ...version,
      limits: { ...version.limits, columns: 7 },
      parameters_schema: {
        properties: { filters: { maxItems: 2 }, sort_by: { maxItems: 1 } },
      },
    });

    expect(settings?.limits).toEqual({ maxColumns: 7, maxFilters: 2, maxSortKeys: 1 });
  });

  it.each([
    ["delimitador desconhecido", { defaults: { ...version.defaults, input_delimiter: "|" } }],
    ["default ausente", { defaults: { input_delimiter: "," } }],
    ["codificação desconhecida", { defaults: { ...version.defaults, input_encoding: "ascii" } }],
    // v1 e v2 não trazem os defaults da v3: o formulário v3 não abre sobre elas diretamente.
    ["defaults da v1/v2", { defaults: { ...version.defaults, sort_by: undefined } }],
    ["sem limite de colunas", { limits: { max_inputs: 5 } }],
    ["schema sem filters", { parameters_schema: { properties: { sort_by: { maxItems: 3 } } } }],
    ["schema sem sort_by", { parameters_schema: { properties: { filters: { maxItems: 5 } } } }],
    [
      "máximo de filtros zero",
      { parameters_schema: { properties: { filters: { maxItems: 0 }, sort_by: { maxItems: 3 } } } },
    ],
  ])("catálogo incompatível (%s) → null", (_, override) => {
    expect(csvJanitorSettings({ ...version, ...override })).toBeNull();
  });
});
