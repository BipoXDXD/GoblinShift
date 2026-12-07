import { describe, expect, it } from "vitest";

import { catalogVersion } from "../test/catalog";
import {
  acceptsSource,
  findRecipe,
  RECIPE_LIST,
  recipesAccepting,
  withoutUploadBoundParameters,
  type RecipeModule,
} from "./registry";

describe("findRecipe", () => {
  it.each([
    ["csv-janitor", "CSV Janitor"],
    ["image-forge", "Image Forge"],
    ["downloads-detox", "Downloads Detox"],
    ["pdf-press", "PDF Press"],
    ["media-mill", "Media Mill"],
  ] as const)("encontra %s", (id, title) => {
    expect(findRecipe(id)?.title).toBe(title);
  });

  it.each(["receita-inexistente", "", "__proto__", "toString", "constructor"])(
    "não encontra %j",
    (id) => {
      expect(findRecipe(id)).toBeNull();
    },
  );

  it("Media Mill aceita só os contêineres de vídeo da allowlist", () => {
    expect(findRecipe("media-mill")?.accept).toBe(
      ".mp4,.mov,.webm,video/mp4,video/quicktime,video/webm",
    );
  });

  it("traduz o caminho do servidor para o campo da receita", () => {
    expect(findRecipe("csv-janitor")?.fieldFor(["filters", "0", "value"])).toEqual({
      fieldId: "csv-janitor-filters-0-value",
      label: "Filtros, valor (linha 1)",
    });
  });
});

describe("formFor", () => {
  it.each(RECIPE_LIST.map((recipe) => [recipe.id, recipe] as const))(
    "%s: os defaults do catálogo já formam um comando válido",
    (id, recipe) => {
      const form = recipe.formFor(catalogVersion(id));

      expect(form?.initialDraft).toMatchObject({
        ok: true,
        command: { recipe_id: id, recipe_version: recipe.version },
      });
    },
  );

  it("traz os limites de entrada da versão", () => {
    const form = findRecipe("downloads-detox")?.formFor(catalogVersion("downloads-detox"));

    expect(form?.inputLimits).toEqual({
      maxInputs: 100,
      maxTotalBytes: 503316480,
      maxFileBytes: 52428800,
    });
  });

  it.each([
    ["sem max_inputs", { limits: { columns: 100 } }],
    ["defaults de outra receita", { defaults: catalogVersion("image-forge").defaults }],
  ])("catálogo incompatível (%s) → sem formulário", (_, override) => {
    const recipe = findRecipe("csv-janitor");

    expect(recipe?.formFor({ ...catalogVersion("csv-janitor"), ...override })).toBeNull();
  });
});

function recipeOf(id: string): RecipeModule {
  const recipe = findRecipe(id);
  if (recipe === null) {
    throw new Error(`receita ${id} ausente do registro`);
  }
  return recipe;
}

describe("withoutUploadBoundParameters", () => {
  const page = { upload_id: "0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b", page_number: 1 };

  it("tira o select do PDF Press e avisa que descartou", () => {
    expect(
      withoutUploadBoundParameters(recipeOf("pdf-press"), { operation: "select", select: [page] }),
    ).toEqual({ parameters: { operation: "select" }, dropped: true });
  });

  it.each([
    ["select nulo", { operation: "merge", select: null }, { operation: "merge" }],
    ["sem select", { operation: "split" }, { operation: "split" }],
  ])("PDF Press com %s não avisa", (_case, parameters, expected) => {
    expect(withoutUploadBoundParameters(recipeOf("pdf-press"), parameters)).toEqual({
      parameters: expected,
      dropped: false,
    });
  });

  it("receita sem parâmetros ligados a uploads fica igual, até com um campo chamado select", () => {
    const parameters = { output_delimiter: ";", select: [page] };

    expect(withoutUploadBoundParameters(recipeOf("csv-janitor"), parameters)).toEqual({
      parameters,
      dropped: false,
    });
  });
});

describe("acceptsSource", () => {
  const MODULE = { id: "csv-janitor", version: 3, reusableVersions: [1, 2] } as const;

  it.each([
    [{ recipeId: "csv-janitor", recipeVersion: 3 }, true],
    [{ recipeId: "csv-janitor", recipeVersion: 2 }, true],
    [{ recipeId: "csv-janitor", recipeVersion: 1 }, true],
    [{ recipeId: "csv-janitor", recipeVersion: 4 }, false],
    [{ recipeId: "pdf-press", recipeVersion: 1 }, false],
  ])("acceptsSource(%j) é %s", (source, expected) => {
    expect(acceptsSource(MODULE, source)).toBe(expected);
  });

  it("sem reusableVersions, só a versão atual", () => {
    expect(
      acceptsSource(
        { id: "csv-janitor", version: 2 },
        { recipeId: "csv-janitor", recipeVersion: 1 },
      ),
    ).toBe(false);
  });
});

describe("recipesAccepting", () => {
  it.each([
    [
      ["tabela.csv", "OUTRA.CSV"],
      ["csv-janitor", "downloads-detox"],
    ],
    [
      ["foto.JPG", "logo.png", "celular.mpo"],
      ["image-forge", "downloads-detox"],
    ],
    [["nota.pdf", "logo.png"], ["downloads-detox"]],
    [["sem-extensao"], ["downloads-detox"]],
    [["video.webm"], ["downloads-detox", "media-mill"]],
  ] as const)("%j vai para %j", (names, recipes) => {
    expect(recipesAccepting(names)).toEqual(recipes);
  });
});
