import { describe, expectTypeOf, it } from "vitest";

import type { RunCommand } from "./types";

// Trava o formato que o gerador produz para o corpo de POST /runs: `allOf` (campos comuns) +
// `oneOf` das versões do catálogo, discriminado por `recipe_id`. Uma receita nova na API
// muda este teste de propósito, para o formulário dela ser escrito à mão (2.2).
type Variant<K extends RunCommand["recipe_id"]> = Extract<RunCommand, { recipe_id: K }>;
type VersionOf<K extends RunCommand["recipe_id"], V extends number> = Extract<
  Variant<K>,
  { recipe_version: V }
>;

describe("contrato gerado de POST /runs", () => {
  it("discrimina as variantes pelo recipe_id literal", () => {
    expectTypeOf<RunCommand["recipe_id"]>().toEqualTypeOf<
      "csv-janitor" | "image-forge" | "downloads-detox" | "pdf-press" | "media-mill"
    >();
  });

  it("fixa a versão de cada variante como literal", () => {
    expectTypeOf<Variant<"csv-janitor">["recipe_version"]>().toEqualTypeOf<1 | 2 | 3>();
    expectTypeOf<Variant<"image-forge">["recipe_version"]>().toEqualTypeOf<1 | 2 | 3>();
    expectTypeOf<Variant<"downloads-detox">["recipe_version"]>().toEqualTypeOf<1 | 2 | 3>();
    expectTypeOf<Variant<"pdf-press">["recipe_version"]>().toEqualTypeOf<1 | 2 | 3>();
    expectTypeOf<Variant<"media-mill">["recipe_version"]>().toEqualTypeOf<1 | 2 | 3>();
  });

  it("dá à CSV Janitor v1 os próprios parâmetros, sem index signature", () => {
    type Parameters = VersionOf<"csv-janitor", 1>["parameters"];

    expectTypeOf<Parameters["input_delimiter"]>().toEqualTypeOf<"," | ";" | "\t" | undefined>();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      | "input_delimiter"
      | "output_delimiter"
      | "trim_columns"
      | "case_rules"
      | "filters"
      | "deduplicate_by"
      | "output_columns"
      | "formula_guard"
    >();
  });

  it("dá à CSV Janitor v3 os da v2 mais ordenação, renomeação e limpeza", () => {
    type Parameters = VersionOf<"csv-janitor", 3>["parameters"];

    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      | "input_delimiter"
      | "output_delimiter"
      | "trim_columns"
      | "case_rules"
      | "filters"
      | "deduplicate_by"
      | "output_columns"
      | "formula_guard"
      | "input_encoding"
      | "output_bom"
      | "collapse_whitespace_columns"
      | "sort_by"
      | "rename_columns"
      | "drop_empty_columns"
      | "fill_short_rows"
      | "deduplicate_normalized"
    >();
  });

  it("dá ao Image Forge v1 os próprios parâmetros, sem index signature", () => {
    type Parameters = Extract<Variant<"image-forge">, { recipe_version: 1 }>["parameters"];

    expectTypeOf<Parameters["output_format"]>().toEqualTypeOf<
      "preserve" | "jpeg" | "png" | undefined
    >();
    expectTypeOf<Parameters["max_width"]>().toEqualTypeOf<number | undefined>();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      | "max_width"
      | "max_height"
      | "output_format"
      | "jpeg_quality"
      | "jpeg_background"
      | "make_thumbnails"
    >();
  });

  it("dá ao Image Forge v2 os da v1 mais o ajuste e o WebP", () => {
    type Parameters = Extract<Variant<"image-forge">, { recipe_version: 2 }>["parameters"];

    expectTypeOf<Parameters["output_format"]>().toEqualTypeOf<
      "preserve" | "jpeg" | "png" | "webp" | undefined
    >();
    expectTypeOf<Parameters["fit"]>().toEqualTypeOf<
      "contain" | "cover" | "pad" | "scale" | undefined
    >();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      | "max_width"
      | "max_height"
      | "output_format"
      | "jpeg_quality"
      | "jpeg_background"
      | "make_thumbnails"
      | "fit"
      | "scale_percent"
      | "webp_quality"
      | "webp_lossless"
    >();
  });

  it("dá ao Image Forge v3 os da v2 mais AVIF, PNG e target_max_bytes", () => {
    type Parameters = Extract<Variant<"image-forge">, { recipe_version: 3 }>["parameters"];

    expectTypeOf<Parameters["output_format"]>().toEqualTypeOf<
      "preserve" | "jpeg" | "png" | "webp" | "avif" | undefined
    >();
    expectTypeOf<Parameters["avif_quality"]>().toEqualTypeOf<number | undefined>();
    expectTypeOf<Parameters["png_optimize"]>().toEqualTypeOf<boolean | undefined>();
    expectTypeOf<Parameters["png_quantize_colors"]>().toEqualTypeOf<number | null | undefined>();
    expectTypeOf<Parameters["target_max_bytes"]>().toEqualTypeOf<number | null | undefined>();
  });

  it("dá ao Downloads Detox v1 os próprios parâmetros, sem index signature", () => {
    type Parameters = VersionOf<"downloads-detox", 1>["parameters"];

    expectTypeOf<Parameters["group_by"]>().toEqualTypeOf<"kind" | "none" | undefined>();
    expectTypeOf<Parameters["name_mode"]>().toEqualTypeOf<"preserve" | "indexed" | undefined>();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      "deduplicate" | "group_by" | "name_mode" | "name_prefix"
    >();
  });

  it("dá ao Downloads Detox v3 name_case e name_template", () => {
    type Parameters = VersionOf<"downloads-detox", 3>["parameters"];

    expectTypeOf<Parameters["name_case"]>().toEqualTypeOf<"preserve" | "slug" | undefined>();
    expectTypeOf<Parameters["name_template"]>().toEqualTypeOf<string | null | undefined>();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      "deduplicate" | "group_by" | "name_mode" | "name_prefix" | "name_case" | "name_template"
    >();
  });

  it("dá ao PDF Press v1 os próprios parâmetros, com a seleção por upload e página", () => {
    type Parameters = VersionOf<"pdf-press", 1>["parameters"];

    expectTypeOf<Parameters["operation"]>().toEqualTypeOf<
      "merge" | "split" | "select" | undefined
    >();
    expectTypeOf<Parameters["select"]>().toEqualTypeOf<
      { upload_id: string; page_number: number }[] | null | undefined
    >();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<"operation" | "pages_per_document" | "select">();
  });

  it("dá ao PDF Press v2 intervalos com rotação, compressão e strip_metadata", () => {
    type Parameters = VersionOf<"pdf-press", 2>["parameters"];

    expectTypeOf<Parameters["select"]>().toEqualTypeOf<
      | {
          upload_id: string;
          first_page: number;
          last_page: number | null;
          rotation?: 0 | 90 | 180 | 270;
        }[]
      | null
      | undefined
    >();
    expectTypeOf<Parameters["rotation"]>().toEqualTypeOf<0 | 90 | 180 | 270 | undefined>();
    expectTypeOf<Parameters["compression"]>().toEqualTypeOf<"none" | "lossless" | undefined>();
    expectTypeOf<Parameters["strip_metadata"]>().toEqualTypeOf<boolean | undefined>();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      "operation" | "pages_per_document" | "select" | "rotation" | "compression" | "strip_metadata"
    >();
  });

  it("dá ao PDF Press v3 split_ranges sobre a v2", () => {
    type Parameters = VersionOf<"pdf-press", 3>["parameters"];

    expectTypeOf<Parameters["split_ranges"]>().toEqualTypeOf<
      { first_page: number; last_page: number | null }[] | null | undefined
    >();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      | "operation"
      | "pages_per_document"
      | "select"
      | "split_ranges"
      | "rotation"
      | "compression"
      | "strip_metadata"
    >();
  });

  it("dá ao Media Mill v1 os próprios parâmetros, sem index signature", () => {
    type Parameters = Extract<Variant<"media-mill">, { recipe_version: 1 }>["parameters"];

    expectTypeOf<Parameters["audio_format"]>().toEqualTypeOf<"wav" | "flac" | undefined>();
    expectTypeOf<Parameters["audio_stream_index"]>().toEqualTypeOf<number | null | undefined>();
    expectTypeOf<Parameters["thumbnail_count"]>().toEqualTypeOf<0 | 1 | 3 | undefined>();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      "extract_audio" | "audio_format" | "audio_stream_index" | "thumbnail_count"
    >();
  });

  it("dá ao Media Mill v2 os da v1 mais o bitrate e o trecho", () => {
    type Parameters = Extract<Variant<"media-mill">, { recipe_version: 2 }>["parameters"];

    expectTypeOf<Parameters["audio_format"]>().toEqualTypeOf<
      "wav" | "flac" | "mp3" | "aac" | "opus" | undefined
    >();
    expectTypeOf<Parameters["audio_bitrate_kbps"]>().toEqualTypeOf<
      64 | 96 | 128 | 160 | 192 | 256 | 320 | undefined
    >();
    expectTypeOf<Parameters["trim_end_ms"]>().toEqualTypeOf<number | null | undefined>();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      | "extract_audio"
      | "audio_format"
      | "audio_stream_index"
      | "thumbnail_count"
      | "audio_bitrate_kbps"
      | "trim_start_ms"
      | "trim_end_ms"
    >();
  });

  it("dá ao Media Mill v3 os da v2 mais miniaturas, áudio v3 e vídeo WebM VP9", () => {
    type Parameters = Extract<Variant<"media-mill">, { recipe_version: 3 }>["parameters"];

    expectTypeOf<Parameters["thumbnail_count"]>().toEqualTypeOf<0 | 1 | 3 | 6 | 9 | undefined>();
    expectTypeOf<Parameters["thumbnail_positions_pct"]>().toEqualTypeOf<
      number[] | null | undefined
    >();
    expectTypeOf<Parameters["thumbnail_format"]>().toEqualTypeOf<
      "jpeg" | "webp" | "png" | undefined
    >();
    expectTypeOf<Parameters["thumbnail_max_side_px"]>().toEqualTypeOf<
      320 | 640 | 960 | 1280 | undefined
    >();
    expectTypeOf<Parameters["contact_sheet"]>().toEqualTypeOf<boolean | undefined>();
    expectTypeOf<Parameters["audio_channels"]>().toEqualTypeOf<
      "preserve" | "mono" | "stereo" | undefined
    >();
    expectTypeOf<Parameters["audio_sample_rate_hz"]>().toEqualTypeOf<
      44100 | 48000 | null | undefined
    >();
    expectTypeOf<Parameters["normalize_loudness"]>().toEqualTypeOf<boolean | undefined>();
    expectTypeOf<Parameters["transcode_video"]>().toEqualTypeOf<boolean | undefined>();
    expectTypeOf<Parameters["video_max_height"]>().toEqualTypeOf<360 | 480 | 720 | undefined>();
    expectTypeOf<Parameters["video_quality"]>().toEqualTypeOf<
      "compact" | "balanced" | "high" | undefined
    >();
    expectTypeOf<keyof Parameters>().toEqualTypeOf<
      | "extract_audio"
      | "audio_format"
      | "audio_stream_index"
      | "thumbnail_count"
      | "audio_bitrate_kbps"
      | "trim_start_ms"
      | "trim_end_ms"
      | "thumbnail_positions_pct"
      | "thumbnail_format"
      | "thumbnail_max_side_px"
      | "contact_sheet"
      | "audio_channels"
      | "audio_sample_rate_hz"
      | "normalize_loudness"
      | "transcode_video"
      | "video_max_height"
      | "video_quality"
    >();
  });

  it("mantém os campos comuns fora das variantes", () => {
    expectTypeOf<RunCommand["input_upload_ids"]>().toEqualTypeOf<string[] | undefined>();
  });
});
