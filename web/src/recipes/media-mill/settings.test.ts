import { describe, expect, it } from "vitest";

import { catalogVersion } from "../../test/catalog";
import { mediaMillSettings } from "./settings";

const version = catalogVersion("media-mill");
const schema = version.parameters_schema;
// Os ramos do `allOf` da v2/v3; o tipo do catálogo de exemplo é a união das receitas.
const bitrateRules = "allOf" in schema ? schema.allOf : [];

describe("mediaMillSettings", () => {
  it("defaults do catálogo viram os valores iniciais do formulário", () => {
    expect(mediaMillSettings(version)?.defaults).toEqual({
      extract_audio: true,
      audio_format: "wav",
      audio_stream_index: "",
      thumbnail_count: 1,
      audio_bitrate_kbps: 192,
      trim_start: "",
      trim_end: "",
      thumbnail_positions_pct: "",
      thumbnail_format: "jpeg",
      thumbnail_max_side_px: 640,
      contact_sheet: false,
      audio_channels: "preserve",
      audio_sample_rate_hz: null,
      normalize_loudness: false,
      transcode_video: false,
      video_max_height: 720,
      video_quality: "balanced",
    });
  });

  it("disabledValues seguem os defaults do schema mesmo com defaults de preset", () => {
    const presetVersion = {
      ...version,
      defaults: {
        ...version.defaults,
        audio_format: "mp3",
        audio_bitrate_kbps: 128,
        audio_channels: "mono",
        normalize_loudness: true,
        thumbnail_format: "webp",
        thumbnail_max_side_px: 1280,
        contact_sheet: true,
        video_max_height: 480,
        video_quality: "high",
      },
    };

    expect(mediaMillSettings(presetVersion)?.disabledValues).toEqual({
      audio_format: "wav",
      audio_stream_index: "",
      audio_bitrate_kbps: 192,
      thumbnail_positions_pct: "",
      thumbnail_format: "jpeg",
      thumbnail_max_side_px: 640,
      contact_sheet: false,
      audio_channels: "preserve",
      audio_sample_rate_hz: null,
      normalize_loudness: false,
      video_max_height: 720,
      video_quality: "balanced",
    });
  });

  it("limites do catálogo e faixas do índice, trecho e teto WebM no schema", () => {
    expect(mediaMillSettings(version)?.limits).toEqual({
      maxStreamIndex: 15,
      thumbnailMaxSide: 640,
      maxSampleRateHz: 48000,
      maxChannels: 2,
      maxTrimMs: 300000,
      maxVideoTranscodeS: 60,
    });
  });

  it("lê os bitrates de cada formato com perda do allOf do schema", () => {
    expect(mediaMillSettings(version)?.bitratesByFormat).toEqual({
      mp3: [128, 160, 192, 256, 320],
      aac: [96, 128, 160, 192, 256],
      opus: [64, 96, 128, 160, 192],
    });
  });

  it("índice, trecho e posições personalizadas default viram texto", () => {
    const settings = mediaMillSettings({
      ...version,
      defaults: {
        ...version.defaults,
        audio_stream_index: 2,
        trim_start_ms: 75500,
        trim_end_ms: 90000,
        thumbnail_positions_pct: [10, 50, 90],
      },
    });

    expect(settings?.defaults).toMatchObject({
      audio_stream_index: "2",
      trim_start: "1:15,5",
      trim_end: "1:30",
      thumbnail_positions_pct: "10, 50, 90",
    });
  });

  it.each([
    [
      "miniaturas fora de 0, 1, 3, 6 e 9",
      { defaults: { ...version.defaults, thumbnail_count: 2 } },
    ],
    ["formato desconhecido", { defaults: { ...version.defaults, audio_format: "ogg" } }],
    ["bitrate desconhecido", { defaults: { ...version.defaults, audio_bitrate_kbps: 100 } }],
    [
      "formato de miniatura desconhecido",
      { defaults: { ...version.defaults, thumbnail_format: "avif" } },
    ],
    [
      "lado máximo de miniatura desconhecido",
      { defaults: { ...version.defaults, thumbnail_max_side_px: 500 } },
    ],
    [
      "taxa de amostragem desconhecida",
      { defaults: { ...version.defaults, audio_sample_rate_hz: 96000 } },
    ],
    [
      "altura máxima de vídeo desconhecida",
      { defaults: { ...version.defaults, video_max_height: 1080 } },
    ],
    ["defaults da v2, sem os campos da v3", { defaults: catalogVersion("media-mill", 2).defaults }],
    ["limite ausente", { limits: { max_inputs: 5 } }],
    [
      "schema sem faixa inteira",
      {
        parameters_schema: {
          ...schema,
          properties: { ...schema.properties, audio_stream_index: {} },
        },
      },
    ],
    [
      "schema sem teto do trecho",
      { parameters_schema: { ...schema, properties: { ...schema.properties, trim_start_ms: {} } } },
    ],
    ["schema sem bitrates por formato", { parameters_schema: { ...schema, allOf: [] } }],
    [
      "schema sem um dos formatos com perda",
      { parameters_schema: { ...schema, allOf: bitrateRules.slice(1) } },
    ],
  ])("%s → null", (_, override) => {
    expect(mediaMillSettings({ ...version, ...override })).toBeNull();
  });
});
