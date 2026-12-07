import { z } from "zod";

import type { CatalogVersion } from "../../catalog/api";
import {
  AUDIO_CHANNELS,
  AUDIO_FORMATS,
  AUDIO_SAMPLE_RATES,
  BITRATES_KBPS,
  formatTrim,
  LOSSY_FORMATS,
  THUMBNAIL_COUNTS,
  THUMBNAIL_FORMATS,
  THUMBNAIL_MAX_SIDES,
  VIDEO_MAX_HEIGHTS,
  VIDEO_QUALITIES,
  type AudioSampleRateHz,
  type BitrateKbps,
  type LossyFormat,
  type MediaMillSettings,
  type ThumbnailCount,
  type ThumbnailMaxSidePx,
  type VideoMaxHeight,
} from "./schema";

function literalUnion<T extends number>(values: readonly T[]) {
  return z.union(values.map((value) => z.literal(value)));
}

const thumbnailCount = literalUnion(THUMBNAIL_COUNTS);
const bitrate = literalUnion(BITRATES_KBPS);
const thumbnailMaxSide = literalUnion(THUMBNAIL_MAX_SIDES);
const sampleRate = literalUnion(AUDIO_SAMPLE_RATES);
const videoMaxHeight = literalUnion(VIDEO_MAX_HEIGHTS);

const defaultsSchema = z.object({
  extract_audio: z.boolean(),
  audio_format: z.enum(AUDIO_FORMATS),
  audio_stream_index: z.int().nonnegative().nullable(),
  thumbnail_count: thumbnailCount,
  audio_bitrate_kbps: bitrate,
  trim_start_ms: z.int().nonnegative(),
  trim_end_ms: z.int().positive().nullable(),
  thumbnail_positions_pct: z.array(z.int().min(0).max(100)).min(1).max(9).nullable(),
  thumbnail_format: z.enum(THUMBNAIL_FORMATS),
  thumbnail_max_side_px: thumbnailMaxSide,
  contact_sheet: z.boolean(),
  audio_channels: z.enum(AUDIO_CHANNELS),
  audio_sample_rate_hz: sampleRate.nullable(),
  normalize_loudness: z.boolean(),
  transcode_video: z.boolean(),
  video_max_height: videoMaxHeight,
  video_quality: z.enum(VIDEO_QUALITIES),
});

/** `maximum` do primeiro ramo inteiro de um `anyOf` (o outro é `null`). */
const integerMaximum = z.object({
  anyOf: z.array(z.unknown()).transform((options) =>
    options.flatMap((candidate) => {
      const integer = z
        .object({ type: z.literal("integer"), maximum: z.int() })
        .safeParse(candidate);
      return integer.success ? [integer.data.maximum] : [];
    }),
  ),
});

// Um ramo do `allOf`: "se audio_format é X, audio_bitrate_kbps é um destes" (ADR 063, D6).
const bitrateRule = z.object({
  if: z.object({
    properties: z.object({ audio_format: z.object({ const: z.enum(LOSSY_FORMATS) }) }),
  }),
  then: z.object({
    properties: z.object({ audio_bitrate_kbps: z.object({ enum: z.array(bitrate).nonempty() }) }),
  }),
});

const schemaBounds = z.object({
  properties: z.object({
    audio_format: z.object({ default: z.enum(AUDIO_FORMATS) }),
    audio_stream_index: integerMaximum,
    audio_bitrate_kbps: z.object({ default: bitrate }),
    trim_start_ms: z.object({ maximum: z.int().positive() }),
    thumbnail_format: z.object({ default: z.enum(THUMBNAIL_FORMATS) }),
    thumbnail_max_side_px: z.object({ default: thumbnailMaxSide }),
    contact_sheet: z.object({ default: z.boolean() }),
    audio_channels: z.object({ default: z.enum(AUDIO_CHANNELS) }),
    normalize_loudness: z.object({ default: z.boolean() }),
    video_max_height: z.object({ default: videoMaxHeight }),
    video_quality: z.object({ default: z.enum(VIDEO_QUALITIES) }),
  }),
  allOf: z.array(z.unknown()),
});

const limitsSchema = z.object({
  thumbnail_max_side_px: z.int().positive(),
  max_audio_sample_rate_hz: z.int().positive(),
  max_audio_channels: z.int().positive(),
  max_video_transcode_s: z.int().positive(),
});

/** Os bitrates de cada formato com perda; `null` se faltar algum. */
function bitratesByFormat(
  rules: readonly unknown[],
): Readonly<Record<LossyFormat, readonly BitrateKbps[]>> | null {
  const found = new Map<LossyFormat, readonly BitrateKbps[]>();
  for (const candidate of rules) {
    const rule = bitrateRule.safeParse(candidate);
    if (rule.success) {
      found.set(
        rule.data.if.properties.audio_format.const,
        rule.data.then.properties.audio_bitrate_kbps.enum,
      );
    }
  }
  const [mp3, aac, opus] = LOSSY_FORMATS.map((format) => found.get(format));
  return mp3 === undefined || aac === undefined || opus === undefined ? null : { mp3, aac, opus };
}

function asThumbnailCount(value: z.infer<typeof thumbnailCount>): ThumbnailCount {
  return value;
}

function asThumbnailMaxSide(value: z.infer<typeof thumbnailMaxSide>): ThumbnailMaxSidePx {
  return value;
}

function asSampleRate(value: z.infer<typeof sampleRate> | null): AudioSampleRateHz | null {
  return value;
}

function asVideoMaxHeight(value: z.infer<typeof videoMaxHeight>): VideoMaxHeight {
  return value;
}

/**
 * `null` quando o catálogo não traz a versão no formato que este formulário conhece (v1 ou v2,
 * sem os campos v3, por exemplo). Os defaults do schema são o que um controle desabilitado envia:
 * os `defaults` da versão podem chegar trocados pelos de um preset (WorkbenchPage).
 */
export function mediaMillSettings(
  version: Pick<CatalogVersion, "defaults" | "limits" | "parameters_schema">,
): MediaMillSettings | null {
  const defaults = defaultsSchema.safeParse(version.defaults);
  const bounds = schemaBounds.safeParse(version.parameters_schema);
  const limits = limitsSchema.safeParse(version.limits);
  if (!defaults.success || !bounds.success || !limits.success) {
    return null;
  }
  const properties = bounds.data.properties;
  const [maxStreamIndex] = properties.audio_stream_index.anyOf;
  const bitrates = bitratesByFormat(bounds.data.allOf);
  if (maxStreamIndex === undefined || bitrates === null) {
    return null;
  }
  const values = defaults.data;
  return {
    defaults: {
      extract_audio: values.extract_audio,
      audio_format: values.audio_format,
      audio_stream_index:
        values.audio_stream_index === null ? "" : String(values.audio_stream_index),
      thumbnail_count: asThumbnailCount(values.thumbnail_count),
      audio_bitrate_kbps: values.audio_bitrate_kbps,
      trim_start: values.trim_start_ms === 0 ? "" : formatTrim(values.trim_start_ms),
      trim_end: values.trim_end_ms === null ? "" : formatTrim(values.trim_end_ms),
      thumbnail_positions_pct:
        values.thumbnail_positions_pct === null ? "" : values.thumbnail_positions_pct.join(", "),
      thumbnail_format: values.thumbnail_format,
      thumbnail_max_side_px: asThumbnailMaxSide(values.thumbnail_max_side_px),
      contact_sheet: values.contact_sheet,
      audio_channels: values.audio_channels,
      audio_sample_rate_hz: asSampleRate(values.audio_sample_rate_hz),
      normalize_loudness: values.normalize_loudness,
      transcode_video: values.transcode_video,
      video_max_height: asVideoMaxHeight(values.video_max_height),
      video_quality: values.video_quality,
    },
    disabledValues: {
      audio_format: properties.audio_format.default,
      audio_stream_index: "",
      audio_bitrate_kbps: properties.audio_bitrate_kbps.default,
      thumbnail_positions_pct: "",
      thumbnail_format: properties.thumbnail_format.default,
      thumbnail_max_side_px: asThumbnailMaxSide(properties.thumbnail_max_side_px.default),
      contact_sheet: properties.contact_sheet.default,
      audio_channels: properties.audio_channels.default,
      audio_sample_rate_hz: null,
      normalize_loudness: properties.normalize_loudness.default,
      video_max_height: asVideoMaxHeight(properties.video_max_height.default),
      video_quality: properties.video_quality.default,
    },
    limits: {
      maxStreamIndex,
      thumbnailMaxSide: limits.data.thumbnail_max_side_px,
      maxSampleRateHz: limits.data.max_audio_sample_rate_hz,
      maxChannels: limits.data.max_audio_channels,
      maxTrimMs: properties.trim_start_ms.maximum,
      maxVideoTranscodeS: limits.data.max_video_transcode_s,
    },
    bitratesByFormat: bitrates,
  };
}
