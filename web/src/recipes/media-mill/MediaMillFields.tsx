import { useId, useState, type ReactElement, type ReactNode } from "react";

import { Field } from "../../components/a11y/Field";
import { FieldGroup } from "../../components/a11y/FieldGroup";
import { TEXT } from "../../text";
import type { RecipeFieldsProps } from "../types";
import { useDraftLocaleSync } from "../useDraftLocaleSync";
import {
  AUDIO_CHANNELS,
  AUDIO_FORMATS,
  AUDIO_SAMPLE_RATES,
  disabledControls,
  fieldId,
  isLossy,
  parseMediaMill,
  THUMBNAIL_COUNTS,
  THUMBNAIL_FORMATS,
  THUMBNAIL_MAX_SIDES,
  VIDEO_MAX_HEIGHTS,
  VIDEO_QUALITIES,
  type MediaMillFormValues,
  type MediaMillSettings,
} from "./schema";

const HZ_PER_KHZ = 1000;

function withReason(
  description: string | undefined,
  disabledHint: string | null,
): string | undefined {
  const parts = [description, disabledHint].filter((part) => part !== undefined && part !== null);
  return parts.length === 0 ? undefined : parts.join(" ");
}

function FormSection({
  title,
  first = false,
  children,
}: {
  readonly title: string;
  readonly first?: boolean;
  readonly children: ReactNode;
}): ReactElement {
  const headingId = useId();
  return (
    <section
      aria-labelledby={headingId}
      className={
        first ? "flex flex-col gap-6" : "flex flex-col gap-6 border-t border-line-soft pt-6"
      }
    >
      <h3 id={headingId} className="font-display text-lg font-semibold text-fg">
        {title}
      </h3>
      {children}
    </section>
  );
}

/**
 * Formulário do Media Mill v3 (ADR 078), escrito à mão (2.2), com defaults, limites e bitrates do
 * catálogo. Controles sem efeito na combinação atual ficam visíveis e desabilitados, com o motivo
 * na descrição e mostrando o valor default que será enviado no comando.
 */
export function MediaMillFields({
  settings,
  errors,
  onDraftChange,
}: RecipeFieldsProps<"media-mill", MediaMillSettings>): ReactElement {
  const [values, setValues] = useState(settings.defaults);
  const { limits, disabledValues } = settings;
  const t = TEXT.mediaMill;
  const disabled = disabledControls(values);

  useDraftLocaleSync(() => {
    onDraftChange(parseMediaMill(values, settings));
  });

  const update = (next: MediaMillFormValues): void => {
    setValues(next);
    onDraftChange(parseMediaMill(next, settings));
  };
  const errorOf = (field: keyof MediaMillFormValues): string | null =>
    errors.get(fieldId(field)) ?? null;

  const activeFormat = disabled.audio ? disabledValues.audio_format : values.audio_format;
  const lossyFormat = isLossy(activeFormat) ? activeFormat : null;
  const lossy = lossyFormat !== null;
  const shownBitrate = lossy ? values.audio_bitrate_kbps : disabledValues.audio_bitrate_kbps;
  const bitrates = lossyFormat === null ? [shownBitrate] : settings.bitratesByFormat[lossyFormat];

  const formatHint = [
    lossy ? t.lossyFormatHint : t.audioFormatHint,
    ...(activeFormat === "opus" ? [t.opusHint] : []),
    ...(disabled.audio ? [t.audioDisabledHint] : []),
  ].join(" ");
  const bitrateHint = disabled.audio
    ? t.audioBitrateDisabledHint
    : lossy
      ? undefined
      : t.audioBitrateLosslessHint;
  const audioControlHint = (description: string): string =>
    withReason(description, disabled.audio ? t.audioControlDisabledHint : null) ?? description;

  const positionsDisabledHint = disabled.thumbnailPositions
    ? values.thumbnail_count === 0
      ? t.thumbnailsDisabledHint
      : t.thumbnailPositionsDisabledHint
    : null;
  const thumbnailsDisabledHint = disabled.thumbnails ? t.thumbnailsDisabledHint : null;
  const videoDisabledHint = disabled.video ? t.videoDisabledHint : null;

  /** Troca o formato e leva o bitrate ao default se a lista nova não tem o atual. */
  const chooseFormat = (format: MediaMillFormValues["audio_format"]): void => {
    const kept = isLossy(format)
      ? settings.bitratesByFormat[format].includes(values.audio_bitrate_kbps)
      : true;
    update({
      ...values,
      audio_format: format,
      audio_bitrate_kbps: kept ? values.audio_bitrate_kbps : disabledValues.audio_bitrate_kbps,
    });
  };

  const trimField = (field: "trim_start" | "trim_end", label: string, hint: string) => (
    <Field id={fieldId(field)} label={label} description={hint} error={errorOf(field)}>
      {(control) => (
        // Sem inputMode: o teclado numérico do celular não tem os dois-pontos de `m:ss`.
        <input
          {...control}
          value={values[field]}
          onChange={(event) => {
            update({ ...values, [field]: event.currentTarget.value });
          }}
        />
      )}
    </Field>
  );

  const shownSampleRate = disabled.audio
    ? disabledValues.audio_sample_rate_hz
    : values.audio_sample_rate_hz;

  return (
    <>
      <FormSection title={t.sections.audio} first>
        <Field
          layout="inline"
          id={fieldId("extract_audio")}
          label={t.extractAudio}
          description={t.extractAudioHint(
            new Intl.NumberFormat(TEXT.locale).format(limits.maxSampleRateHz / HZ_PER_KHZ),
            limits.maxChannels,
          )}
          error={errorOf("extract_audio")}
        >
          {(control) => (
            <input
              {...control}
              type="checkbox"
              checked={values.extract_audio}
              onChange={(event) => {
                update({ ...values, extract_audio: event.currentTarget.checked });
              }}
            />
          )}
        </Field>
        <FieldGroup
          id={fieldId("audio_format")}
          legend={t.audioFormat}
          description={formatHint}
          error={errorOf("audio_format")}
        >
          {AUDIO_FORMATS.map((format, index) => (
            <Field
              key={format}
              layout="inline"
              id={index === 0 ? fieldId("audio_format") : `${fieldId("audio_format")}-${format}`}
              label={t.audioFormats[format]}
            >
              {(control) => (
                <input
                  {...control}
                  type="radio"
                  name={fieldId("audio_format")}
                  value={format}
                  disabled={disabled.audio}
                  checked={activeFormat === format}
                  onChange={() => {
                    chooseFormat(format);
                  }}
                />
              )}
            </Field>
          ))}
        </FieldGroup>
        <Field
          id={fieldId("audio_bitrate_kbps")}
          label={t.audioBitrate}
          {...(bitrateHint === undefined ? {} : { description: bitrateHint })}
          error={errorOf("audio_bitrate_kbps")}
        >
          {(control) => (
            <select
              {...control}
              disabled={disabled.audioBitrate}
              value={shownBitrate}
              onChange={(event) => {
                const chosen = bitrates.find(
                  (bitrate) => String(bitrate) === event.currentTarget.value,
                );
                if (chosen !== undefined) {
                  update({ ...values, audio_bitrate_kbps: chosen });
                }
              }}
            >
              {bitrates.map((bitrate) => (
                <option key={bitrate} value={bitrate}>
                  {bitrate}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field
          id={fieldId("audio_channels")}
          label={t.audioChannels}
          description={audioControlHint(t.audioChannelsHint)}
          error={errorOf("audio_channels")}
        >
          {(control) => (
            <select
              {...control}
              disabled={disabled.audio}
              value={disabled.audio ? disabledValues.audio_channels : values.audio_channels}
              onChange={(event) => {
                const chosen = AUDIO_CHANNELS.find(
                  (channel) => channel === event.currentTarget.value,
                );
                if (chosen !== undefined) {
                  update({ ...values, audio_channels: chosen });
                }
              }}
            >
              {AUDIO_CHANNELS.map((channel) => (
                <option key={channel} value={channel}>
                  {t.audioChannelOptions[channel]}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field
          id={fieldId("audio_sample_rate_hz")}
          label={t.audioSampleRate}
          description={audioControlHint(t.audioSampleRateHint)}
          error={errorOf("audio_sample_rate_hz")}
        >
          {(control) => (
            <select
              {...control}
              disabled={disabled.audio}
              value={shownSampleRate === null ? "" : String(shownSampleRate)}
              onChange={(event) => {
                const raw = event.currentTarget.value;
                if (raw === "") {
                  update({ ...values, audio_sample_rate_hz: null });
                  return;
                }
                const chosen = AUDIO_SAMPLE_RATES.find((rate) => String(rate) === raw);
                if (chosen !== undefined) {
                  update({ ...values, audio_sample_rate_hz: chosen });
                }
              }}
            >
              <option value="">{t.audioSampleRates.auto}</option>
              {AUDIO_SAMPLE_RATES.map((rate) => (
                <option key={rate} value={rate}>
                  {t.audioSampleRates[rate]}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field
          layout="inline"
          id={fieldId("normalize_loudness")}
          label={t.normalizeLoudness}
          description={audioControlHint(t.normalizeLoudnessHint)}
          error={errorOf("normalize_loudness")}
        >
          {(control) => (
            <input
              {...control}
              type="checkbox"
              disabled={disabled.audio}
              checked={
                disabled.audio ? disabledValues.normalize_loudness : values.normalize_loudness
              }
              onChange={(event) => {
                update({ ...values, normalize_loudness: event.currentTarget.checked });
              }}
            />
          )}
        </Field>
        <Field
          id={fieldId("audio_stream_index")}
          label={t.audioStreamIndex}
          description={audioControlHint(t.audioStreamIndexHint(limits.maxStreamIndex))}
          error={errorOf("audio_stream_index")}
        >
          {(control) => (
            <input
              {...control}
              inputMode="numeric"
              disabled={disabled.audio}
              value={disabled.audio ? disabledValues.audio_stream_index : values.audio_stream_index}
              onChange={(event) => {
                update({ ...values, audio_stream_index: event.currentTarget.value });
              }}
            />
          )}
        </Field>
      </FormSection>

      <FormSection title={t.sections.thumbnails}>
        <FieldGroup
          id={fieldId("thumbnail_count")}
          legend={t.thumbnailCount}
          description={t.thumbnailCountHint(limits.thumbnailMaxSide)}
          error={errorOf("thumbnail_count")}
        >
          {THUMBNAIL_COUNTS.map((count, index) => (
            <Field
              key={count}
              layout="inline"
              id={
                index === 0
                  ? fieldId("thumbnail_count")
                  : `${fieldId("thumbnail_count")}-${String(count)}`
              }
              label={t.thumbnailCounts[count]}
            >
              {(control) => (
                <input
                  {...control}
                  type="radio"
                  name={fieldId("thumbnail_count")}
                  value={count}
                  checked={values.thumbnail_count === count}
                  onChange={() => {
                    update({ ...values, thumbnail_count: count });
                  }}
                />
              )}
            </Field>
          ))}
        </FieldGroup>
        <Field
          id={fieldId("thumbnail_positions_pct")}
          label={t.thumbnailPositions}
          description={
            withReason(t.thumbnailPositionsHint, positionsDisabledHint) ?? t.thumbnailPositionsHint
          }
          error={errorOf("thumbnail_positions_pct")}
        >
          {(control) => (
            <input
              {...control}
              disabled={disabled.thumbnailPositions}
              value={
                disabled.thumbnailPositions
                  ? disabledValues.thumbnail_positions_pct
                  : values.thumbnail_positions_pct
              }
              onChange={(event) => {
                update({ ...values, thumbnail_positions_pct: event.currentTarget.value });
              }}
            />
          )}
        </Field>
        <Field
          id={fieldId("thumbnail_format")}
          label={t.thumbnailFormat}
          {...(thumbnailsDisabledHint === null ? {} : { description: thumbnailsDisabledHint })}
          error={errorOf("thumbnail_format")}
        >
          {(control) => (
            <select
              {...control}
              disabled={disabled.thumbnails}
              value={
                disabled.thumbnails ? disabledValues.thumbnail_format : values.thumbnail_format
              }
              onChange={(event) => {
                const chosen = THUMBNAIL_FORMATS.find(
                  (format) => format === event.currentTarget.value,
                );
                if (chosen !== undefined) {
                  update({ ...values, thumbnail_format: chosen });
                }
              }}
            >
              {THUMBNAIL_FORMATS.map((format) => (
                <option key={format} value={format}>
                  {t.thumbnailFormats[format]}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field
          id={fieldId("thumbnail_max_side_px")}
          label={t.thumbnailMaxSide}
          {...(thumbnailsDisabledHint === null ? {} : { description: thumbnailsDisabledHint })}
          error={errorOf("thumbnail_max_side_px")}
        >
          {(control) => (
            <select
              {...control}
              disabled={disabled.thumbnails}
              value={
                disabled.thumbnails
                  ? disabledValues.thumbnail_max_side_px
                  : values.thumbnail_max_side_px
              }
              onChange={(event) => {
                const chosen = THUMBNAIL_MAX_SIDES.find(
                  (side) => String(side) === event.currentTarget.value,
                );
                if (chosen !== undefined) {
                  update({ ...values, thumbnail_max_side_px: chosen });
                }
              }}
            >
              {THUMBNAIL_MAX_SIDES.map((side) => (
                <option key={side} value={side}>
                  {t.thumbnailMaxSides[side]}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field
          layout="inline"
          id={fieldId("contact_sheet")}
          label={t.contactSheet}
          description={withReason(t.contactSheetHint, thumbnailsDisabledHint) ?? t.contactSheetHint}
          error={errorOf("contact_sheet")}
        >
          {(control) => (
            <input
              {...control}
              type="checkbox"
              disabled={disabled.thumbnails}
              checked={disabled.thumbnails ? disabledValues.contact_sheet : values.contact_sheet}
              onChange={(event) => {
                update({ ...values, contact_sheet: event.currentTarget.checked });
              }}
            />
          )}
        </Field>
      </FormSection>

      <FormSection title={t.sections.video}>
        <Field
          layout="inline"
          id={fieldId("transcode_video")}
          label={t.transcodeVideo}
          description={t.transcodeVideoHint(limits.maxVideoTranscodeS)}
          error={errorOf("transcode_video")}
        >
          {(control) => (
            <input
              {...control}
              type="checkbox"
              checked={values.transcode_video}
              onChange={(event) => {
                update({ ...values, transcode_video: event.currentTarget.checked });
              }}
            />
          )}
        </Field>
        <Field
          id={fieldId("video_max_height")}
          label={t.videoMaxHeight}
          description={withReason(t.videoMaxHeightHint, videoDisabledHint) ?? t.videoMaxHeightHint}
          error={errorOf("video_max_height")}
        >
          {(control) => (
            <select
              {...control}
              disabled={disabled.video}
              value={disabled.video ? disabledValues.video_max_height : values.video_max_height}
              onChange={(event) => {
                const chosen = VIDEO_MAX_HEIGHTS.find(
                  (height) => String(height) === event.currentTarget.value,
                );
                if (chosen !== undefined) {
                  update({ ...values, video_max_height: chosen });
                }
              }}
            >
              {VIDEO_MAX_HEIGHTS.map((height) => (
                <option key={height} value={height}>
                  {t.videoMaxHeights[height]}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field
          id={fieldId("video_quality")}
          label={t.videoQuality}
          {...(videoDisabledHint === null ? {} : { description: videoDisabledHint })}
          error={errorOf("video_quality")}
        >
          {(control) => (
            <select
              {...control}
              disabled={disabled.video}
              value={disabled.video ? disabledValues.video_quality : values.video_quality}
              onChange={(event) => {
                const chosen = VIDEO_QUALITIES.find(
                  (quality) => quality === event.currentTarget.value,
                );
                if (chosen !== undefined) {
                  update({ ...values, video_quality: chosen });
                }
              }}
            >
              {VIDEO_QUALITIES.map((quality) => (
                <option key={quality} value={quality}>
                  {t.videoQualities[quality]}
                </option>
              ))}
            </select>
          )}
        </Field>
      </FormSection>

      <FormSection title={t.sections.trim}>
        {trimField("trim_start", t.trimStart, t.trimStartHint)}
        {trimField("trim_end", t.trimEnd, t.trimEndHint)}
      </FormSection>
    </>
  );
}
