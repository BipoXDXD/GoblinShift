import type { CatalogVersion } from "../catalog/api";

// Corpo de GET /api/v1/catalog como a API o devolve hoje (só os trechos do schema que a interface
// lê). Cada teste do Vitest parte daqui e troca o que precisa com `withVersion` (catalog.ts). Fica
// num módulo sem Vitest porque a API falsa do E2E (e2e/support/fakeApi.ts) serve o mesmo corpo.
// v2 do image-forge e v3 do image-forge têm ajustes prontos. Tipados à parte porque o `as const`
// abaixo deixaria as listas somente leitura, e o tipo do catálogo é uma lista comum.
const NO_SYSTEM_PRESETS: CatalogVersion["system_presets"] = [];

/** Os parâmetros resolvidos de um ajuste pronto do image-forge v2: os defaults com as trocas. */
function imageForgePreset(changes: Readonly<Record<string, unknown>>): Record<string, unknown> {
  return {
    fit: "contain",
    jpeg_background: "#FFFFFF",
    jpeg_quality: 85,
    make_thumbnails: false,
    max_height: 1600,
    max_width: 1600,
    output_format: "preserve",
    scale_percent: 100,
    webp_lossless: false,
    webp_quality: 80,
    ...changes,
  };
}

/** Os parâmetros resolvidos de um ajuste pronto do image-forge v3: os defaults com as trocas. */
function imageForgePresetV3(changes: Readonly<Record<string, unknown>>): Record<string, unknown> {
  return {
    ...imageForgePreset(changes),
    avif_quality: 65,
    png_optimize: false,
    png_quantize_colors: null,
    target_max_bytes: null,
    ...changes,
  };
}

const IMAGE_FORGE_SYSTEM_PRESETS: CatalogVersion["system_presets"] = [
  {
    key: "web-1600",
    name: "Web 1600",
    parameters: imageForgePreset({ output_format: "webp" }),
  },
  {
    key: "email-1024",
    name: "E-mail 1024",
    parameters: imageForgePreset({
      max_width: 1024,
      max_height: 1024,
      output_format: "jpeg",
      jpeg_quality: 80,
    }),
  },
  {
    key: "redes-1080",
    name: "Redes 1080",
    parameters: imageForgePreset({
      fit: "cover",
      max_width: 1080,
      max_height: 1080,
      output_format: "jpeg",
    }),
  },
];

const IMAGE_FORGE_V3_SYSTEM_PRESETS: CatalogVersion["system_presets"] = [
  {
    key: "web-1600",
    name: "Web 1600",
    parameters: imageForgePresetV3({ output_format: "webp" }),
  },
  {
    key: "email-1024",
    name: "E-mail 1024",
    parameters: imageForgePresetV3({
      max_width: 1024,
      max_height: 1024,
      output_format: "jpeg",
      jpeg_quality: 80,
    }),
  },
  {
    key: "redes-1080",
    name: "Redes 1080",
    parameters: imageForgePresetV3({
      fit: "cover",
      max_width: 1080,
      max_height: 1080,
      output_format: "jpeg",
    }),
  },
  {
    key: "avif-web-1600",
    name: "AVIF 1600",
    parameters: imageForgePresetV3({ output_format: "avif", avif_quality: 65 }),
  },
];

/** Os parâmetros resolvidos de um ajuste pronto do media-mill v3: os defaults com as trocas. */
function mediaMillPresetV3(changes: Readonly<Record<string, unknown>>): Record<string, unknown> {
  return {
    audio_bitrate_kbps: 192,
    audio_channels: "preserve",
    audio_format: "wav",
    audio_sample_rate_hz: null,
    audio_stream_index: null,
    contact_sheet: false,
    extract_audio: true,
    normalize_loudness: false,
    thumbnail_count: 1,
    thumbnail_format: "jpeg",
    thumbnail_max_side_px: 640,
    thumbnail_positions_pct: null,
    transcode_video: false,
    trim_end_ms: null,
    trim_start_ms: 0,
    video_max_height: 720,
    video_quality: "balanced",
    ...changes,
  };
}

function mediaMillSystemPreset(
  presetKey: string,
  name: string,
  changes: Readonly<Record<string, unknown>>,
): CatalogVersion["system_presets"][number] {
  return { key: presetKey, name, parameters: mediaMillPresetV3(changes) };
}

const MEDIA_MILL_V3_SYSTEM_PRESETS: CatalogVersion["system_presets"] = [
  mediaMillSystemPreset("podcast-mp3-mono", "Podcast MP3 mono", {
    extract_audio: true,
    audio_format: "mp3",
    audio_bitrate_kbps: 128,
    audio_channels: "mono",
    normalize_loudness: true,
    thumbnail_count: 0,
  }),
  mediaMillSystemPreset("storyboard-3x3-webp", "Grade 3x3 WebP", {
    extract_audio: false,
    thumbnail_count: 9,
    thumbnail_format: "webp",
    thumbnail_max_side_px: 640,
    contact_sheet: true,
  }),
  mediaMillSystemPreset("clip-webm-720p", "Clipe WebM 720p", {
    extract_audio: false,
    thumbnail_count: 0,
    transcode_video: true,
    video_max_height: 720,
    video_quality: "balanced",
  }),
  mediaMillSystemPreset("audio-lossless-flac", "Áudio FLAC sem perdas", {
    extract_audio: true,
    audio_format: "flac",
    thumbnail_count: 0,
  }),
];

export const CATALOG_BODY = {
  recipes: [
    {
      recipe_id: "csv-janitor",
      versions: [
        {
          version: 1,
          status: "deprecated",
          sunset_at: "2027-04-01T00:00:00Z",
          limits: {
            max_inputs: 5,
            max_input_bytes: 8388608,
            table_bytes: 8388608,
            records: 20000,
            columns: 100,
            record_bytes: 1048576,
            field_bytes: 65536,
          },
          defaults: {
            case_rules: [],
            deduplicate_by: [],
            filters: [],
            formula_guard: "none",
            input_delimiter: ",",
            output_columns: null,
            output_delimiter: ",",
            trim_columns: [],
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              filters: { type: "array", maxItems: 5 },
            },
          },
        },
        {
          version: 2,
          status: "deprecated",
          sunset_at: "2027-05-01T00:00:00Z",
          limits: {
            max_inputs: 5,
            max_input_bytes: 8388608,
            table_bytes: 8388608,
            records: 20000,
            columns: 100,
            record_bytes: 1048576,
            field_bytes: 65536,
          },
          defaults: {
            case_rules: [],
            collapse_whitespace_columns: [],
            deduplicate_by: [],
            filters: [],
            formula_guard: "none",
            input_delimiter: ",",
            input_encoding: "utf-8",
            output_columns: null,
            output_bom: false,
            output_delimiter: ",",
            trim_columns: [],
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              filters: { type: "array", maxItems: 5 },
            },
          },
        },
        {
          version: 3,
          status: "current",
          limits: {
            max_inputs: 5,
            max_input_bytes: 8388608,
            table_bytes: 8388608,
            records: 20000,
            columns: 100,
            record_bytes: 1048576,
            field_bytes: 65536,
          },
          defaults: {
            case_rules: [],
            collapse_whitespace_columns: [],
            deduplicate_by: [],
            deduplicate_normalized: false,
            drop_empty_columns: false,
            fill_short_rows: false,
            filters: [],
            formula_guard: "none",
            input_delimiter: ",",
            input_encoding: "utf-8",
            output_columns: null,
            output_bom: false,
            output_delimiter: ",",
            rename_columns: {},
            sort_by: [],
            trim_columns: [],
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              filters: { type: "array", maxItems: 5 },
              sort_by: { type: "array", maxItems: 3 },
              rename_columns: { type: "object", maxProperties: 100 },
              drop_empty_columns: { type: "boolean", default: false },
              fill_short_rows: { type: "boolean", default: false },
              deduplicate_normalized: { type: "boolean", default: false },
            },
          },
        },
      ],
    },
    {
      recipe_id: "image-forge",
      versions: [
        {
          version: 1,
          status: "deprecated",
          sunset_at: "2027-04-01T00:00:00Z",
          limits: {
            max_inputs: 100,
            max_input_bytes: 52428800,
            max_pixels: 24000000,
            max_axis_px: 8192,
            thumbnail_box_px: 320,
          },
          defaults: {
            jpeg_background: "#FFFFFF",
            jpeg_quality: 85,
            make_thumbnails: false,
            max_height: 1600,
            max_width: 1600,
            output_format: "preserve",
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              max_width: { type: "integer", minimum: 16, maximum: 4096, default: 1600 },
              max_height: { type: "integer", minimum: 16, maximum: 4096, default: 1600 },
              jpeg_quality: { type: "integer", minimum: 60, maximum: 95, default: 85 },
            },
          },
        },
        {
          version: 2,
          status: "deprecated",
          sunset_at: "2027-05-01T00:00:00Z",
          limits: {
            max_inputs: 100,
            max_input_bytes: 33554432,
            max_pixels: 24000000,
            max_axis_px: 8192,
            thumbnail_box_px: 320,
          },
          defaults: {
            fit: "contain",
            jpeg_background: "#FFFFFF",
            jpeg_quality: 85,
            make_thumbnails: false,
            max_height: 1600,
            max_width: 1600,
            output_format: "preserve",
            scale_percent: 100,
            webp_lossless: false,
            webp_quality: 80,
          },
          system_presets: IMAGE_FORGE_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              max_width: { type: "integer", minimum: 16, maximum: 4096, default: 1600 },
              max_height: { type: "integer", minimum: 16, maximum: 4096, default: 1600 },
              jpeg_quality: { type: "integer", minimum: 60, maximum: 95, default: 85 },
              jpeg_background: { type: "string", default: "#FFFFFF" },
              scale_percent: { type: "integer", minimum: 1, maximum: 100, default: 100 },
              webp_quality: { type: "integer", minimum: 60, maximum: 95, default: 80 },
              webp_lossless: { type: "boolean", default: false },
            },
          },
        },
        {
          version: 3,
          status: "current",
          limits: {
            max_inputs: 100,
            max_input_bytes: 52428800,
            max_pixels: 24000000,
            max_axis_px: 8192,
            thumbnail_box_px: 320,
          },
          defaults: {
            avif_quality: 65,
            fit: "contain",
            jpeg_background: "#FFFFFF",
            jpeg_quality: 85,
            make_thumbnails: false,
            max_height: 1600,
            max_width: 1600,
            output_format: "preserve",
            png_optimize: false,
            png_quantize_colors: null,
            scale_percent: 100,
            target_max_bytes: null,
            webp_lossless: false,
            webp_quality: 80,
          },
          system_presets: IMAGE_FORGE_V3_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              max_width: { type: "integer", minimum: 16, maximum: 4096, default: 1600 },
              max_height: { type: "integer", minimum: 16, maximum: 4096, default: 1600 },
              jpeg_quality: { type: "integer", minimum: 60, maximum: 95, default: 85 },
              jpeg_background: { type: "string", default: "#FFFFFF" },
              scale_percent: { type: "integer", minimum: 1, maximum: 100, default: 100 },
              webp_quality: { type: "integer", minimum: 60, maximum: 95, default: 80 },
              webp_lossless: { type: "boolean", default: false },
              avif_quality: { type: "integer", minimum: 30, maximum: 95, default: 65 },
              png_optimize: { type: "boolean", default: false },
              png_quantize_colors: {
                anyOf: [{ type: "integer", minimum: 2, maximum: 256 }, { type: "null" }],
              },
              target_max_bytes: {
                anyOf: [{ type: "integer", minimum: 1024, maximum: 52428800 }, { type: "null" }],
              },
            },
          },
        },
      ],
    },
    {
      recipe_id: "downloads-detox",
      versions: [
        {
          version: 1,
          status: "deprecated",
          sunset_at: "2027-04-01T00:00:00Z",
          limits: { max_inputs: 100, max_input_bytes: 33554432, max_total_input_bytes: 503316480 },
          defaults: {
            deduplicate: true,
            group_by: "kind",
            name_mode: "preserve",
            name_prefix: "file",
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              name_prefix: { type: "string", minLength: 1, maxLength: 40, default: "file" },
            },
          },
        },
        {
          version: 2,
          status: "deprecated",
          sunset_at: "2027-05-01T00:00:00Z",
          limits: { max_inputs: 100, max_input_bytes: 52428800, max_total_input_bytes: 503316480 },
          defaults: {
            deduplicate: true,
            group_by: "kind",
            name_mode: "preserve",
            name_prefix: "file",
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              name_prefix: { type: "string", minLength: 1, maxLength: 40, default: "file" },
            },
          },
        },
        {
          version: 3,
          status: "current",
          limits: { max_inputs: 100, max_input_bytes: 52428800, max_total_input_bytes: 503316480 },
          defaults: {
            deduplicate: true,
            group_by: "kind",
            name_case: "preserve",
            name_mode: "preserve",
            name_prefix: "file",
            name_template: null,
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              name_prefix: { type: "string", minLength: 1, maxLength: 40, default: "file" },
              name_case: { type: "string", enum: ["preserve", "slug"], default: "preserve" },
              name_template: {
                anyOf: [{ type: "string", minLength: 1, maxLength: 80 }, { type: "null" }],
              },
            },
          },
        },
      ],
    },
    {
      recipe_id: "pdf-press",
      versions: [
        {
          version: 1,
          status: "deprecated",
          sunset_at: "2027-04-01T00:00:00Z",
          limits: {
            max_inputs: 20,
            max_input_bytes: 52428800,
            max_total_input_bytes: 268435456,
            max_input_pages: 200,
            max_output_pages: 400,
            max_output_documents: 200,
          },
          defaults: { operation: "merge", pages_per_document: 1, select: null },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              operation: { type: "string", enum: ["merge", "split", "select"], default: "merge" },
              pages_per_document: { type: "integer", minimum: 1, maximum: 200, default: 1 },
              select: {
                anyOf: [
                  {
                    type: "array",
                    minItems: 1,
                    maxItems: 400,
                    items: {
                      type: "object",
                      properties: {
                        upload_id: { type: "string", format: "uuid" },
                        page_number: { type: "integer", minimum: 1, maximum: 200 },
                      },
                    },
                  },
                  { type: "null" },
                ],
                default: null,
              },
            },
          },
        },
        {
          version: 2,
          status: "deprecated",
          sunset_at: "2027-05-01T00:00:00Z",
          limits: {
            max_inputs: 20,
            max_input_bytes: 33554432,
            max_total_input_bytes: 268435456,
            max_input_pages: 200,
            max_output_pages: 400,
            max_output_documents: 200,
          },
          defaults: {
            compression: "none",
            operation: "merge",
            pages_per_document: 1,
            rotation: 0,
            select: null,
            strip_metadata: true,
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              operation: { type: "string", enum: ["merge", "split", "select"], default: "merge" },
              pages_per_document: { type: "integer", minimum: 1, maximum: 200, default: 1 },
              select: {
                anyOf: [
                  {
                    type: "array",
                    minItems: 1,
                    maxItems: 400,
                    items: {
                      type: "object",
                      properties: {
                        upload_id: { type: "string", format: "uuid" },
                        first_page: { type: "integer", minimum: 1, maximum: 200 },
                        last_page: {
                          anyOf: [{ type: "integer", minimum: 1, maximum: 200 }, { type: "null" }],
                        },
                        rotation: { enum: [0, 90, 180, 270], default: 0, type: "integer" },
                      },
                    },
                  },
                  { type: "null" },
                ],
                default: null,
              },
              rotation: { enum: [0, 90, 180, 270], default: 0, type: "integer" },
              compression: { type: "string", enum: ["none", "lossless"], default: "none" },
              strip_metadata: { type: "boolean", default: true },
            },
          },
        },
        {
          version: 3,
          status: "current",
          limits: {
            max_inputs: 20,
            max_input_bytes: 52428800,
            max_total_input_bytes: 268435456,
            max_input_pages: 200,
            max_output_pages: 400,
            max_output_documents: 200,
          },
          defaults: {
            compression: "none",
            operation: "merge",
            pages_per_document: 1,
            rotation: 0,
            select: null,
            split_ranges: null,
            strip_metadata: true,
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              operation: { type: "string", enum: ["merge", "split", "select"], default: "merge" },
              pages_per_document: { type: "integer", minimum: 1, maximum: 200, default: 1 },
              select: {
                anyOf: [
                  {
                    type: "array",
                    minItems: 1,
                    maxItems: 400,
                    items: {
                      type: "object",
                      properties: {
                        upload_id: { type: "string", format: "uuid" },
                        first_page: { type: "integer", minimum: 1, maximum: 200 },
                        last_page: {
                          anyOf: [{ type: "integer", minimum: 1, maximum: 200 }, { type: "null" }],
                        },
                        rotation: { enum: [0, 90, 180, 270], default: 0, type: "integer" },
                      },
                    },
                  },
                  { type: "null" },
                ],
              },
              split_ranges: {
                anyOf: [
                  {
                    type: "array",
                    minItems: 1,
                    maxItems: 200,
                    items: {
                      type: "object",
                      properties: {
                        first_page: { type: "integer", minimum: 1, maximum: 200 },
                        last_page: {
                          anyOf: [{ type: "integer", minimum: 1, maximum: 200 }, { type: "null" }],
                        },
                      },
                    },
                  },
                  { type: "null" },
                ],
              },
              rotation: { enum: [0, 90, 180, 270], default: 0, type: "integer" },
              compression: { type: "string", enum: ["none", "lossless"], default: "none" },
              strip_metadata: { type: "boolean", default: true },
            },
          },
        },
      ],
    },
    {
      recipe_id: "media-mill",
      versions: [
        {
          version: 1,
          status: "deprecated",
          sunset_at: "2027-04-01T00:00:00Z",
          limits: {
            max_inputs: 5,
            max_input_bytes: 268435456,
            max_total_input_bytes: 536870912,
            max_duration_s: 300,
            max_long_side_px: 1920,
            max_short_side_px: 1080,
            max_fps: 60,
            max_audio_sample_rate_hz: 48000,
            max_audio_channels: 2,
            thumbnail_max_side_px: 640,
          },
          defaults: {
            audio_format: "wav",
            audio_stream_index: null,
            extract_audio: true,
            thumbnail_count: 1,
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            properties: {
              audio_stream_index: {
                anyOf: [{ type: "integer", minimum: 0, maximum: 15 }, { type: "null" }],
                default: null,
              },
              thumbnail_count: { type: "integer", enum: [0, 1, 3], default: 1 },
            },
          },
        },
        {
          version: 2,
          status: "deprecated",
          sunset_at: "2027-06-01T00:00:00Z",
          limits: {
            max_inputs: 5,
            max_input_bytes: 268435456,
            max_total_input_bytes: 536870912,
            max_duration_s: 300,
            max_long_side_px: 1920,
            max_short_side_px: 1080,
            max_fps: 60,
            max_audio_sample_rate_hz: 48000,
            max_audio_channels: 2,
            thumbnail_max_side_px: 640,
          },
          defaults: {
            audio_bitrate_kbps: 192,
            audio_format: "wav",
            audio_stream_index: null,
            extract_audio: true,
            thumbnail_count: 1,
            trim_end_ms: null,
            trim_start_ms: 0,
          },
          system_presets: NO_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            allOf: [
              {
                if: { properties: { audio_format: { const: "mp3" } }, required: ["audio_format"] },
                then: { properties: { audio_bitrate_kbps: { enum: [128, 160, 192, 256, 320] } } },
              },
              {
                if: { properties: { audio_format: { const: "aac" } }, required: ["audio_format"] },
                then: { properties: { audio_bitrate_kbps: { enum: [96, 128, 160, 192, 256] } } },
              },
              {
                if: { properties: { audio_format: { const: "opus" } }, required: ["audio_format"] },
                then: { properties: { audio_bitrate_kbps: { enum: [64, 96, 128, 160, 192] } } },
              },
            ],
            properties: {
              audio_stream_index: {
                anyOf: [{ type: "integer", minimum: 0, maximum: 15 }, { type: "null" }],
                default: null,
              },
              thumbnail_count: { type: "integer", enum: [0, 1, 3], default: 1 },
              audio_bitrate_kbps: {
                type: "integer",
                enum: [64, 96, 128, 160, 192, 256, 320],
                default: 192,
              },
              trim_start_ms: { type: "integer", minimum: 0, maximum: 300000, default: 0 },
              trim_end_ms: {
                anyOf: [{ type: "integer", minimum: 1, maximum: 300000 }, { type: "null" }],
                default: null,
              },
            },
          },
        },
        {
          version: 3,
          status: "current",
          limits: {
            max_inputs: 5,
            max_input_bytes: 268435456,
            max_total_input_bytes: 536870912,
            max_duration_s: 300,
            max_long_side_px: 1920,
            max_short_side_px: 1080,
            max_fps: 60,
            max_audio_sample_rate_hz: 48000,
            max_audio_channels: 2,
            thumbnail_max_side_px: 640,
            max_video_transcode_s: 60,
          },
          defaults: {
            audio_bitrate_kbps: 192,
            audio_channels: "preserve",
            audio_format: "wav",
            audio_sample_rate_hz: null,
            audio_stream_index: null,
            contact_sheet: false,
            extract_audio: true,
            normalize_loudness: false,
            thumbnail_count: 1,
            thumbnail_format: "jpeg",
            thumbnail_max_side_px: 640,
            thumbnail_positions_pct: null,
            transcode_video: false,
            trim_end_ms: null,
            trim_start_ms: 0,
            video_max_height: 720,
            video_quality: "balanced",
          },
          system_presets: MEDIA_MILL_V3_SYSTEM_PRESETS,
          parameters_schema: {
            type: "object",
            allOf: [
              {
                if: { properties: { audio_format: { const: "mp3" } }, required: ["audio_format"] },
                then: { properties: { audio_bitrate_kbps: { enum: [128, 160, 192, 256, 320] } } },
              },
              {
                if: { properties: { audio_format: { const: "aac" } }, required: ["audio_format"] },
                then: { properties: { audio_bitrate_kbps: { enum: [96, 128, 160, 192, 256] } } },
              },
              {
                if: { properties: { audio_format: { const: "opus" } }, required: ["audio_format"] },
                then: { properties: { audio_bitrate_kbps: { enum: [64, 96, 128, 160, 192] } } },
              },
            ],
            properties: {
              extract_audio: { type: "boolean", default: true },
              audio_format: {
                type: "string",
                enum: ["wav", "flac", "mp3", "aac", "opus"],
                default: "wav",
              },
              audio_stream_index: {
                anyOf: [{ type: "integer", minimum: 0, maximum: 15 }, { type: "null" }],
                default: null,
              },
              thumbnail_count: { type: "integer", enum: [0, 1, 3, 6, 9], default: 1 },
              audio_bitrate_kbps: {
                type: "integer",
                enum: [64, 96, 128, 160, 192, 256, 320],
                default: 192,
              },
              trim_start_ms: { type: "integer", minimum: 0, maximum: 300000, default: 0 },
              trim_end_ms: {
                anyOf: [{ type: "integer", minimum: 1, maximum: 300000 }, { type: "null" }],
                default: null,
              },
              thumbnail_positions_pct: {
                anyOf: [
                  {
                    type: "array",
                    minItems: 1,
                    maxItems: 9,
                    items: { type: "integer", minimum: 0, maximum: 100 },
                  },
                  { type: "null" },
                ],
                default: null,
              },
              thumbnail_format: {
                type: "string",
                enum: ["jpeg", "webp", "png"],
                default: "jpeg",
              },
              thumbnail_max_side_px: {
                type: "integer",
                enum: [320, 640, 960, 1280],
                default: 640,
              },
              contact_sheet: { type: "boolean", default: false },
              audio_channels: {
                type: "string",
                enum: ["preserve", "mono", "stereo"],
                default: "preserve",
              },
              audio_sample_rate_hz: {
                anyOf: [{ type: "integer", enum: [44100, 48000] }, { type: "null" }],
                default: null,
              },
              normalize_loudness: { type: "boolean", default: false },
              transcode_video: { type: "boolean", default: false },
              video_max_height: { type: "integer", enum: [360, 480, 720], default: 720 },
              video_quality: {
                type: "string",
                enum: ["compact", "balanced", "high"],
                default: "balanced",
              },
            },
          },
        },
      ],
    },
  ],
} as const;
