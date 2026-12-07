import { z } from "zod";

import { formIssue, type FormField } from "../../components/a11y/ErrorSummary";
import { TEXT } from "../../text";
import type { RecipeDraft, RecipeParameters } from "../types";

// Formulário da variante csv-janitor v3 (os parâmetros de v1 e v2 abrem nele, sobre os defaults da
// v3). Tipos e opções vêm do código gerado da spec; defaults e limites, que o tipo não carrega,
// vêm de GET /catalog em tempo de execução (settings.ts).
type Parameters = RecipeParameters<"csv-janitor">;
type Delimiter = NonNullable<Parameters["input_delimiter"]>;
type InputEncoding = NonNullable<Parameters["input_encoding"]>;
type FormulaGuard = NonNullable<Parameters["formula_guard"]>;
type CaseRule = NonNullable<Parameters["case_rules"]>[number];
type Filter = NonNullable<Parameters["filters"]>[number];
type SortKey = NonNullable<Parameters["sort_by"]>[number];
type SortDirection = NonNullable<SortKey["direction"]>;

export const DELIMITERS = [",", ";", "\t"] as const satisfies readonly Delimiter[];
export const ENCODINGS = [
  "utf-8",
  "windows-1252",
  "latin-1",
] as const satisfies readonly InputEncoding[];
export const FORMULA_GUARDS = ["none", "tab_prefix"] as const satisfies readonly FormulaGuard[];
export const CASE_MODES = ["lower", "upper"] as const satisfies readonly CaseRule["mode"][];
export const FILTER_OPS = [
  "eq",
  "ne",
  "contains",
  "is_empty",
] as const satisfies readonly Filter["op"][];
export const SORT_DIRECTIONS = ["asc", "desc"] as const satisfies readonly SortDirection[];

export interface CsvJanitorLimits {
  /** Máximo de colunas em cada lista e de regras de caixa (as colunas de uma tabela, 1.7). */
  readonly maxColumns: number;
  readonly maxFilters: number;
  readonly maxSortKeys: number;
}

export interface CaseRuleRow {
  /** Identifica a linha na interface; não vai para a API. */
  readonly key: string;
  readonly column: string;
  readonly mode: CaseRule["mode"];
}

export interface FilterRow {
  readonly key: string;
  readonly column: string;
  readonly op: Filter["op"];
  /** Ignorado em `is_empty`. */
  readonly value: string;
}

export interface SortKeyRow {
  readonly key: string;
  readonly column: string;
  readonly direction: SortDirection;
  readonly numeric: boolean;
}

export interface RenameColumnRow {
  readonly key: string;
  readonly from: string;
  readonly to: string;
}

/** Valores do formulário com os nomes da API; listas de colunas são texto, uma por linha. */
export interface CsvJanitorFormValues {
  readonly input_delimiter: Delimiter;
  readonly input_encoding: InputEncoding;
  readonly output_delimiter: Delimiter;
  readonly output_bom: boolean;
  readonly trim_columns: string;
  readonly collapse_whitespace_columns: string;
  readonly case_rules: readonly CaseRuleRow[];
  readonly filters: readonly FilterRow[];
  readonly deduplicate_by: string;
  readonly deduplicate_normalized: boolean;
  readonly output_columns: string;
  readonly formula_guard: FormulaGuard;
  readonly sort_by: readonly SortKeyRow[];
  readonly rename_columns: readonly RenameColumnRow[];
  readonly drop_empty_columns: boolean;
  readonly fill_short_rows: boolean;
}

/** Indica se a deduplicação normalizada pode ser ligada (exige colunas em `deduplicate_by`). */
export function hasDeduplicateColumns(
  values: Pick<CsvJanitorFormValues, "deduplicate_by">,
): boolean {
  return splitColumnLines(values.deduplicate_by).length > 0;
}

const option = <T extends string>(values: readonly [T, ...T[]]) =>
  z.enum(values, { error: TEXT.recipeFields.invalidOption });

const columnName = () => z.string().min(1, { error: TEXT.csvJanitor.errors.columnRequired });
const newColumnName = () => z.string().min(1, { error: TEXT.csvJanitor.errors.newColumnRequired });

const columnList = (maxColumns: number) =>
  z
    .string()
    .transform(splitColumnLines)
    .pipe(
      z
        .array(z.string())
        .max(maxColumns, { error: TEXT.csvJanitor.errors.tooManyColumns(maxColumns) }),
    );

function caseRuleSchema() {
  return z
    .object({ column: columnName(), mode: option(CASE_MODES) })
    .transform(({ column, mode }): CaseRule => ({ column, mode }));
}

function filterSchema() {
  return z
    .object({ column: columnName(), op: option(FILTER_OPS), value: z.string() })
    .transform(({ column, op, value }): Filter => ({
      column,
      op,
      // A API recusa valor em is_empty e exige um (mesmo vazio) nos outros operadores.
      value: op === "is_empty" ? null : value,
    }));
}

function sortKeySchema() {
  return z
    .object({ column: columnName(), direction: option(SORT_DIRECTIONS), numeric: z.boolean() })
    .transform(
      ({
        column,
        direction,
        numeric,
      }): { column: string; direction: SortDirection; numeric: boolean } => ({
        column,
        direction,
        numeric,
      }),
    );
}

function renamePairSchema() {
  return z.object({ from: columnName(), to: newColumnName() });
}

function parametersSchema({
  maxColumns,
  maxFilters,
  maxSortKeys,
}: CsvJanitorLimits): z.ZodType<Required<Parameters>> {
  const errors = TEXT.csvJanitor.errors;
  return z
    .object({
      input_delimiter: option(DELIMITERS),
      input_encoding: option(ENCODINGS),
      output_delimiter: option(DELIMITERS),
      output_bom: z.boolean(),
      trim_columns: columnList(maxColumns),
      collapse_whitespace_columns: columnList(maxColumns),
      case_rules: z
        .array(caseRuleSchema())
        .max(maxColumns, { error: errors.tooManyRows(maxColumns) }),
      filters: z.array(filterSchema()).max(maxFilters, { error: errors.tooManyRows(maxFilters) }),
      deduplicate_by: columnList(maxColumns),
      deduplicate_normalized: z.boolean(),
      output_columns: columnList(maxColumns).transform((columns) =>
        columns.length === 0 ? null : columns,
      ),
      formula_guard: option(FORMULA_GUARDS),
      sort_by: z
        .array(sortKeySchema())
        .max(maxSortKeys, { error: errors.tooManyRows(maxSortKeys) }),
      rename_columns: z
        .array(renamePairSchema())
        .max(maxColumns, { error: errors.tooManyRows(maxColumns) }),
      drop_empty_columns: z.boolean(),
      fill_short_rows: z.boolean(),
    })
    .superRefine((parsed, context) => {
      checkDistinctSortColumns(parsed.sort_by, context);
      checkRenameColumns(parsed.rename_columns, parsed.output_columns, context);
    })
    .transform(({ rename_columns, ...rest }) => ({
      ...rest,
      rename_columns: Object.fromEntries(rename_columns.map(({ from, to }) => [from, to])),
    }));
}

function checkDistinctSortColumns(
  sortBy: readonly { readonly column: string }[],
  context: z.RefinementCtx,
): void {
  const seen = new Set<string>();
  sortBy.forEach((entry, index) => {
    if (seen.has(entry.column)) {
      context.addIssue({
        code: "custom",
        path: ["sort_by", index, "column"],
        message: TEXT.csvJanitor.errors.duplicateSortColumn,
      });
    } else {
      seen.add(entry.column);
    }
  });
}

function checkRenameColumns(
  rows: readonly { readonly from: string; readonly to: string }[],
  outputColumns: readonly string[] | null,
  context: z.RefinementCtx,
): void {
  const sources = new Set<string>();
  const targets = new Set<string>();
  let hasDuplicate = false;
  for (const [index, { from, to }] of rows.entries()) {
    if (sources.has(from)) {
      hasDuplicate = true;
      context.addIssue({
        code: "custom",
        path: ["rename_columns", index, "from"],
        message: TEXT.csvJanitor.errors.duplicateRenameSource,
      });
    } else {
      sources.add(from);
    }
    if (targets.has(to)) {
      hasDuplicate = true;
      context.addIssue({
        code: "custom",
        path: ["rename_columns", index, "to"],
        message: TEXT.csvJanitor.errors.duplicateRenameTarget,
      });
    } else {
      targets.add(to);
    }
  }
  if (hasDuplicate || outputColumns === null || rows.length === 0) {
    return;
  }
  const renameMap = new Map(rows.map(({ from, to }) => [from, to]));
  const projected = outputColumns.map((column) => renameMap.get(column) ?? column);
  if (new Set(projected).size < projected.length) {
    context.addIssue({
      code: "custom",
      path: ["rename_columns"],
      message: TEXT.csvJanitor.errors.renameOutputCollision,
    });
  }
}

/**
 * Valida o formulário e monta o comando com todos os parâmetros explícitos (1.3 / ADR 077), ou
 * devolve os erros já apontando o id de cada campo. Quando `deduplicate_by` está vazio,
 * `deduplicate_normalized` vai como `false` (o controle fica desabilitado).
 */
export function parseCsvJanitor(
  values: CsvJanitorFormValues,
  limits: CsvJanitorLimits,
): RecipeDraft<"csv-janitor"> {
  const effective: CsvJanitorFormValues = hasDeduplicateColumns(values)
    ? values
    : { ...values, deduplicate_normalized: false };
  const result = parametersSchema(limits).safeParse(effective);
  if (!result.success) {
    return {
      ok: false,
      issues: result.error.issues.map((issue) =>
        formIssue(csvJanitorField(issue.path.map(String)), issue.message),
      ),
    };
  }
  return {
    ok: true,
    command: { recipe_id: "csv-janitor", recipe_version: 3, parameters: result.data },
  };
}

const ID_PREFIX = "csv-janitor";
const T = TEXT.csvJanitor;
type SingleField = Exclude<
  keyof CsvJanitorFormValues,
  "case_rules" | "filters" | "sort_by" | "rename_columns"
>;
type RowPart = "column" | "mode" | "op" | "value" | "direction" | "numeric" | "from" | "to";

// Os mesmos rótulos do formulário (CsvJanitorFields): resolvidos em tempo de chamada para seguir troca de idioma.
function singleLabels(): Readonly<Record<SingleField, string>> {
  return {
    input_delimiter: T.inputDelimiter,
    input_encoding: T.inputEncoding,
    output_delimiter: T.outputDelimiter,
    output_bom: T.outputBom,
    trim_columns: T.trimColumns,
    collapse_whitespace_columns: T.collapseColumns,
    deduplicate_by: T.deduplicateBy,
    deduplicate_normalized: T.deduplicateNormalized,
    output_columns: T.outputColumns,
    formula_guard: T.formulaGuard,
    drop_empty_columns: T.dropEmptyColumns,
    fill_short_rows: T.fillShortRows,
  };
}
function rowPartLabel(part: RowPart, row: number): string {
  switch (part) {
    case "column":
      return T.column(row);
    case "mode":
      return T.mode(row);
    case "op":
      return T.op(row);
    case "value":
      return T.value(row);
    case "direction":
      return T.sortDirection(row);
    case "numeric":
      return T.sortNumeric(row);
    case "from":
      return T.renameFrom(row);
    case "to":
      return T.renameTo(row);
  }
}

interface RowList {
  readonly label: string;
  /** A primeira parte recebe o erro da linha inteira. */
  readonly parts: readonly [RowPart, ...RowPart[]];
}

function rowLists(): Readonly<Record<string, RowList>> {
  return {
    case_rules: { label: T.caseRules, parts: ["column", "mode"] },
    // Erro da linha inteira (por exemplo, valor incompatível com a condição) vai para a condição.
    filters: { label: T.filters, parts: ["op", "column", "value"] },
    sort_by: { label: T.sortBy, parts: ["column", "direction", "numeric"] },
    rename_columns: { label: T.renameColumns, parts: ["from", "to"] },
  };
}
const INDEX = /^\d+$/;

/**
 * Controle para um caminho de erro, relativo a `parameters` (do Zod ou do `errors[].field` do
 * servidor); `null` quando o caminho não é de um campo deste formulário. Nas linhas, o rótulo
 * leva o nome da lista: "Coluna (linha 1)" existe nas regras de caixa e nos filtros.
 */
export function csvJanitorField(path: readonly (string | number)[]): FormField | null {
  const [field, index, part] = path.map(String);
  if (field === undefined) {
    return null;
  }
  const singles = singleLabels();
  if (isSingleField(field, singles)) {
    return { fieldId: singleFieldId(field), label: singles[field] };
  }
  const lists = rowLists();
  const list = Object.hasOwn(lists, field) ? lists[field] : undefined;
  if (list === undefined) {
    return null;
  }
  if (index === undefined || !INDEX.test(index)) {
    return { fieldId: addButtonId(field), label: list.label };
  }
  const target = list.parts.find((candidate) => candidate === part) ?? list.parts[0];
  const row = Number(index);
  return {
    fieldId: rowFieldId(field, row, target),
    label: T.inRow(list.label, rowPartLabel(target, row + 1)),
  };
}

function isSingleField(
  field: string,
  singles: Readonly<Record<SingleField, string>>,
): field is SingleField {
  return Object.hasOwn(singles, field);
}

export function addButtonId(listField: string): string {
  return `${ID_PREFIX}-${listField}-adicionar`;
}

export function rowFieldId(listField: string, index: number, part: string): string {
  return `${ID_PREFIX}-${listField}-${String(index)}-${part}`;
}

export function singleFieldId(field: keyof CsvJanitorFormValues): string {
  return `${ID_PREFIX}-${field}`;
}

function splitColumnLines(text: string): string[] {
  // Só descarta linhas em branco: espaços num nome de coluna fazem parte dele.
  return text
    .split("\n")
    .map((line) => line.replace(/\r$/, ""))
    .filter((line) => line.trim() !== "");
}
