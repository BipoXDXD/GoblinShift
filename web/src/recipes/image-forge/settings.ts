import { z } from "zod";

import type { CatalogVersion } from "../../catalog/api";
import { FIT_MODES, OUTPUT_FORMATS, type ImageForgeSettings } from "./schema";

const defaultsSchema = z.object({
  max_width: z.int(),
  max_height: z.int(),
  output_format: z.enum(OUTPUT_FORMATS),
  jpeg_quality: z.int(),
  jpeg_background: z.string(),
  make_thumbnails: z.boolean(),
  fit: z.enum(FIT_MODES),
  scale_percent: z.int(),
  webp_quality: z.int(),
  webp_lossless: z.boolean(),
  avif_quality: z.int(),
  png_optimize: z.boolean(),
  png_quantize_colors: z.int().nullable(),
  target_max_bytes: z.int().nullable(),
});

/** Faixa e default de um inteiro no JSON Schema da versão. */
const range = z
  .object({ minimum: z.int(), maximum: z.int(), default: z.int() })
  .refine(({ minimum, maximum }) => minimum <= maximum);

/** Faixa de um inteiro anulável (`anyOf` com `{ type: "integer", minimum, maximum }`). */
const nullableRange = z
  .object({ anyOf: z.array(z.unknown()) })
  .transform((field) => {
    for (const candidate of field.anyOf) {
      const parsed = z
        .object({ type: z.literal("integer"), minimum: z.int(), maximum: z.int() })
        .refine(({ minimum, maximum }) => minimum <= maximum)
        .safeParse(candidate);
      if (parsed.success) {
        return parsed.data;
      }
    }
    return null;
  })
  .refine(
    (parsed): parsed is { type: "integer"; minimum: number; maximum: number } => parsed !== null,
  );

const schemaBounds = z.object({
  properties: z.object({
    max_width: range,
    max_height: range,
    jpeg_quality: range,
    jpeg_background: z.object({ default: z.string() }),
    scale_percent: range,
    webp_quality: range,
    webp_lossless: z.object({ default: z.boolean() }),
    avif_quality: range,
    png_optimize: z.object({ default: z.boolean() }),
    png_quantize_colors: nullableRange,
    target_max_bytes: nullableRange,
  }),
});

const limitsSchema = z.object({ thumbnail_box_px: z.int().positive() });

function bounds({ minimum, maximum }: { minimum: number; maximum: number }): {
  min: number;
  max: number;
} {
  return { min: minimum, max: maximum };
}

/**
 * `null` quando o catálogo não traz a versão no formato que este formulário conhece (v1 ou v2,
 * sem os campos v3, por exemplo). Os defaults do schema são o que um controle desabilitado envia:
 * os `defaults` da versão podem chegar trocados pelos de um preset (WorkbenchPage).
 */
export function imageForgeSettings(
  version: Pick<CatalogVersion, "defaults" | "limits" | "parameters_schema">,
): ImageForgeSettings | null {
  const defaults = defaultsSchema.safeParse(version.defaults);
  const schema = schemaBounds.safeParse(version.parameters_schema);
  const limits = limitsSchema.safeParse(version.limits);
  if (!defaults.success || !schema.success || !limits.success) {
    return null;
  }
  const properties = schema.data.properties;
  const values = defaults.data;
  return {
    defaults: {
      max_width: String(values.max_width),
      max_height: String(values.max_height),
      output_format: values.output_format,
      jpeg_quality: String(values.jpeg_quality),
      jpeg_background: values.jpeg_background,
      make_thumbnails: values.make_thumbnails,
      fit: values.fit,
      scale_percent: String(values.scale_percent),
      webp_quality: String(values.webp_quality),
      webp_lossless: values.webp_lossless,
      avif_quality: String(values.avif_quality),
      png_optimize: values.png_optimize,
      png_quantize_colors:
        values.png_quantize_colors === null ? "" : String(values.png_quantize_colors),
      target_max_bytes: values.target_max_bytes === null ? "" : String(values.target_max_bytes),
    },
    disabledValues: {
      max_width: String(properties.max_width.default),
      max_height: String(properties.max_height.default),
      jpeg_quality: String(properties.jpeg_quality.default),
      jpeg_background: properties.jpeg_background.default,
      scale_percent: String(properties.scale_percent.default),
      webp_quality: String(properties.webp_quality.default),
      webp_lossless: properties.webp_lossless.default,
      avif_quality: String(properties.avif_quality.default),
      png_optimize: properties.png_optimize.default,
      png_quantize_colors: "",
      target_max_bytes: "",
    },
    limits: {
      width: bounds(properties.max_width),
      height: bounds(properties.max_height),
      quality: bounds(properties.jpeg_quality),
      scale: bounds(properties.scale_percent),
      webpQuality: bounds(properties.webp_quality),
      avifQuality: bounds(properties.avif_quality),
      pngQuantizeColors: bounds(properties.png_quantize_colors),
      targetMaxBytes: bounds(properties.target_max_bytes),
      thumbnailBox: limits.data.thumbnail_box_px,
    },
  };
}
