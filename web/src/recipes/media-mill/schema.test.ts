import { afterEach, describe, expect, expectTypeOf, it } from "vitest";

import { setLocale } from "../../i18n/locale";
import type { RecipeDraft, RecipeParameters } from "../types";
import type {
  AUDIO_CHANNELS,
  AUDIO_FORMATS,
  AUDIO_SAMPLE_RATES,
  BITRATES_KBPS,
  THUMBNAIL_COUNTS,
  THUMBNAIL_FORMATS,
  THUMBNAIL_MAX_SIDES,
  VIDEO_MAX_HEIGHTS,
  VIDEO_QUALITIES,
} from "./schema";
import {
  formatTrim,
  mediaMillField,
  parseMediaMill,
  parseThumbnailPositionsPct,
  parseTrim,
  type MediaMillFormValues,
  type MediaMillSettings,
} from "./schema";

const SETTINGS: MediaMillSettings = {
  defaults: {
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
  },
  disabledValues: {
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
  },
  limits: {
    maxStreamIndex: 15,
    thumbnailMaxSide: 640,
    maxSampleRateHz: 48000,
    maxChannels: 2,
    maxTrimMs: 300000,
    maxVideoTranscodeS: 60,
  },
  bitratesByFormat: {
    mp3: [128, 160, 192, 256, 320],
    aac: [96, 128, 160, 192, 256],
    opus: [64, 96, 128, 160, 192],
  },
};

function values(overrides: Partial<MediaMillFormValues> = {}): MediaMillFormValues {
  return { ...SETTINGS.defaults, ...overrides };
}

function parametersOf(draft: RecipeDraft<"media-mill">) {
  if (!draft.ok) {
    throw new Error(`rascunho inválido: ${JSON.stringify(draft.issues)}`);
  }
  return draft.command.parameters;
}

function issuesOf(draft: RecipeDraft<"media-mill">) {
  if (draft.ok) {
    throw new Error("rascunho deveria ser inválido");
  }
  return draft.issues;
}

afterEach(async () => {
  await setLocale("pt-BR");
});

describe("constantes espelham os tipos gerados", () => {
  it("formatos, bitrates, canais, taxas, miniaturas e vídeo", () => {
    expectTypeOf<(typeof AUDIO_FORMATS)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["audio_format"]>
    >();
    expectTypeOf<(typeof BITRATES_KBPS)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["audio_bitrate_kbps"]>
    >();
    expectTypeOf<(typeof THUMBNAIL_COUNTS)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["thumbnail_count"]>
    >();
    expectTypeOf<(typeof THUMBNAIL_FORMATS)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["thumbnail_format"]>
    >();
    expectTypeOf<(typeof THUMBNAIL_MAX_SIDES)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["thumbnail_max_side_px"]>
    >();
    expectTypeOf<(typeof AUDIO_CHANNELS)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["audio_channels"]>
    >();
    expectTypeOf<(typeof AUDIO_SAMPLE_RATES)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["audio_sample_rate_hz"]>
    >();
    expectTypeOf<(typeof VIDEO_MAX_HEIGHTS)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["video_max_height"]>
    >();
    expectTypeOf<(typeof VIDEO_QUALITIES)[number]>().toEqualTypeOf<
      NonNullable<RecipeParameters<"media-mill">["video_quality"]>
    >();
  });
});

describe("parseTrim", () => {
  it.each([
    ["75", 75000],
    ["1:15", 75000],
    ["1:15,5", 75500],
    ["", null],
  ])("lê %j como %j ms", (text, ms) => {
    expect(parseTrim(text)).toBe(ms);
  });

  it.each([
    ["0:00,125", 125],
    [" 10:00 ", 600000],
    ["75,25", 75250],
  ])("aceita %j como %i ms", (text, ms) => {
    expect(parseTrim(text)).toBe(ms);
  });

  it.each(["1:5", "1:60", "1.5", "1:15.5", "1:15,1234", "-1", "abc", "1:2:3", ":15"])(
    "%j não é um ponto do vídeo",
    (text) => {
      expect(parseTrim(text)).toBeNull();
    },
  );
});

describe("formatTrim", () => {
  it.each([
    [0, "0:00"],
    [75000, "1:15"],
    [75500, "1:15,5"],
    [600125, "10:00,125"],
  ])("%i ms vira %j", (ms, text) => {
    expect(formatTrim(ms)).toBe(text);
  });
});

describe("parseThumbnailPositionsPct", () => {
  it("aceita vazio como null e lista crescente de 1..9 inteiros 0..100", () => {
    expect(parseThumbnailPositionsPct("   ")).toEqual({ ok: true, value: null });
    expect(parseThumbnailPositionsPct("0, 25, 50, 100")).toEqual({
      ok: true,
      value: [0, 25, 50, 100],
    });
    expect(parseThumbnailPositionsPct("1,2,3,4,5,6,7,8,9")).toEqual({
      ok: true,
      value: [1, 2, 3, 4, 5, 6, 7, 8, 9],
    });
  });

  it.each([
    ["10,", "vírgula sobrando"],
    ["1,2,3,4,5,6,7,8,9,10", "mais de 9 posições"],
    ["10, 101", "acima de 100"],
    ["10, 10", "repetido"],
    ["50, 10", "decrescente"],
    ["10, 12.5", "decimal"],
    ["-1, 10", "negativo"],
    ["abc", "texto"],
  ])("recusa %j (%s)", (raw) => {
    expect(parseThumbnailPositionsPct(raw)).toMatchObject({ ok: false });
  });
});

describe("parseMediaMill", () => {
  it("produz o comando da versão 3 com MP3 a 192 kbps e sem corte", () => {
    expect(parseMediaMill(values({ audio_format: "mp3" }), SETTINGS)).toEqual({
      ok: true,
      command: {
        recipe_id: "media-mill",
        recipe_version: 3,
        parameters: {
          extract_audio: true,
          audio_format: "mp3",
          audio_stream_index: null,
          thumbnail_count: 1,
          audio_bitrate_kbps: 192,
          trim_start_ms: 0,
          trim_end_ms: null,
          thumbnail_positions_pct: null,
          thumbnail_format: "jpeg",
          thumbnail_max_side_px: 640,
          contact_sheet: false,
          audio_channels: "preserve",
          audio_sample_rate_hz: null,
          normalize_loudness: false,
          transcode_video: false,
          video_max_height: 720,
          video_quality: "balanced",
        },
      },
    });
  });

  it("o trecho vai em milissegundos", () => {
    const draft = parseMediaMill(values({ trim_start: "0:30", trim_end: "1:15,5" }), SETTINGS);

    expect(parametersOf(draft)).toMatchObject({ trim_start_ms: 30000, trim_end_ms: 75500 });
  });

  it.each([
    ["0:30", "0:30"],
    ["1:00", "0:59"],
  ])("fim do corte igual ou antes do início aponta o campo (%s a %s)", (start, end) => {
    const issues = issuesOf(parseMediaMill(values({ trim_start: start, trim_end: end }), SETTINGS));

    expect(issues).toEqual([
      {
        fieldId: "media-mill-trim_end",
        label: "Fim do trecho",
        message: "O fim do trecho precisa vir depois do início.",
      },
    ]);
  });

  it.each([
    ["trim_start", "1.5", "media-mill-trim_start", "Início do trecho"],
    ["trim_end", "5:00,001", "media-mill-trim_end", "Fim do trecho"],
  ] as const)("%s %j fora do formato ou do limite aponta o campo", (field, text, id, label) => {
    const issues = issuesOf(parseMediaMill(values({ [field]: text }), SETTINGS));

    expect(issues).toEqual([
      {
        fieldId: id,
        label,
        message: "Use m:ss, como 1:15, ou segundos, como 75. O máximo é 5:00.",
      },
    ]);
  });

  it("formato sem perda leva o bitrate default, sem cobrar o que está desabilitado", () => {
    const draft = parseMediaMill(
      values({ audio_format: "flac", audio_bitrate_kbps: 320 }),
      SETTINGS,
    );

    expect(parametersOf(draft)).toMatchObject({ audio_format: "flac", audio_bitrate_kbps: 192 });
  });

  it("bitrate fora da lista do formato é recusado no campo", () => {
    const issues = issuesOf(
      parseMediaMill(values({ audio_format: "aac", audio_bitrate_kbps: 320 }), SETTINGS),
    );

    expect(issues).toEqual([
      {
        fieldId: "media-mill-audio_bitrate_kbps",
        label: "Qualidade do áudio, em kbps",
        message: "Escolha uma das opções.",
      },
    ]);
  });

  it("recusa opus com 44100 Hz no campo de taxa de amostragem", () => {
    const issues = issuesOf(
      parseMediaMill(
        values({ extract_audio: true, audio_format: "opus", audio_sample_rate_hz: 44100 }),
        SETTINGS,
      ),
    );

    expect(issues).toEqual([
      {
        fieldId: "media-mill-audio_sample_rate_hz",
        label: "Taxa de amostragem",
        message: "Opus opera apenas a 48 kHz; escolha Original ou 48 kHz.",
      },
    ]);
  });

  it("aceita opus com 48000 Hz ou taxa automática", () => {
    expect(
      parametersOf(
        parseMediaMill(values({ audio_format: "opus", audio_sample_rate_hz: 48000 }), SETTINGS),
      ),
    ).toMatchObject({ audio_format: "opus", audio_sample_rate_hz: 48000 });
    expect(
      parametersOf(
        parseMediaMill(values({ audio_format: "opus", audio_sample_rate_hz: null }), SETTINGS),
      ),
    ).toMatchObject({ audio_format: "opus", audio_sample_rate_hz: null });
  });

  it("recusa contact_sheet com menos de 2 miniaturas (contagem 1 ou 1 posição)", () => {
    expect(
      issuesOf(parseMediaMill(values({ thumbnail_count: 1, contact_sheet: true }), SETTINGS)),
    ).toEqual([
      {
        fieldId: "media-mill-contact_sheet",
        label: "Montar tira de contato (grade única)",
        message: "A tira de contato exige ao menos 2 miniaturas.",
      },
    ]);

    expect(
      issuesOf(
        parseMediaMill(
          values({ thumbnail_count: 1, thumbnail_positions_pct: "25", contact_sheet: true }),
          SETTINGS,
        ),
      ),
    ).toEqual([
      {
        fieldId: "media-mill-contact_sheet",
        label: "Montar tira de contato (grade única)",
        message: "A tira de contato exige ao menos 2 miniaturas.",
      },
    ]);
  });

  it("aceita contact_sheet com >= 2 posições personalizadas ou >= 3 miniaturas", () => {
    expect(
      parametersOf(
        parseMediaMill(
          values({
            extract_audio: false,
            thumbnail_count: 1,
            thumbnail_positions_pct: "10, 90",
            thumbnail_format: "webp",
            thumbnail_max_side_px: 1280,
            contact_sheet: true,
          }),
          SETTINGS,
        ),
      ),
    ).toMatchObject({
      extract_audio: false,
      thumbnail_count: 1,
      thumbnail_positions_pct: [10, 90],
      thumbnail_format: "webp",
      thumbnail_max_side_px: 1280,
      contact_sheet: true,
    });
  });

  it("posições personalizadas inválidas apontam thumbnail_positions_pct", () => {
    expect(
      issuesOf(
        parseMediaMill(values({ thumbnail_count: 1, thumbnail_positions_pct: "50, 10" }), SETTINGS),
      ),
    ).toEqual([
      {
        fieldId: "media-mill-thumbnail_positions_pct",
        label: "Instantes personalizados (%)",
        message: "As posições devem estar em ordem estritamente crescente (sem repetir).",
      },
    ]);
  });

  it("com thumbnail_count != 1, thumbnail_positions_pct desabilitado envia null", () => {
    expect(
      parametersOf(
        parseMediaMill(
          values({ thumbnail_count: 6, thumbnail_positions_pct: "invalido" }),
          SETTINGS,
        ),
      ),
    ).toMatchObject({ thumbnail_count: 6, thumbnail_positions_pct: null });
  });

  it("sem miniaturas, formato, lado máximo, posições e tira de contato voltam aos defaults", () => {
    expect(
      parametersOf(
        parseMediaMill(
          values({
            thumbnail_count: 0,
            thumbnail_positions_pct: "10, 20",
            thumbnail_format: "png",
            thumbnail_max_side_px: 1280,
            contact_sheet: true,
          }),
          SETTINGS,
        ),
      ),
    ).toMatchObject({
      thumbnail_count: 0,
      thumbnail_positions_pct: null,
      thumbnail_format: "jpeg",
      thumbnail_max_side_px: 640,
      contact_sheet: false,
    });
  });

  it("sem transcode_video, altura e qualidade de vídeo voltam aos defaults", () => {
    expect(
      parametersOf(
        parseMediaMill(
          values({
            transcode_video: false,
            video_max_height: 360,
            video_quality: "high",
          }),
          SETTINGS,
        ),
      ),
    ).toMatchObject({
      transcode_video: false,
      video_max_height: 720,
      video_quality: "balanced",
    });
  });

  it.each([
    ["0", 0],
    [" 15 ", 15],
  ])("faixa %j vira o número %i", (text, index) => {
    const draft = parseMediaMill(values({ audio_stream_index: text }), SETTINGS);

    expect(parametersOf(draft).audio_stream_index).toBe(index);
  });

  it.each(["16", "-1", "1.5", "abc", "1e1"])("faixa %j é recusada no campo", (text) => {
    const issues = issuesOf(parseMediaMill(values({ audio_stream_index: text }), SETTINGS));

    expect(issues).toEqual([
      {
        fieldId: "media-mill-audio_stream_index",
        label: "Faixa de áudio",
        message: "Deixe vazio ou informe um número inteiro de 0 a 15.",
      },
    ]);
  });

  it("sem áudio, opções de áudio voltam aos defaults e o restante continua", () => {
    const draft = parseMediaMill(
      values({
        extract_audio: false,
        audio_format: "opus",
        audio_stream_index: "abc",
        audio_bitrate_kbps: 64,
        audio_channels: "mono",
        audio_sample_rate_hz: 44100,
        normalize_loudness: true,
        trim_start: "0:10",
      }),
      SETTINGS,
    );

    expect(parametersOf(draft)).toEqual({
      extract_audio: false,
      audio_format: "wav",
      audio_stream_index: null,
      thumbnail_count: 1,
      audio_bitrate_kbps: 192,
      trim_start_ms: 10000,
      trim_end_ms: null,
      thumbnail_positions_pct: null,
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

  it("sem nenhuma saída (nem áudio, nem miniaturas, nem WebM), o erro aponta a extração", () => {
    const issues = issuesOf(
      parseMediaMill(
        values({ extract_audio: false, thumbnail_count: 0, transcode_video: false }),
        SETTINGS,
      ),
    );

    expect(issues).toEqual([
      {
        fieldId: "media-mill-extract_audio",
        label: "Extrair o áudio",
        message:
          "Peça ao menos uma saída: extraia o áudio, escolha miniaturas ou ative a conversão para WebM.",
      },
    ]);
  });

  it("só transcode_video, sem áudio e sem miniaturas, é válido", () => {
    expect(
      parametersOf(
        parseMediaMill(
          values({
            extract_audio: false,
            thumbnail_count: 0,
            transcode_video: true,
            video_max_height: 480,
            video_quality: "high",
          }),
          SETTINGS,
        ),
      ),
    ).toMatchObject({
      extract_audio: false,
      thumbnail_count: 0,
      transcode_video: true,
      video_max_height: 480,
      video_quality: "high",
    });
  });

  it("traduz rótulos e erros dinamicamente ao trocar para EN", async () => {
    await setLocale("en");
    const issues = issuesOf(
      parseMediaMill(
        values({ extract_audio: true, audio_format: "opus", audio_sample_rate_hz: 44100 }),
        SETTINGS,
      ),
    );

    expect(issues).toEqual([
      {
        fieldId: "media-mill-audio_sample_rate_hz",
        label: "Sample rate",
        message: "Opus operates only at 48 kHz; choose Original or 48 kHz.",
      },
    ]);
  });
});

describe("mediaMillField", () => {
  it.each([
    [["audio_stream_index"], "media-mill-audio_stream_index", "Faixa de áudio"],
    [["thumbnail_count"], "media-mill-thumbnail_count", "Miniaturas"],
    [["audio_bitrate_kbps"], "media-mill-audio_bitrate_kbps", "Qualidade do áudio, em kbps"],
    [["trim_start_ms"], "media-mill-trim_start", "Início do trecho"],
    [["trim_end_ms"], "media-mill-trim_end", "Fim do trecho"],
    [
      ["thumbnail_positions_pct"],
      "media-mill-thumbnail_positions_pct",
      "Instantes personalizados (%)",
    ],
    [["thumbnail_format"], "media-mill-thumbnail_format", "Formato das miniaturas"],
    [["thumbnail_max_side_px"], "media-mill-thumbnail_max_side_px", "Lado máximo da miniatura"],
    [["contact_sheet"], "media-mill-contact_sheet", "Montar tira de contato (grade única)"],
    [["audio_channels"], "media-mill-audio_channels", "Canais do áudio"],
    [["audio_sample_rate_hz"], "media-mill-audio_sample_rate_hz", "Taxa de amostragem"],
    [["normalize_loudness"], "media-mill-normalize_loudness", "Normalizar volume (EBU R128)"],
    [["transcode_video"], "media-mill-transcode_video", "Converter vídeo curto para WebM (VP9)"],
    [["video_max_height"], "media-mill-video_max_height", "Altura máxima do vídeo"],
    [["video_quality"], "media-mill-video_quality", "Qualidade do vídeo WebM"],
  ])("%j → %s (%s)", (path, fieldId, label) => {
    expect(mediaMillField(path)).toEqual({ fieldId, label });
  });

  it.each([[[]], [["inventado"]]])("caminho sem campo %j → null", (path) => {
    expect(mediaMillField(path)).toBeNull();
  });
});
