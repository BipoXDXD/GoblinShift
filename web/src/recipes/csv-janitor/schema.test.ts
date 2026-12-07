import { describe, expect, expectTypeOf, it } from "vitest";

import type { RecipeParameters } from "../types";
import type {
  CASE_MODES,
  DELIMITERS,
  ENCODINGS,
  FILTER_OPS,
  FORMULA_GUARDS,
  SORT_DIRECTIONS,
} from "./schema";
import {
  csvJanitorField,
  parseCsvJanitor as parseWithLimits,
  type CsvJanitorFormValues,
  type CsvJanitorLimits,
} from "./schema";

type Parameters = RecipeParameters<"csv-janitor">;

const LIMITS: CsvJanitorLimits = { maxColumns: 100, maxFilters: 5, maxSortKeys: 3 };
const MAX_LIST_COLUMNS = LIMITS.maxColumns;
const MAX_FILTERS = LIMITS.maxFilters;
const MAX_SORT_KEYS = LIMITS.maxSortKeys;

const DEFAULT_VALUES: CsvJanitorFormValues = {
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
};

function values(overrides: Partial<CsvJanitorFormValues> = {}): CsvJanitorFormValues {
  return { ...DEFAULT_VALUES, ...overrides };
}

function parseCsvJanitor(formValues: CsvJanitorFormValues) {
  return parseWithLimits(formValues, LIMITS);
}

function lines(count: number): string {
  return Array.from({ length: count }, (_, index) => `coluna${String(index)}`).join("\n");
}

function parametersOf(draft: ReturnType<typeof parseCsvJanitor>) {
  if (!draft.ok) {
    throw new Error(`rascunho inválido: ${JSON.stringify(draft.issues)}`);
  }
  return draft.command.parameters;
}

function issuesOf(draft: ReturnType<typeof parseCsvJanitor>) {
  if (draft.ok) {
    throw new Error("rascunho deveria ser inválido");
  }
  return draft.issues;
}

describe("constantes espelham os tipos gerados", () => {
  it("cobrem cada união da spec", () => {
    expectTypeOf<(typeof DELIMITERS)[number]>().toEqualTypeOf<
      NonNullable<Parameters["input_delimiter"]>
    >();
    expectTypeOf<(typeof ENCODINGS)[number]>().toEqualTypeOf<
      NonNullable<Parameters["input_encoding"]>
    >();
    expectTypeOf<(typeof FORMULA_GUARDS)[number]>().toEqualTypeOf<
      NonNullable<Parameters["formula_guard"]>
    >();
    expectTypeOf<(typeof CASE_MODES)[number]>().toEqualTypeOf<
      NonNullable<Parameters["case_rules"]>[number]["mode"]
    >();
    expectTypeOf<(typeof FILTER_OPS)[number]>().toEqualTypeOf<
      NonNullable<Parameters["filters"]>[number]["op"]
    >();
    expectTypeOf<(typeof SORT_DIRECTIONS)[number]>().toEqualTypeOf<
      NonNullable<NonNullable<Parameters["sort_by"]>[number]["direction"]>
    >();
  });
});

describe("parseCsvJanitor", () => {
  it("os defaults viram um comando válido e explícito", () => {
    const draft = parseCsvJanitor(DEFAULT_VALUES);

    expect(draft).toEqual({
      ok: true,
      command: {
        recipe_id: "csv-janitor",
        recipe_version: 3,
        parameters: {
          input_delimiter: ",",
          input_encoding: "utf-8",
          output_delimiter: ",",
          output_bom: false,
          trim_columns: [],
          collapse_whitespace_columns: [],
          case_rules: [],
          filters: [],
          deduplicate_by: [],
          deduplicate_normalized: false,
          output_columns: null,
          formula_guard: "none",
          sort_by: [],
          rename_columns: {},
          drop_empty_columns: false,
          fill_short_rows: false,
        },
      },
    });
  });

  it("monta o comando v3 com codificação, BOM e colapso", () => {
    const draft = parseCsvJanitor(
      values({
        input_encoding: "windows-1252",
        output_bom: true,
        collapse_whitespace_columns: "nome\nendereço",
      }),
    );

    expect(draft).toEqual({
      ok: true,
      command: {
        recipe_id: "csv-janitor",
        recipe_version: 3,
        parameters: expect.objectContaining({
          input_encoding: "windows-1252",
          output_bom: true,
          collapse_whitespace_columns: ["nome", "endereço"],
        }) as unknown,
      },
    });
  });

  it("colapso acima do máximo de colunas aponta o campo", () => {
    const issues = issuesOf(
      parseCsvJanitor(values({ collapse_whitespace_columns: lines(MAX_LIST_COLUMNS + 1) })),
    );

    expect(issues.map((issue) => issue.fieldId)).toEqual([
      "csv-janitor-collapse_whitespace_columns",
    ]);
  });

  it("listas de colunas: uma por linha, sem linhas em branco, texto preservado", () => {
    const parameters = parametersOf(
      parseCsvJanitor(values({ trim_columns: " nome \r\n\n  \nemail", deduplicate_by: "id" })),
    );

    expect(parameters.trim_columns).toEqual([" nome ", "email"]);
    expect(parameters.deduplicate_by).toEqual(["id"]);
  });

  it("colunas finais vazias viram null (todas, na ordem original)", () => {
    expect(
      parametersOf(parseCsvJanitor(values({ output_columns: "\n" }))).output_columns,
    ).toBeNull();
  });

  it("colunas finais preenchidas viram a lista", () => {
    expect(
      parametersOf(parseCsvJanitor(values({ output_columns: "b\na" }))).output_columns,
    ).toEqual(["b", "a"]);
  });

  it.each([
    ["no máximo", MAX_LIST_COLUMNS, true],
    ["acima do máximo", MAX_LIST_COLUMNS + 1, false],
  ])("lista de colunas %s", (_label, count, valid) => {
    expect(parseCsvJanitor(values({ trim_columns: lines(count) })).ok).toBe(valid);
  });

  it("acima do máximo aponta o campo", () => {
    const issues = issuesOf(
      parseCsvJanitor(values({ output_columns: lines(MAX_LIST_COLUMNS + 1) })),
    );

    expect(issues.map((issue) => issue.fieldId)).toEqual(["csv-janitor-output_columns"]);
    expect(issues[0]?.message).toBe("Informe no máximo 100 colunas.");
  });

  it("filtro is_empty vai sem valor; os outros levam o texto, mesmo vazio", () => {
    const parameters = parametersOf(
      parseCsvJanitor(
        values({
          filters: [
            { key: "a", column: "status", op: "is_empty", value: "ignorado" },
            { key: "b", column: "status", op: "eq", value: "" },
          ],
        }),
      ),
    );

    expect(parameters.filters).toEqual([
      { column: "status", op: "is_empty", value: null },
      { column: "status", op: "eq", value: "" },
    ]);
  });

  it("regras de caixa saem sem a chave da linha", () => {
    const parameters = parametersOf(
      parseCsvJanitor(values({ case_rules: [{ key: "k", column: "nome", mode: "upper" }] })),
    );

    expect(parameters.case_rules).toEqual([{ column: "nome", mode: "upper" }]);
  });

  it("linha sem coluna aponta o campo da linha", () => {
    const issues = issuesOf(
      parseCsvJanitor(
        values({
          case_rules: [
            { key: "a", column: "nome", mode: "lower" },
            { key: "b", column: "", mode: "upper" },
          ],
        }),
      ),
    );

    expect(issues).toEqual([
      {
        fieldId: "csv-janitor-case_rules-1-column",
        label: "Regras de caixa, coluna (linha 2)",
        message: "Informe a coluna.",
      },
    ]);
  });

  it("duas linhas de filtro sem coluna citam a linha de cada uma", () => {
    const issues = issuesOf(
      parseCsvJanitor(
        values({
          filters: [
            { key: "a", column: "", op: "eq", value: "x" },
            { key: "b", column: "", op: "eq", value: "y" },
          ],
        }),
      ),
    );

    expect(issues).toEqual([
      {
        fieldId: "csv-janitor-filters-0-column",
        label: "Filtros, coluna (linha 1)",
        message: "Informe a coluna.",
      },
      {
        fieldId: "csv-janitor-filters-1-column",
        label: "Filtros, coluna (linha 2)",
        message: "Informe a coluna.",
      },
    ]);
  });

  it("filtros demais apontam o botão de adicionar, com o nome do grupo", () => {
    const filters = Array.from({ length: MAX_FILTERS + 1 }, (_, index) => ({
      key: String(index),
      column: "c",
      op: "ne" as const,
      value: "x",
    }));

    expect(issuesOf(parseCsvJanitor(values({ filters })))).toEqual([
      {
        fieldId: "csv-janitor-filters-adicionar",
        label: "Filtros",
        message: "Use no máximo 5 linhas.",
      },
    ]);
  });

  it("lista de colunas longa demais cita o campo", () => {
    expect(
      issuesOf(parseCsvJanitor(values({ output_columns: lines(MAX_LIST_COLUMNS + 1) }))),
    ).toEqual([
      {
        fieldId: "csv-janitor-output_columns",
        label: "Colunas finais, na ordem",
        message: "Informe no máximo 100 colunas.",
      },
    ]);
  });

  it.each([
    [MAX_FILTERS, true],
    [MAX_FILTERS + 1, false],
  ])("%i filtros", (count, valid) => {
    const filters = Array.from({ length: count }, (_, index) => ({
      key: String(index),
      column: "c",
      op: "ne" as const,
      value: "x",
    }));

    expect(parseCsvJanitor(values({ filters })).ok).toBe(valid);
  });

  it("monta sort_by, rename_columns, drop_empty_columns, fill_short_rows e deduplicate_normalized", () => {
    const parameters = parametersOf(
      parseCsvJanitor(
        values({
          deduplicate_by: "email",
          deduplicate_normalized: true,
          drop_empty_columns: true,
          fill_short_rows: true,
          sort_by: [
            { key: "s1", column: "valor", direction: "desc", numeric: true },
            { key: "s2", column: "nome", direction: "asc", numeric: false },
          ],
          rename_columns: [
            { key: "r1", from: "nome", to: "nome_completo" },
            { key: "r2", from: "email", to: "contato" },
          ],
        }),
      ),
    );

    expect(parameters).toMatchObject({
      deduplicate_by: ["email"],
      deduplicate_normalized: true,
      drop_empty_columns: true,
      fill_short_rows: true,
      sort_by: [
        { column: "valor", direction: "desc", numeric: true },
        { column: "nome", direction: "asc", numeric: false },
      ],
      rename_columns: { nome: "nome_completo", email: "contato" },
    });
  });

  it("com deduplicate_by vazio, deduplicate_normalized vai como false", () => {
    const parameters = parametersOf(
      parseCsvJanitor(values({ deduplicate_by: "  \n ", deduplicate_normalized: true })),
    );

    expect(parameters.deduplicate_normalized).toBe(false);
  });

  it("sort_by recusa coluna repetida e limite acima de maxSortKeys", () => {
    expect(
      issuesOf(
        parseCsvJanitor(
          values({
            sort_by: [
              { key: "a", column: "nome", direction: "asc", numeric: false },
              { key: "b", column: "nome", direction: "desc", numeric: true },
            ],
          }),
        ),
      ),
    ).toEqual([
      {
        fieldId: "csv-janitor-sort_by-1-column",
        label: "Ordenar linhas por, coluna (linha 2)",
        message: "Esta coluna já está na lista de ordenação.",
      },
    ]);

    const tooMany = Array.from({ length: MAX_SORT_KEYS + 1 }, (_, index) => ({
      key: String(index),
      column: `col${String(index)}`,
      direction: "asc" as const,
      numeric: false,
    }));
    expect(issuesOf(parseCsvJanitor(values({ sort_by: tooMany })))).toEqual([
      {
        fieldId: "csv-janitor-sort_by-adicionar",
        label: "Ordenar linhas por",
        message: "Use no máximo 3 linhas.",
      },
    ]);
  });

  it("rename_columns recusa origem repetida, destino repetido e colisão com output_columns", () => {
    expect(
      issuesOf(
        parseCsvJanitor(
          values({
            rename_columns: [
              { key: "a", from: "x", to: "y" },
              { key: "b", from: "x", to: "z" },
            ],
          }),
        ),
      ),
    ).toEqual([
      {
        fieldId: "csv-janitor-rename_columns-1-from",
        label: "Renomear colunas, nome atual (linha 2)",
        message: "Esta coluna de origem já foi renomeada.",
      },
    ]);

    expect(
      issuesOf(
        parseCsvJanitor(
          values({
            rename_columns: [
              { key: "a", from: "x", to: "y" },
              { key: "b", from: "w", to: "y" },
            ],
          }),
        ),
      ),
    ).toEqual([
      {
        fieldId: "csv-janitor-rename_columns-1-to",
        label: "Renomear colunas, novo nome (linha 2)",
        message: "Já existe outra coluna com este novo nome.",
      },
    ]);

    expect(
      issuesOf(
        parseCsvJanitor(
          values({
            output_columns: "a\nb",
            rename_columns: [{ key: "r", from: "a", to: "b" }],
          }),
        ),
      ),
    ).toEqual([
      {
        fieldId: "csv-janitor-rename_columns-adicionar",
        label: "Renomear colunas",
        message: "A renomeação gera nomes repetidos nas colunas finais.",
      },
    ]);
  });
});

describe("parseCsvJanitor com outros limites do catálogo", () => {
  it("usa os máximos recebidos", () => {
    const limits: CsvJanitorLimits = { maxColumns: 2, maxFilters: 1, maxSortKeys: 1 };
    const filter = { key: "a", column: "c", op: "eq" as const, value: "x" };

    expect(parseWithLimits(values({ trim_columns: lines(2) }), limits).ok).toBe(true);
    expect(parseWithLimits(values({ trim_columns: lines(3) }), limits).ok).toBe(false);
    expect(parseWithLimits(values({ filters: [filter, { ...filter, key: "b" }] }), limits).ok).toBe(
      false,
    );
  });
});

describe("csvJanitorField", () => {
  it.each([
    [["input_delimiter"], "csv-janitor-input_delimiter", "Delimitador dos arquivos de entrada"],
    [["trim_columns", "3"], "csv-janitor-trim_columns", "Colunas sem espaços nas pontas"],
    [["input_encoding"], "csv-janitor-input_encoding", "Codificação dos arquivos de entrada"],
    [["output_bom"], "csv-janitor-output_bom", "Marcar a saída como UTF-8 para o Excel (BOM)"],
    // A API recusa coluna repetida no colapso com o caminho da lista: o erro cai no campo.
    [
      ["collapse_whitespace_columns", "1"],
      "csv-janitor-collapse_whitespace_columns",
      "Colunas com espaços internos juntados",
    ],
    [["output_columns"], "csv-janitor-output_columns", "Colunas finais, na ordem"],
    [["case_rules"], "csv-janitor-case_rules-adicionar", "Regras de caixa"],
    [
      ["case_rules", "2", "mode"],
      "csv-janitor-case_rules-2-mode",
      "Regras de caixa, modo (linha 3)",
    ],
    [["filters", 0, "value"], "csv-janitor-filters-0-value", "Filtros, valor (linha 1)"],
    [["filters", "0"], "csv-janitor-filters-0-op", "Filtros, condição (linha 1)"],
    [["filters", "0", "desconhecido"], "csv-janitor-filters-0-op", "Filtros, condição (linha 1)"],
    [["filters", "x"], "csv-janitor-filters-adicionar", "Filtros"],
    [["sort_by"], "csv-janitor-sort_by-adicionar", "Ordenar linhas por"],
    [
      ["sort_by", "1", "direction"],
      "csv-janitor-sort_by-1-direction",
      "Ordenar linhas por, ordem (linha 2)",
    ],
    [
      ["sort_by", "0", "numeric"],
      "csv-janitor-sort_by-0-numeric",
      "Ordenar linhas por, ordenar como número (linha 1)",
    ],
    [["rename_columns"], "csv-janitor-rename_columns-adicionar", "Renomear colunas"],
    [["rename_columns", "old"], "csv-janitor-rename_columns-adicionar", "Renomear colunas"],
    [
      ["rename_columns", "0", "from"],
      "csv-janitor-rename_columns-0-from",
      "Renomear colunas, nome atual (linha 1)",
    ],
    [
      ["rename_columns", "0", "to"],
      "csv-janitor-rename_columns-0-to",
      "Renomear colunas, novo nome (linha 1)",
    ],
    [
      ["drop_empty_columns"],
      "csv-janitor-drop_empty_columns",
      "Remover colunas inteiramente vazias",
    ],
    [
      ["fill_short_rows"],
      "csv-janitor-fill_short_rows",
      "Preencher linhas com menos colunas que o cabeçalho",
    ],
    [
      ["deduplicate_normalized"],
      "csv-janitor-deduplicate_normalized",
      "Comparar duplicatas ignorando maiúsculas e espaços nas pontas",
    ],
  ])("%j → %s (%s)", (path, fieldId, label) => {
    expect(csvJanitorField(path)).toEqual({ fieldId, label });
  });

  it.each([[[]], [["recipe_version"]], [["__proto__"]]])("caminho sem campo %j → null", (path) => {
    expect(csvJanitorField(path)).toBeNull();
  });
});
