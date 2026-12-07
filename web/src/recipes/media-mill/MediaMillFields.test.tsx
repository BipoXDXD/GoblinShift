import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../i18n/context";
import { setLocale } from "../../i18n/locale";
import { axeViolations } from "../../test/axe";
import type { RecipeDraft } from "../types";
import { MediaMillFields } from "./MediaMillFields";
import type { MediaMillSettings } from "./schema";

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

function setup(errors: ReadonlyMap<string, string> = new Map()) {
  const onDraftChange = vi.fn<(draft: RecipeDraft<"media-mill">) => void>();
  const user = userEvent.setup();
  const view = render(
    <I18nProvider>
      <MediaMillFields
        settings={SETTINGS}
        errors={errors}
        onDraftChange={onDraftChange}
        inputs={[]}
      />
    </I18nProvider>,
  );
  const lastDraft = (): RecipeDraft<"media-mill"> => {
    const draft = onDraftChange.mock.lastCall?.[0];
    if (draft === undefined) {
      throw new Error("onDraftChange não foi chamado");
    }
    return draft;
  };
  return { user, lastDraft, onDraftChange, container: view.container };
}

afterEach(async () => {
  await setLocale("pt-BR");
});

const extract = () => screen.getByRole("checkbox", { name: "Extrair o áudio" });
const flac = () => screen.getByRole("radio", { name: "FLAC (compressão sem perdas)" });
const mp3 = () => screen.getByRole("radio", { name: "MP3 (com perda, toca em qualquer lugar)" });
const aac = () =>
  screen.getByRole("radio", { name: "AAC em M4A (com perda, padrão de celulares)" });
const opus = () =>
  screen.getByRole("radio", { name: "Opus (com perda, menor tamanho; sai em 48 kHz)" });
const bitrate = () => screen.getByRole("combobox", { name: "Qualidade do áudio, em kbps" });
const channels = () => screen.getByRole("combobox", { name: "Canais do áudio" });
const sampleRate = () => screen.getByRole("combobox", { name: "Taxa de amostragem" });
const normalizeLoudness = () =>
  screen.getByRole("checkbox", { name: "Normalizar volume (EBU R128)" });
const formatGroup = () => screen.getByRole("group", { name: "Formato do áudio" });
const track = () => screen.getByRole("textbox", { name: "Faixa de áudio" });
const trimStart = () => screen.getByRole("textbox", { name: "Início do trecho" });
const trimEnd = () => screen.getByRole("textbox", { name: "Fim do trecho" });
const three = () => screen.getByRole("radio", { name: "Três, em 10%, 50% e 90% da duração" });
const nine = () => screen.getByRole("radio", { name: "Nove, distribuídas na duração" });
const none = () => screen.getByRole("radio", { name: "Nenhuma" });
const thumbPositions = () => screen.getByRole("textbox", { name: "Instantes personalizados (%)" });
const thumbFormat = () => screen.getByRole("combobox", { name: "Formato das miniaturas" });
const thumbMaxSide = () => screen.getByRole("combobox", { name: "Lado máximo da miniatura" });
const contactSheet = () =>
  screen.getByRole("checkbox", { name: "Montar tira de contato (grade única)" });
const transcodeVideo = () =>
  screen.getByRole("checkbox", { name: "Converter vídeo curto para WebM (VP9)" });
const videoMaxHeight = () => screen.getByRole("combobox", { name: "Altura máxima do vídeo" });
const videoQuality = () => screen.getByRole("combobox", { name: "Qualidade do vídeo WebM" });
const bitrateOptions = () =>
  within(bitrate())
    .getAllByRole("option")
    .map((option) => option.textContent);

describe("MediaMillFields", () => {
  it("mostra os defaults, seções, aviso de 60 s e limites do catálogo", () => {
    setup();

    expect(extract()).toBeChecked();
    expect(extract()).toHaveAccessibleDescription(/acima de 48 kHz ou de 2 canais/);
    expect(screen.getByRole("radio", { name: "WAV (PCM, sem compressão)" })).toBeChecked();
    expect(channels()).toHaveValue("preserve");
    expect(sampleRate()).toHaveValue("");
    expect(normalizeLoudness()).not.toBeChecked();
    expect(track()).toHaveValue("");
    expect(track()).toHaveAccessibleDescription(/de 0 a 15/);
    expect(screen.getByRole("radio", { name: "Uma, em 10% da duração" })).toBeChecked();
    expect(screen.getByRole("group", { name: "Miniaturas" })).toHaveAccessibleDescription(
      /640 pixels/,
    );
    expect(thumbPositions()).toBeEnabled();
    expect(thumbFormat()).toHaveValue("jpeg");
    expect(thumbMaxSide()).toHaveValue("640");
    expect(contactSheet()).not.toBeChecked();
    expect(transcodeVideo()).not.toBeChecked();
    expect(transcodeVideo()).toHaveAccessibleDescription(/teto de 60 s pós-recorte/);
    expect(videoMaxHeight()).toBeDisabled();
    expect(videoQuality()).toBeDisabled();
    expect(trimStart()).toHaveValue("");
    expect(trimEnd()).toHaveValue("");
    expect(trimEnd()).toHaveAccessibleDescription(
      "Vazio no fim vai até o final do vídeo. O trecho vale para o áudio, para as miniaturas e para o vídeo WebM.",
    );
  });

  it("a dica dos 16 bits vale só para WAV e FLAC", async () => {
    const { user } = setup();

    expect(formatGroup()).toHaveAccessibleDescription(/16 bits, uma conversão declarada/);

    await user.click(mp3());

    expect(formatGroup()).not.toHaveAccessibleDescription(/16 bits/);
  });

  it("o bitrate só habilita com formato com perda e diz por quê", async () => {
    const { user } = setup();

    expect(bitrate()).toBeDisabled();
    expect(bitrate()).toHaveAccessibleDescription(/Só vale para MP3, AAC e Opus/);

    await user.click(aac());

    expect(bitrate()).toBeEnabled();
    expect(bitrate()).toHaveValue("192");
  });

  it("o bitrate lista só os valores do formato e volta a 192 ao trocar de formato", async () => {
    const { user, lastDraft } = setup();

    await user.click(mp3());
    expect(bitrateOptions()).toEqual(["128", "160", "192", "256", "320"]);
    await user.selectOptions(bitrate(), "320");

    await user.click(aac());

    expect(bitrateOptions()).toEqual(["96", "128", "160", "192", "256"]);
    expect(bitrate()).toHaveValue("192");
    expect(lastDraft()).toMatchObject({
      ok: true,
      command: { parameters: { audio_format: "aac", audio_bitrate_kbps: 192 } },
    });
  });

  it("em WAV e FLAC o seletor desabilitado mostra o bitrate default, não o do formato anterior", async () => {
    const { user } = setup();

    await user.click(mp3());
    await user.selectOptions(bitrate(), "320");
    await user.click(flac());

    expect(bitrate()).toBeDisabled();
    expect(bitrate()).toHaveValue("192");
    expect(bitrateOptions()).toEqual(["192"]);
  });

  it("trocar de formato mantém o bitrate que a lista nova também tem", async () => {
    const { user } = setup();

    await user.click(mp3());
    await user.selectOptions(bitrate(), "128");
    await user.click(opus());

    expect(bitrate()).toHaveValue("128");
  });

  it("o Opus avisa que sai em 48 kHz e recusa 44100 Hz", async () => {
    const { user, lastDraft } = setup();

    await user.click(opus());
    expect(formatGroup()).toHaveAccessibleDescription(/O Opus sai sempre em 48 kHz\./);

    await user.selectOptions(sampleRate(), "44100");
    expect(lastDraft()).toEqual({
      ok: false,
      issues: [
        {
          fieldId: "media-mill-audio_sample_rate_hz",
          label: "Taxa de amostragem",
          message: "Opus opera apenas a 48 kHz; escolha Original ou 48 kHz.",
        },
      ],
    });
  });

  it("cada mudança entrega o comando v3 atualizado", async () => {
    const { user, lastDraft } = setup();

    await user.click(flac());
    await user.selectOptions(channels(), "mono");
    await user.selectOptions(sampleRate(), "48000");
    await user.click(normalizeLoudness());
    await user.type(track(), "2");
    await user.click(nine());
    await user.selectOptions(thumbFormat(), "webp");
    await user.selectOptions(thumbMaxSide(), "1280");
    await user.click(contactSheet());
    await user.click(transcodeVideo());
    await user.selectOptions(videoMaxHeight(), "480");
    await user.selectOptions(videoQuality(), "high");
    await user.type(trimStart(), "0:05");
    await user.type(trimEnd(), "0:45,5");

    expect(lastDraft()).toEqual({
      ok: true,
      command: {
        recipe_id: "media-mill",
        recipe_version: 3,
        parameters: {
          extract_audio: true,
          audio_format: "flac",
          audio_stream_index: 2,
          thumbnail_count: 9,
          audio_bitrate_kbps: 192,
          trim_start_ms: 5000,
          trim_end_ms: 45500,
          thumbnail_positions_pct: null,
          thumbnail_format: "webp",
          thumbnail_max_side_px: 1280,
          contact_sheet: true,
          audio_channels: "mono",
          audio_sample_rate_hz: 48000,
          normalize_loudness: true,
          transcode_video: true,
          video_max_height: 480,
          video_quality: "high",
        },
      },
    });
  });

  it("sem extrair áudio, controles de áudio ficam visíveis e desabilitados com hint", async () => {
    const { user } = setup();

    await user.click(mp3());
    await user.selectOptions(channels(), "stereo");
    await user.click(normalizeLoudness());
    await user.click(extract());

    expect(flac()).toBeDisabled();
    expect(track()).toBeDisabled();
    expect(bitrate()).toBeDisabled();
    expect(channels()).toBeDisabled();
    expect(channels()).toHaveValue("preserve");
    expect(sampleRate()).toBeDisabled();
    expect(normalizeLoudness()).toBeDisabled();
    expect(normalizeLoudness()).not.toBeChecked();
    expect(trimStart()).toBeEnabled();
    expect(formatGroup()).toHaveAccessibleDescription(/Marque Extrair o áudio/);
    expect(bitrate()).toHaveAccessibleDescription(
      "Marque Extrair o áudio para escolher formato, qualidade e faixa.",
    );
  });

  it("sem miniaturas, opções de miniaturas ficam desabilitadas; com 3/6/9 só posições ficam desabilitadas", async () => {
    const { user } = setup();

    await user.click(three());
    expect(thumbPositions()).toBeDisabled();
    expect(thumbPositions()).toHaveAccessibleDescription(/opção “Uma, em 10% da duração”/);
    expect(thumbFormat()).toBeEnabled();
    expect(thumbMaxSide()).toBeEnabled();
    expect(contactSheet()).toBeEnabled();

    await user.click(none());
    expect(thumbPositions()).toBeDisabled();
    expect(thumbFormat()).toBeDisabled();
    expect(thumbMaxSide()).toBeDisabled();
    expect(contactSheet()).toBeDisabled();
    expect(thumbFormat()).toHaveAccessibleDescription(/Escolha ao menos 1 miniatura/);
  });

  it("sem nenhuma saída o rascunho é inválido na extração", async () => {
    const { user, lastDraft } = setup();

    await user.click(extract());
    await user.click(none());

    expect(lastDraft()).toEqual({
      ok: false,
      issues: [
        {
          fieldId: "media-mill-extract_audio",
          label: "Extrair o áudio",
          message:
            "Peça ao menos uma saída: extraia o áudio, escolha miniaturas ou ative a conversão para WebM.",
        },
      ],
    });
  });

  it("recalcula rascunho no idioma novo ao trocar PT-BR -> EN ao vivo", async () => {
    const { user, onDraftChange, lastDraft } = setup();

    await user.click(contactSheet());
    expect(lastDraft()).toMatchObject({
      ok: false,
      issues: [{ label: "Montar tira de contato (grade única)" }],
    });

    const beforeCount = onDraftChange.mock.calls.length;
    await setLocale("en");
    expect(onDraftChange.mock.calls.length).toBeGreaterThan(beforeCount);
    expect(lastDraft()).toEqual({
      ok: false,
      issues: [
        {
          fieldId: "media-mill-contact_sheet",
          label: "Build contact sheet (single grid)",
          message: "Contact sheet requires at least 2 thumbnails.",
        },
      ],
    });
  });

  it("mostra o erro recebido no campo e liga ao controle", () => {
    setup(new Map([["media-mill-trim_end", "Fim inválido."]]));

    expect(trimEnd()).toBeInvalid();
    expect(trimEnd()).toHaveAccessibleDescription(/Fim inválido\./);
  });

  it("sem violações de acessibilidade", async () => {
    const { container } = setup();

    expect(await axeViolations(container)).toEqual([]);
  });
});
