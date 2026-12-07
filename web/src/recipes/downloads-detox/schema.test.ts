import { describe, expect, expectTypeOf, it } from "vitest";

import type { RecipeDraft, RecipeParameters } from "../types";
import type { GROUP_BY_OPTIONS, NAME_CASES, NAME_MODES } from "./schema";
import {
  downloadsDetoxField,
  parseDownloadsDetox,
  type DownloadsDetoxFormValues,
  type DownloadsDetoxSettings,
} from "./schema";

type Parameters = RecipeParameters<"downloads-detox">;

const SETTINGS: DownloadsDetoxSettings = {
  defaults: {
    deduplicate: true,
    group_by: "kind",
    name_mode: "preserve",
    name_prefix: "file",
    name_case: "preserve",
    name_template: "",
  },
  limits: { maxPrefixChars: 40, maxTemplateChars: 80 },
};

function values(overrides: Partial<DownloadsDetoxFormValues> = {}): DownloadsDetoxFormValues {
  return { ...SETTINGS.defaults, ...overrides };
}

const indexed = (name_prefix: string) => values({ name_mode: "indexed", name_prefix });

function parametersOf(draft: RecipeDraft<"downloads-detox">) {
  if (!draft.ok) {
    throw new Error(`rascunho inválido: ${JSON.stringify(draft.issues)}`);
  }
  return draft.command.parameters;
}

function issuesOf(draft: RecipeDraft<"downloads-detox">) {
  if (draft.ok) {
    throw new Error("rascunho deveria ser inválido");
  }
  return draft.issues;
}

describe("constantes espelham os tipos gerados", () => {
  it("cobrem cada união da spec", () => {
    expectTypeOf<(typeof GROUP_BY_OPTIONS)[number]>().toEqualTypeOf<
      NonNullable<Parameters["group_by"]>
    >();
    expectTypeOf<(typeof NAME_MODES)[number]>().toEqualTypeOf<
      NonNullable<Parameters["name_mode"]>
    >();
    expectTypeOf<(typeof NAME_CASES)[number]>().toEqualTypeOf<
      NonNullable<Parameters["name_case"]>
    >();
  });
});

describe("parseDownloadsDetox", () => {
  it("monta o comando v3", () => {
    const draft = parseDownloadsDetox(indexed("foto"), SETTINGS);

    expect(draft).toEqual({
      ok: true,
      command: {
        recipe_id: "downloads-detox",
        recipe_version: 3,
        parameters: {
          deduplicate: true,
          group_by: "kind",
          name_mode: "indexed",
          name_prefix: "foto",
          name_case: "preserve",
          name_template: null,
        },
      },
    });
  });

  it("com nomes preservados, o prefixo não vai (a API o recusa nesse modo)", () => {
    expect(parseDownloadsDetox(values({ name_prefix: "qualquer/coisa" }), SETTINGS)).toEqual({
      ok: true,
      command: {
        recipe_id: "downloads-detox",
        recipe_version: 3,
        parameters: {
          deduplicate: true,
          group_by: "kind",
          name_mode: "preserve",
          name_case: "preserve",
          name_template: null,
        },
      },
    });
  });

  it("com numeração, o prefixo vai junto e name_template sai null", () => {
    expect(
      parametersOf(
        parseDownloadsDetox(
          values({
            deduplicate: false,
            group_by: "none",
            name_mode: "indexed",
            name_case: "slug",
            name_template: "a/b",
          }),
          SETTINGS,
        ),
      ),
    ).toEqual({
      deduplicate: false,
      group_by: "none",
      name_mode: "indexed",
      name_prefix: "file",
      name_case: "slug",
      name_template: null,
    });
  });

  it.each([
    ["1 caractere", "a", true],
    ["no máximo", "x".repeat(40), true],
    ["acima do máximo", "x".repeat(41), false],
    ["ponto no meio", "foto.2026", true],
    ["espaço", "minhas fotos", true],
    ["acento", "fotografia-ção", true],
  ])("prefixo %s", (_, prefix, valid) => {
    expect(parseDownloadsDetox(indexed(prefix), SETTINGS).ok).toBe(valid);
  });

  it.each([
    ["vazio", "", "Informe o prefixo."],
    ["longo demais", "x".repeat(41), "Use no máximo 40 caracteres."],
    ["com barra", "a/b", "O prefixo não pode ter / nem \\."],
    ["com barra invertida", "a\\b", "O prefixo não pode ter / nem \\."],
    ["começando com ponto", ".oculto", "O prefixo não pode começar com ponto."],
    ["com controle", "a\u0000b", "O prefixo não pode ter caracteres invisíveis ou de controle."],
    [
      "com formato invisível",
      "a​b",
      "O prefixo não pode ter caracteres invisíveis ou de controle.",
    ],
  ])("prefixo %s é recusado no campo", (_, prefix, message) => {
    expect(issuesOf(parseDownloadsDetox(indexed(prefix), SETTINGS))).toEqual([
      { fieldId: "downloads-detox-name_prefix", label: "Prefixo da numeração", message },
    ]);
  });

  it("o máximo de caracteres segue o catálogo", () => {
    const settings = { ...SETTINGS, limits: { maxPrefixChars: 3, maxTemplateChars: 10 } };

    expect(parseDownloadsDetox(indexed("abc"), settings).ok).toBe(true);
    expect(parseDownloadsDetox(indexed("abcd"), settings).ok).toBe(false);
    expect(parseDownloadsDetox(values({ name_template: "{index}" }), settings).ok).toBe(true);
    expect(parseDownloadsDetox(values({ name_template: "x".repeat(11) }), settings).ok).toBe(false);
  });

  it("name_template aceita placeholders permitidos e recusa inválidos", () => {
    expect(
      parametersOf(
        parseDownloadsDetox(
          values({ name_case: "slug", name_template: "{kind}-{index}-{name}" }),
          SETTINGS,
        ),
      ),
    ).toMatchObject({ name_case: "slug", name_template: "{kind}-{index}-{name}" });

    for (const [template, message] of [
      ["x".repeat(81), "Use no máximo 80 caracteres no modelo."],
      ["pasta/arq", "O modelo não pode ter / nem \\."],
      ["..arq", "O modelo não pode conter “..”."],
      [".oculto", "O modelo não pode começar com ponto."],
      ["{outro}", "Use apenas os placeholders {index}, {name} e {kind}."],
      ["{index", "Feche todas as chaves no modelo de nome."],
    ] as const) {
      expect(issuesOf(parseDownloadsDetox(values({ name_template: template }), SETTINGS))).toEqual([
        {
          fieldId: "downloads-detox-name_template",
          label: "Modelo de nome personalizado",
          message,
        },
      ]);
    }
  });
});

describe("downloadsDetoxField", () => {
  it.each([
    [["deduplicate"], "downloads-detox-deduplicate", "Remover arquivos repetidos"],
    [["name_prefix"], "downloads-detox-name_prefix", "Prefixo da numeração"],
    [["name_case"], "downloads-detox-name_case", "Padronização dos nomes"],
    [["name_template"], "downloads-detox-name_template", "Modelo de nome personalizado"],
  ])("%j → %s (%s)", (path, fieldId, label) => {
    expect(downloadsDetoxField(path)).toEqual({ fieldId, label });
  });

  it.each([[[]], [["recipe_version"]], [["__proto__"]]])("caminho sem campo %j → null", (path) => {
    expect(downloadsDetoxField(path)).toBeNull();
  });
});
