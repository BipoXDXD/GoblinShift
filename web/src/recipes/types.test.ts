import { describe, expectTypeOf, it } from "vitest";

import type { RunCommand } from "../api/types";
import type {
  RecipeCommand,
  RecipeCommandFor,
  RecipeId,
  RecipeParameters,
  RecipeParametersAt,
} from "./types";

describe("tipos de receita derivados de POST /runs", () => {
  it("RecipeId é a união dos recipe_id da spec", () => {
    expectTypeOf<RecipeId>().toEqualTypeOf<RunCommand["recipe_id"]>();
  });

  it("RecipeCommand tira as entradas e mantém a variante", () => {
    expectTypeOf<RecipeCommand>().not.toHaveProperty("input_upload_ids");
    expectTypeOf<RecipeCommandFor<"csv-janitor">["recipe_version"]>().toEqualTypeOf<3>();
    expectTypeOf<RecipeCommandFor<"image-forge">["recipe_version"]>().toEqualTypeOf<3>();
    expectTypeOf<RecipeCommandFor<"downloads-detox">["recipe_version"]>().toEqualTypeOf<3>();
    expectTypeOf<RecipeCommandFor<"pdf-press">["recipe_version"]>().toEqualTypeOf<3>();
    expectTypeOf<RecipeCommandFor<"media-mill">["recipe_version"]>().toEqualTypeOf<2>();
  });

  it("RecipeParameters é o objeto de parâmetros da variante do formulário", () => {
    expectTypeOf<RecipeParameters<"csv-janitor">>().toEqualTypeOf<
      Extract<RunCommand, { recipe_id: "csv-janitor"; recipe_version: 3 }>["parameters"]
    >();
  });

  it("RecipeParametersAt separa os parâmetros de cada versão", () => {
    expectTypeOf<RecipeParametersAt<"csv-janitor", 3>>().toHaveProperty("sort_by");
    expectTypeOf<RecipeParametersAt<"csv-janitor", 2>>().toHaveProperty("input_encoding");
    expectTypeOf<RecipeParametersAt<"csv-janitor", 2>>().not.toHaveProperty("sort_by");
    expectTypeOf<RecipeParametersAt<"csv-janitor", 1>>().not.toHaveProperty("input_encoding");
  });

  it("um comando de receita mais as entradas é um RunCommand", () => {
    expectTypeOf<RecipeCommand & { input_upload_ids: string[] }>().toExtend<RunCommand>();
  });
});
