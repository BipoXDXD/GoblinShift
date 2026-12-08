import { describe, expect, it } from "vitest";
import { z } from "zod";

import manifestText from "../../public/manifest.webmanifest?raw";
import { PATHS, workbenchPath } from "../app/paths";
import { RECIPE_LIST } from "../recipes/registry";
import { SHARE_FIELD } from "./inbox";

const manifestSchema = z.object({
  id: z.string(),
  start_url: z.string(),
  scope: z.string(),
  display: z.string(),
  icons: z.array(
    z.object({
      src: z.string(),
      sizes: z.string(),
      type: z.string(),
      purpose: z.string().optional(),
    }),
  ),
  screenshots: z.array(
    z.object({
      src: z.string(),
      sizes: z.string(),
      type: z.string(),
      form_factor: z.enum(["wide", "narrow"]),
      label: z.string().min(1),
    }),
  ),
  shortcuts: z.array(
    z.object({
      name: z.string().min(1),
      short_name: z.string().min(1).optional(),
      url: z.string().min(1),
      icons: z.array(z.object({ src: z.string(), sizes: z.string(), type: z.string() })).min(1),
    }),
  ),
  share_target: z.object({
    action: z.string(),
    method: z.string(),
    enctype: z.string(),
    params: z.object({
      files: z.array(z.object({ name: z.string(), accept: z.array(z.string()) })).length(1),
    }),
  }),
});

const manifest = manifestSchema.parse(JSON.parse(manifestText));

describe("manifest do PWA", () => {
  it("o accept do share_target é a união dos accept das receitas", () => {
    expect(new Set(manifest.share_target.params.files[0]?.accept)).toEqual(
      new Set(RECIPE_LIST.flatMap((recipe) => recipe.accept?.split(",") ?? [])),
    );
    expect(manifest.display).toBe("minimal-ui");
  });

  it("o share_target manda os arquivos por POST multipart para a rota que o service worker recebe", () => {
    expect(manifest.share_target).toMatchObject({
      action: PATHS.share,
      method: "POST",
      enctype: "multipart/form-data",
      params: { files: [{ name: SHARE_FIELD }] },
    });
    expect(manifest.id).toBe("/");
    expect(manifest.start_url).toBe("/");
    expect(manifest.scope).toBe("/");
  });

  it("expõe ícone maskable, screenshots wide/narrow e atalhos para as rotas do app", () => {
    expect(manifest.icons).toContainEqual({
      src: "/icon-maskable-512.png",
      sizes: "512x512",
      type: "image/png",
      purpose: "maskable",
    });
    expect(manifest.screenshots.map((shot) => [shot.form_factor, shot.sizes])).toEqual([
      ["wide", "1280x800"],
      ["narrow", "400x800"],
    ]);
    expect(manifest.shortcuts.map((shortcut) => shortcut.url)).toEqual([
      workbenchPath("image-forge"),
      workbenchPath("pdf-press"),
      workbenchPath("media-mill"),
      PATHS.history,
    ]);
  });
});
