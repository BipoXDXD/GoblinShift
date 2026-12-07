import { z } from "zod";

import { formIssue, type FormField } from "../../components/a11y/ErrorSummary";
import { TEXT } from "../../text";
import type { RecipeDraft, RecipeParameters } from "../types";

// Formulário da variante media-mill v3 (os parâmetros de v1 e v2 abrem nele, sobre os defaults da
// v3). Tipos e opções vêm do código gerado da spec; defaults, limites e bitrates por formato, que
// o tipo não carrega, vêm de GET /catalog em tempo de execução (settings.ts).
type Parameters = RecipeParameters<"media-mill">;
type AudioFormat = NonNullable<Parameters["audio_format"]>;
export type ThumbnailCount = NonNullable<Parameters["thumbnail_count"]>;
export type BitrateKbps = NonNullable<Parameters["audio_bitrate_kbps"]>;
export type ThumbnailFormat = NonNullable<Parameters["thumbnail_format"]>;
export type ThumbnailMaxSidePx = NonNullable<Parameters["thumbnail_max_side_px"]>;
export type AudioChannels = NonNullable<Parameters["audio_channels"]>;
export type AudioSampleRateHz = NonNullable<Parameters["audio_sample_rate_hz"]>;
export type VideoMaxHeight = NonNullable<Parameters["video_max_height"]>;
export type VideoQuality = NonNullable<Parameters["video_quality"]>;

export const AUDIO_FORMATS = [
  "wav",
  "flac",
  "mp3",
  "aac",
  "opus",
] as const satisfies readonly AudioFormat[];
export const LOSSY_FORMATS = ["mp3", "aac", "opus"] as const satisfies readonly AudioFormat[];
export type LossyFormat = (typeof LOSSY_FORMATS)[number];
export const BITRATES_KBPS = [
  64, 96, 128, 160, 192, 256, 320,
] as const satisfies readonly BitrateKbps[];
export const THUMBNAIL_COUNTS = [0, 1, 3, 6, 9] as const satisfies readonly ThumbnailCount[];
export const THUMBNAIL_FORMATS = [
  "jpeg",
  "webp",
  "png",
] as const satisfies readonly ThumbnailFormat[];
export const THUMBNAIL_MAX_SIDES = [
  320, 640, 960, 1280,
] as const satisfies readonly ThumbnailMaxSidePx[];
export const AUDIO_CHANNELS = [
  "preserve",
  "mono",
  "stereo",
] as const satisfies readonly AudioChannels[];
export const AUDIO_SAMPLE_RATES = [44100, 48000] as const satisfies readonly AudioSampleRateHz[];
export const VIDEO_MAX_HEIGHTS = [360, 480, 720] as const satisfies readonly VideoMaxHeight[];
export const VIDEO_QUALITIES = [
  "compact",
  "balanced",
  "high",
] as const satisfies readonly VideoQuality[];

const MAX_CUSTOM_THUMBNAILS = 9;
const MAX_PCT = 100;

/**
 * Valores do formulário com os nomes da API, menos o trecho e os instantes personalizados, que
 * ficam como texto digitado (`m:ss` e lista separada por vírgula). O índice também fica como texto.
 */
export interface MediaMillFormValues {
  readonly extract_audio: boolean;
  readonly audio_format: AudioFormat;
  /** Vazio é a primeira faixa de áudio de cada vídeo (`null` na API). */
  readonly audio_stream_index: string;
  readonly thumbnail_count: ThumbnailCount;
  readonly audio_bitrate_kbps: BitrateKbps;
  /** Vazio é o começo do vídeo. */
  readonly trim_start: string;
  /** Vazio vai até o final do vídeo (`null` na API). */
  readonly trim_end: string;
  /** Lista de inteiros crescentes `0..100` separados por vírgula; vazio é `null`. */
  readonly thumbnail_positions_pct: string;
  readonly thumbnail_format: ThumbnailFormat;
  readonly thumbnail_max_side_px: ThumbnailMaxSidePx;
  readonly contact_sheet: boolean;
  readonly audio_channels: AudioChannels;
  readonly audio_sample_rate_hz: AudioSampleRateHz | null;
  readonly normalize_loudness: boolean;
  readonly transcode_video: boolean;
  readonly video_max_height: VideoMaxHeight;
  readonly video_quality: VideoQuality;
}

/** Controles que podem ficar desabilitados pela combinação, e o que cada um envia nesse caso. */
export type MediaMillDisabledValues = Pick<
  MediaMillFormValues,
  | "audio_format"
  | "audio_stream_index"
  | "audio_bitrate_kbps"
  | "thumbnail_positions_pct"
  | "thumbnail_format"
  | "thumbnail_max_side_px"
  | "contact_sheet"
  | "audio_channels"
  | "audio_sample_rate_hz"
  | "normalize_loudness"
  | "video_max_height"
  | "video_quality"
>;

export interface MediaMillLimits {
  /** Maior `audio_stream_index` aceito; o menor é 0. */
  readonly maxStreamIndex: number;
  readonly thumbnailMaxSide: number;
  readonly maxSampleRateHz: number;
  readonly maxChannels: number;
  /** Maior ponto do trecho, em milissegundos. */
  readonly maxTrimMs: number;
  /** Teto pós-recorte para transcodificação WebM VP9, em segundos. */
  readonly maxVideoTranscodeS: number;
}

export interface MediaMillSettings {
  readonly defaults: MediaMillFormValues;
  readonly disabledValues: MediaMillDisabledValues;
  readonly limits: MediaMillLimits;
  /** Bitrates aceitos por formato com perda, na ordem do schema. */
  readonly bitratesByFormat: Readonly<Record<LossyFormat, readonly BitrateKbps[]>>;
}

export function isLossy(format: AudioFormat): format is LossyFormat {
  return LOSSY_FORMATS.some((lossy) => lossy === format);
}

const INTEGER = /^\d+$/;
// `ss` ou `m:ss`, com até três casas depois da vírgula (milissegundos).
const TRIM = /^(?:(\d+):([0-5]\d)|(\d+))(?:,(\d{1,3}))?$/;
const MS_PER_SECOND = 1000;
const SECONDS_PER_MINUTE = 60;
const MS_PER_MINUTE = SECONDS_PER_MINUTE * MS_PER_SECOND;
const FRACTION_DIGITS = 3;

/**
 * Um ponto do vídeo digitado como `ss`, `m:ss` ou `m:ss,d` (até milissegundos), em ms. Vazio ou
 * fora do formato é `null`; quem chama distingue os dois pelo texto.
 */
export function parseTrim(text: string): number | null {
  const match = TRIM.exec(text.trim());
  if (match === null) {
    return null;
  }
  const [, minutes, seconds, onlySeconds, fraction] = match;
  const wholeSeconds =
    onlySeconds === undefined
      ? Number(minutes) * SECONDS_PER_MINUTE + Number(seconds)
      : Number(onlySeconds);
  const ms = fraction === undefined ? 0 : Number(fraction.padEnd(FRACTION_DIGITS, "0"));
  return wholeSeconds * MS_PER_SECOND + ms;
}

/** Milissegundos como `m:ss`, com a fração depois da vírgula só quando há. */
export function formatTrim(ms: number): string {
  const minutes = Math.floor(ms / MS_PER_MINUTE);
  const seconds = Math.floor((ms % MS_PER_MINUTE) / MS_PER_SECOND);
  const fraction = String(ms % MS_PER_SECOND)
    .padStart(FRACTION_DIGITS, "0")
    .replace(/0+$/, "");
  const clock = `${String(minutes)}:${String(seconds).padStart(2, "0")}`;
  return fraction === "" ? clock : `${clock},${fraction}`;
}

/**
 * Lê a lista de instantes personalizados em % (`1..9` inteiros `0..100` estritamente crescentes).
 * Vazio devolve `ok: true, value: null`.
 */
export function parseThumbnailPositionsPct(
  text: string,
):
  | { readonly ok: true; readonly value: number[] | null }
  | { readonly ok: false; readonly message: string } {
  const trimmed = text.trim();
  if (trimmed === "") {
    return { ok: true, value: null };
  }
  const errors = TEXT.mediaMill.errors;
  const parts = trimmed.split(",").map((part) => part.trim());
  if (parts.some((part) => part === "")) {
    return { ok: false, message: errors.thumbnailPositionsFormat };
  }
  if (parts.length > MAX_CUSTOM_THUMBNAILS) {
    return { ok: false, message: errors.thumbnailPositionsMax(MAX_CUSTOM_THUMBNAILS) };
  }
  const numbers: number[] = [];
  let previous = -1;
  for (const part of parts) {
    if (!INTEGER.test(part)) {
      return { ok: false, message: errors.thumbnailPositionsFormat };
    }
    const value = Number(part);
    if (!Number.isInteger(value) || value < 0 || value > MAX_PCT) {
      return { ok: false, message: errors.thumbnailPositionsRange };
    }
    if (value <= previous) {
      return { ok: false, message: errors.thumbnailPositionsOrder };
    }
    previous = value;
    numbers.push(value);
  }
  return { ok: true, value: numbers };
}

/** Controles desabilitados na combinação atual, em espelho com `ParamsV3`. */
export function disabledControls(
  values: Pick<
    MediaMillFormValues,
    | "extract_audio"
    | "audio_format"
    | "thumbnail_count"
    | "thumbnail_positions_pct"
    | "transcode_video"
  >,
): {
  readonly audio: boolean;
  readonly audioBitrate: boolean;
  readonly thumbnailPositions: boolean;
  readonly thumbnails: boolean;
  readonly video: boolean;
} {
  const audio = !values.extract_audio;
  const thumbnailPositions = values.thumbnail_count !== 1;
  const thumbnails = values.thumbnail_count === 0;
  return {
    audio,
    audioBitrate: audio || !isLossy(values.audio_format),
    thumbnailPositions,
    thumbnails,
    video: !values.transcode_video,
  };
}

function effectiveThumbnailCount(
  thumbnailCount: ThumbnailCount,
  positions: readonly number[] | null,
): number {
  return positions === null ? thumbnailCount : positions.length;
}

const streamIndex = (max: number) =>
  z
    .string()
    .trim()
    .transform((text, context) => {
      if (text === "") {
        return null;
      }
      const index = INTEGER.test(text) ? Number(text) : Number.NaN;
      if (!Number.isInteger(index) || index > max) {
        context.addIssue({ code: "custom", message: TEXT.mediaMill.errors.streamIndex(max) });
        return z.NEVER;
      }
      return index;
    });

/** Ponto do trecho em ms; vazio vira `empty` (0 no início, `null` no fim). */
const trimPoint = <E extends number | null>(maxMs: number, empty: E) =>
  z
    .string()
    .trim()
    .transform((text, context): number | E => {
      if (text === "") {
        return empty;
      }
      const ms = parseTrim(text);
      if (ms === null || ms > maxMs) {
        context.addIssue({
          code: "custom",
          message: TEXT.mediaMill.errors.trim(formatTrim(maxMs)),
        });
        return z.NEVER;
      }
      return ms;
    });

const thumbnailPositions = () =>
  z.string().transform((text, context): number[] | null => {
    const parsed = parseThumbnailPositionsPct(text);
    if (!parsed.ok) {
      context.addIssue({ code: "custom", message: parsed.message });
      return z.NEVER;
    }
    return parsed.value;
  });

function literalField<T extends number>(values: readonly T[], error: { error: string }) {
  return z.union(
    values.map((value) => z.literal(value)),
    error,
  );
}

function formSchema({
  limits,
  bitratesByFormat,
}: MediaMillSettings): z.ZodType<Required<Parameters>> {
  const option = { error: TEXT.recipeFields.invalidOption };
  const errors = TEXT.mediaMill.errors;
  return z
    .object({
      extract_audio: z.boolean(),
      audio_format: z.enum(AUDIO_FORMATS, option),
      audio_stream_index: streamIndex(limits.maxStreamIndex),
      thumbnail_count: literalField(THUMBNAIL_COUNTS, option),
      audio_bitrate_kbps: literalField(BITRATES_KBPS, option),
      trim_start: trimPoint(limits.maxTrimMs, 0),
      trim_end: trimPoint(limits.maxTrimMs, null),
      thumbnail_positions_pct: thumbnailPositions(),
      thumbnail_format: z.enum(THUMBNAIL_FORMATS, option),
      thumbnail_max_side_px: literalField(THUMBNAIL_MAX_SIDES, option),
      contact_sheet: z.boolean(),
      audio_channels: z.enum(AUDIO_CHANNELS, option),
      audio_sample_rate_hz: literalField(AUDIO_SAMPLE_RATES, option).nullable(),
      normalize_loudness: z.boolean(),
      transcode_video: z.boolean(),
      video_max_height: literalField(VIDEO_MAX_HEIGHTS, option),
      video_quality: z.enum(VIDEO_QUALITIES, option),
    })
    .refine(
      (values) =>
        values.extract_audio ||
        effectiveThumbnailCount(values.thumbnail_count, values.thumbnail_positions_pct) > 0 ||
        values.transcode_video,
      {
        error: errors.noOutput,
        path: ["extract_audio"],
      },
    )
    .refine(
      (values) =>
        !isLossy(values.audio_format) ||
        bitratesByFormat[values.audio_format].includes(values.audio_bitrate_kbps),
      { error: TEXT.recipeFields.invalidOption, path: ["audio_bitrate_kbps"] },
    )
    .refine(
      (values) =>
        !(
          values.extract_audio &&
          values.audio_format === "opus" &&
          values.audio_sample_rate_hz === 44100
        ),
      { error: errors.opusSampleRate, path: ["audio_sample_rate_hz"] },
    )
    .refine(
      (values) =>
        !(
          values.contact_sheet &&
          effectiveThumbnailCount(values.thumbnail_count, values.thumbnail_positions_pct) < 2
        ),
      { error: errors.contactSheetNeedsTwo, path: ["contact_sheet"] },
    )
    .refine((values) => values.trim_end === null || values.trim_end > values.trim_start, {
      error: errors.trimEndBeforeStart,
      path: ["trim_end"],
    })
    .transform(({ trim_start, trim_end, ...rest }): Required<Parameters> => ({
      ...rest,
      trim_start_ms: trim_start,
      trim_end_ms: trim_end,
    }));
}

function effectiveValues(
  values: MediaMillFormValues,
  fallback: MediaMillDisabledValues,
): MediaMillFormValues {
  const disabled = disabledControls(values);
  return {
    ...values,
    ...(disabled.audio
      ? {
          audio_format: fallback.audio_format,
          audio_stream_index: fallback.audio_stream_index,
          audio_bitrate_kbps: fallback.audio_bitrate_kbps,
          audio_channels: fallback.audio_channels,
          audio_sample_rate_hz: fallback.audio_sample_rate_hz,
          normalize_loudness: fallback.normalize_loudness,
        }
      : disabled.audioBitrate
        ? { audio_bitrate_kbps: fallback.audio_bitrate_kbps }
        : {}),
    ...(disabled.thumbnailPositions
      ? { thumbnail_positions_pct: fallback.thumbnail_positions_pct }
      : {}),
    ...(disabled.thumbnails
      ? {
          thumbnail_format: fallback.thumbnail_format,
          thumbnail_max_side_px: fallback.thumbnail_max_side_px,
          contact_sheet: fallback.contact_sheet,
        }
      : {}),
    ...(disabled.video
      ? {
          video_max_height: fallback.video_max_height,
          video_quality: fallback.video_quality,
        }
      : {}),
  };
}

/**
 * Valida o formulário e monta o comando com todos os parâmetros explícitos, ou devolve os erros já
 * apontando o id de cada campo. Controles desabilitados vão com o default do catálogo (ADR 078),
 * sem cobrar o que a pessoa não pode mudar.
 */
export function parseMediaMill(
  values: MediaMillFormValues,
  settings: MediaMillSettings,
): RecipeDraft<"media-mill"> {
  const effective = effectiveValues(values, settings.disabledValues);
  const result = formSchema(settings).safeParse(effective);
  if (!result.success) {
    return {
      ok: false,
      issues: result.error.issues.map((issue) =>
        formIssue(mediaMillField(issue.path.map(String)), issue.message),
      ),
    };
  }
  return {
    ok: true,
    command: { recipe_id: "media-mill", recipe_version: 3, parameters: result.data },
  };
}

const ID_PREFIX = "media-mill";
// Os mesmos rótulos do formulário (MediaMillFields): resolvidos em tempo de chamada para seguir troca de idioma.
function labels(): Readonly<Record<keyof MediaMillFormValues, string>> {
  const t = TEXT.mediaMill;
  return {
    extract_audio: t.extractAudio,
    audio_format: t.audioFormat,
    audio_stream_index: t.audioStreamIndex,
    thumbnail_count: t.thumbnailCount,
    audio_bitrate_kbps: t.audioBitrate,
    trim_start: t.trimStart,
    trim_end: t.trimEnd,
    thumbnail_positions_pct: t.thumbnailPositions,
    thumbnail_format: t.thumbnailFormat,
    thumbnail_max_side_px: t.thumbnailMaxSide,
    contact_sheet: t.contactSheet,
    audio_channels: t.audioChannels,
    audio_sample_rate_hz: t.audioSampleRate,
    normalize_loudness: t.normalizeLoudness,
    transcode_video: t.transcodeVideo,
    video_max_height: t.videoMaxHeight,
    video_quality: t.videoQuality,
  };
}

// O nome na API dos campos que o formulário guarda como texto com outro nome.
const API_NAMES: ReadonlyMap<string, keyof MediaMillFormValues> = new Map([
  ["trim_start_ms", "trim_start"],
  ["trim_end_ms", "trim_end"],
]);

/** Controle para um caminho de erro relativo a `parameters`; `null` fora do formulário. */
export function mediaMillField(path: readonly (string | number)[]): FormField | null {
  const [first] = path.map(String);
  const field = first === undefined ? undefined : (API_NAMES.get(first) ?? first);
  const current = labels();
  return field !== undefined && isFormField(field, current)
    ? { fieldId: fieldId(field), label: current[field] }
    : null;
}

function isFormField(
  field: string,
  current: Readonly<Record<keyof MediaMillFormValues, string>>,
): field is keyof MediaMillFormValues {
  return Object.hasOwn(current, field);
}

export function fieldId(field: string): string {
  return `${ID_PREFIX}-${field}`;
}
