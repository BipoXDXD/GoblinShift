import { describe, expect, expectTypeOf, it } from "vitest";

import type { components } from "../api/schema";
import { ApiError } from "../api/response";
import { catalogHandler } from "../test/catalog";
import { fakeApi, jsonResponse } from "../test/fakeApi";
import { findCatalogVersion, getCatalog, type Catalog } from "./api";

describe("tipos espelham a spec", () => {
  it("Catalog", () => {
    expectTypeOf<Catalog>().toEqualTypeOf<components["schemas"]["CatalogResponse"]>();
  });
});

describe("getCatalog", () => {
  it("lê o catálogo da API", async () => {
    const { client, requests } = fakeApi({ "GET /api/v1/catalog": catalogHandler() });

    const catalog = await getCatalog(client);

    expect(catalog.recipes.map((recipe) => recipe.recipe_id)).toEqual([
      "csv-janitor",
      "image-forge",
      "downloads-detox",
      "pdf-press",
      "media-mill",
    ]);
    expect(requests[0]?.method).toBe("GET");
  });

  it("lê os ajustes prontos de uma versão", async () => {
    const preset = { key: "web-1600", name: "Web 1600", parameters: { max_width: 1600 } };
    const version = { version: 2, status: "current", limits: {}, defaults: {} };
    const body = {
      recipes: [
        {
          recipe_id: "image-forge",
          versions: [{ ...version, parameters_schema: {}, system_presets: [preset] }],
        },
      ],
    };
    const { client } = fakeApi({ "GET /api/v1/catalog": catalogHandler(body) });

    const catalog = await getCatalog(client);

    expect(catalog.recipes[0]?.versions[0]?.system_presets).toEqual([preset]);
  });

  it("lê o CSV v2 do catálogo de exemplo com ajustes prontos vazios", async () => {
    const { client } = fakeApi({ "GET /api/v1/catalog": catalogHandler() });

    const catalog = await getCatalog(client);

    expect(findCatalogVersion(catalog, "csv-janitor", 2)?.system_presets).toEqual([]);
  });

  it("recusa catálogo fora do formato", async () => {
    const { client } = fakeApi({
      "GET /api/v1/catalog": () => jsonResponse({ recipes: [{ recipe_id: "csv-janitor" }] }),
    });

    await expect(getCatalog(client)).rejects.toBeInstanceOf(ApiError);
  });
});

describe("findCatalogVersion", () => {
  const loadCatalog = () => getCatalog(fakeApi({ "GET /api/v1/catalog": catalogHandler() }).client);

  it("encontra a versão da receita", async () => {
    const catalog = await loadCatalog();

    expect(findCatalogVersion(catalog, "image-forge", 1)?.limits["max_inputs"]).toBe(100);
  });

  it.each([
    ["receita ausente", "receita-inexistente", 1],
    ["versão ausente", "image-forge", 4],
  ])("%s → null", async (_, recipeId, version) => {
    const catalog = await loadCatalog();
    expect(findCatalogVersion(catalog, recipeId, version)).toBeNull();
  });
});
