import { z } from "zod";

import type { CatalogVersion } from "../../catalog/api";
import {
  CASE_MODES,
  DELIMITERS,
  ENCODINGS,
  FILTER_OPS,
  FORMULA_GUARDS,
  SORT_DIRECTIONS,
  type CsvJanitorFormValues,
  type CsvJanitorLimits,
} from "./schema";

/** Valores iniciais e limites do formulário, lidos da versão no catálogo (GET /catalog). */
export interface CsvJanitorSettings {
  readonly defaults: CsvJanitorFormValues;
  readonly limits: CsvJanitorLimits;
}

const columns = z.array(z.string());

const defaultsSchema = z.object({
  input_delimiter: z.enum(DELIMITERS),
  input_encoding: z.enum(ENCODINGS),
  output_delimiter: z.enum(DELIMITERS),
  output_bom: z.boolean(),
  trim_columns: columns,
  collapse_whitespace_columns: columns,
  case_rules: z.array(z.object({ column: z.string(), mode: z.enum(CASE_MODES) })),
  filters: z.array(
    z.object({ column: z.string(), op: z.enum(FILTER_OPS), value: z.string().nullable() }),
  ),
  deduplicate_by: columns,
  deduplicate_normalized: z.boolean(),
  output_columns: columns.nullable(),
  formula_guard: z.enum(FORMULA_GUARDS),
  sort_by: z.array(
    z.object({
      column: z.string(),
      direction: z.enum(SORT_DIRECTIONS),
      numeric: z.boolean(),
    }),
  ),
  rename_columns: z.record(z.string(), z.string()),
  drop_empty_columns: z.boolean(),
  fill_short_rows: z.boolean(),
});

// Uma configuração não referencia mais colunas do que uma tabela pode ter (1.7); o máximo de
// filtros e de ordenações só existe no schema dos parâmetros.
const limitsSchema = z.object({ columns: z.int().positive() });
const schemaBounds = z.object({
  properties: z.object({
    filters: z.object({ maxItems: z.int().positive() }),
    sort_by: z.object({ maxItems: z.int().positive() }),
  }),
});

/** `null` quando o catálogo não traz a versão no formato que este formulário conhece. */
export function csvJanitorSettings(
  version: Pick<CatalogVersion, "defaults" | "limits" | "parameters_schema">,
): CsvJanitorSettings | null {
  const defaults = defaultsSchema.safeParse(version.defaults);
  const limits = limitsSchema.safeParse(version.limits);
  const bounds = schemaBounds.safeParse(version.parameters_schema);
  if (!defaults.success || !limits.success || !bounds.success) {
    return null;
  }
  return {
    defaults: formValuesOf(defaults.data),
    limits: {
      maxColumns: limits.data.columns,
      maxFilters: bounds.data.properties.filters.maxItems,
      maxSortKeys: bounds.data.properties.sort_by.maxItems,
    },
  };
}

function formValuesOf(defaults: z.infer<typeof defaultsSchema>): CsvJanitorFormValues {
  return {
    input_delimiter: defaults.input_delimiter,
    input_encoding: defaults.input_encoding,
    output_delimiter: defaults.output_delimiter,
    output_bom: defaults.output_bom,
    trim_columns: defaults.trim_columns.join("\n"),
    collapse_whitespace_columns: defaults.collapse_whitespace_columns.join("\n"),
    case_rules: defaults.case_rules.map((rule, index) => ({
      key: `default-${String(index)}`,
      ...rule,
    })),
    filters: defaults.filters.map((filter, index) => ({
      key: `default-${String(index)}`,
      ...filter,
      value: filter.value ?? "",
    })),
    deduplicate_by: defaults.deduplicate_by.join("\n"),
    deduplicate_normalized: defaults.deduplicate_normalized,
    output_columns: (defaults.output_columns ?? []).join("\n"),
    formula_guard: defaults.formula_guard,
    sort_by: defaults.sort_by.map((item, index) => ({
      key: `default-${String(index)}`,
      ...item,
    })),
    rename_columns: Object.entries(defaults.rename_columns).map(([from, to], index) => ({
      key: `default-${String(index)}`,
      from,
      to,
    })),
    drop_empty_columns: defaults.drop_empty_columns,
    fill_short_rows: defaults.fill_short_rows,
  };
}
