// Media Mill v3 (ADR 078): presets, novos campos de miniaturas/áudio/WebM VP9, validações
// espelho de ParamsV3, troca ao vivo PT-BR <-> EN, desktop + mobile 390×844 e axe WCAG 2.2 AA.
import { MP4_FILES } from "../fixtures/files";
import { BancadaPage } from "../pages/BancadaPage";
import { ExecucaoPage } from "../pages/ExecucaoPage";
import { expectNoWcagViolations } from "../support/axe";
import { expectFitsDeviceWidth } from "../support/reflow";
import { expect, test } from "../support/test";

const MOBILE_390 = { width: 390, height: 844 } as const;

test("media-mill v3: 4 presets, aviso de 60 s, fluxo v3 e axe em desktop e mobile 390×844 @fake-api", async ({
  page,
  fakeApi,
}, testInfo) => {
  if (testInfo.project.name === "mobile") {
    await page.setViewportSize(MOBILE_390);
  }
  const bancada = new BancadaPage(page);
  await bancada.open("media-mill");

  const presetsGroup = page.getByRole("group", { name: "Ajustes prontos" });
  await expect(presetsGroup.getByRole("button")).toHaveText([
    "Podcast MP3 mono",
    "Grade 3x3 WebP",
    "Clipe WebM 720p",
    "Áudio FLAC sem perdas",
  ]);

  const transcodeCheckbox = page.getByLabel("Converter vídeo curto para WebM (VP9)", {
    exact: true,
  });
  await expect(transcodeCheckbox).toHaveAccessibleDescription(/teto de 60 s pós-recorte/);

  // Aplica o preset Grade 3x3 WebP e confere os campos habilitados/desabilitados.
  await presetsGroup.getByRole("button", { name: "Grade 3x3 WebP" }).click();
  await expect(page.getByLabel("Extrair o áudio", { exact: true })).not.toBeChecked();
  await expect(page.getByLabel("Canais do áudio", { exact: true })).toBeDisabled();
  await expect(
    page.getByRole("radio", { name: "Nove, distribuídas na duração", exact: true }),
  ).toBeChecked();
  await expect(page.getByLabel("Formato das miniaturas", { exact: true })).toHaveValue("webp");
  await expect(
    page.getByLabel("Montar tira de contato (grade única)", { exact: true }),
  ).toBeChecked();

  // Aplica o preset Clipe WebM 720p, ajusta e envia.
  await presetsGroup.getByRole("button", { name: "Clipe WebM 720p" }).click();
  await expect(transcodeCheckbox).toBeChecked();
  await expect(page.getByLabel("Altura máxima do vídeo", { exact: true })).toHaveValue("720");
  await expect(page.getByLabel("Qualidade do vídeo WebM", { exact: true })).toHaveValue("balanced");
  await expect(page.getByLabel("Formato das miniaturas", { exact: true })).toBeDisabled();

  await bancada.addFiles(MP4_FILES);
  await expectFitsDeviceWidth(page, `media-mill-v3-${testInfo.project.name}`);
  await expectNoWcagViolations(page, `media-mill-v3-${testInfo.project.name}`);
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  expect(fakeApi.createdRuns[0]).toMatchObject({
    recipe_id: "media-mill",
    recipe_version: 3,
    parameters: {
      extract_audio: false,
      thumbnail_count: 0,
      transcode_video: true,
      video_max_height: 720,
      video_quality: "balanced",
    },
  });
});

test("media-mill v3: campos avançados (posições, áudio v3, WebM VP9) e submissão @fake-api", async ({
  page,
  fakeApi,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("media-mill");

  await bancada.pick("FLAC (compressão sem perdas)");
  await bancada.choose("Canais do áudio", "Mono (1 canal)");
  await bancada.choose("Taxa de amostragem", "48 kHz (48000 Hz)");
  await bancada.check("Normalizar volume (EBU R128)");

  await bancada.fill("Instantes personalizados (%)", "10, 50, 90");
  await bancada.choose("Formato das miniaturas", "WebP (menor tamanho moderno)");
  await bancada.choose("Lado máximo da miniatura", "1280 px");
  await bancada.check("Montar tira de contato (grade única)");

  await bancada.check("Converter vídeo curto para WebM (VP9)");
  await bancada.choose("Altura máxima do vídeo", "480p (até 480 px de altura)");
  await bancada.choose("Qualidade do vídeo WebM", "Alta (mais nitidez)");
  await bancada.fill("Início do trecho", "0:05");
  await bancada.fill("Fim do trecho", "0:45");

  await bancada.addFiles(MP4_FILES);
  await expectNoWcagViolations(page, "media-mill-v3-custom");
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  expect(fakeApi.createdRuns[0]).toMatchObject({
    recipe_id: "media-mill",
    recipe_version: 3,
    parameters: {
      extract_audio: true,
      audio_format: "flac",
      audio_channels: "mono",
      audio_sample_rate_hz: 48000,
      normalize_loudness: true,
      thumbnail_count: 1,
      thumbnail_positions_pct: [10, 50, 90],
      thumbnail_format: "webp",
      thumbnail_max_side_px: 1280,
      contact_sheet: true,
      transcode_video: true,
      video_max_height: 480,
      video_quality: "high",
      trim_start_ms: 5000,
      trim_end_ms: 45000,
    },
  });
});

test("media-mill v3: validações no cliente e troca ao vivo PT-BR <-> EN em desktop e mobile @fake-api", async ({
  page,
}, testInfo) => {
  if (testInfo.project.name === "mobile") {
    await page.setViewportSize(MOBILE_390);
  }
  const bancada = new BancadaPage(page);
  await bancada.open("media-mill");
  await bancada.addFiles(MP4_FILES);

  // 1) Opus + 44100 Hz e contact_sheet com 1 miniatura são recusados no cliente.
  await bancada.pick("Opus (com perda, menor tamanho; sai em 48 kHz)");
  await bancada.choose("Taxa de amostragem", "44,1 kHz (44100 Hz)");
  await bancada.check("Montar tira de contato (grade única)");
  await bancada.runButton().click();

  await expect(
    page.getByRole("link", {
      name: "Taxa de amostragem: Opus opera apenas a 48 kHz; escolha Original ou 48 kHz.",
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", {
      name: "Montar tira de contato (grade única): A tira de contato exige ao menos 2 miniaturas.",
    }),
  ).toBeVisible();

  // 2) Troca ao vivo PT-BR -> EN traduz presets, campos e mensagens de erro sem recarregar.
  await page.getByRole("button", { name: "EN — English", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Workbench: Media Mill");
  const enPresets = page.getByRole("group", { name: "Quick presets" });
  await expect(enPresets.getByRole("button")).toHaveText([
    "Mono MP3 podcast",
    "3x3 WebP storyboard",
    "720p WebM clip",
    "Lossless FLAC audio",
  ]);
  await expect(
    page.getByRole("link", {
      name: "Sample rate: Opus operates only at 48 kHz; choose Original or 48 kHz.",
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", {
      name: "Build contact sheet (single grid): Contact sheet requires at least 2 thumbnails.",
    }),
  ).toBeVisible();

  // 3) Posições inválidas e zero saídas ativas também traduzem dinamicamente.
  await page.getByLabel("Custom positions (%)", { exact: true }).fill("50, 10");
  await expect(
    page.getByRole("link", {
      name: "Custom positions (%): Positions must be in strictly increasing order (no duplicates).",
    }),
  ).toBeVisible();

  await page.getByLabel("Extract audio", { exact: true }).uncheck();
  await page.getByRole("radio", { name: "None", exact: true }).check();
  await expect(
    page.getByRole("link", {
      name: "Extract audio: Request at least one output: extract audio, choose thumbnails, or enable WebM video transcoding.",
    }),
  ).toBeVisible();

  await expectFitsDeviceWidth(page, `media-mill-v3-en-${testInfo.project.name}`);
  await expectNoWcagViolations(page, `media-mill-v3-en-${testInfo.project.name}`);
});

test("media-mill v3: exibe VIDEO_TRANSCODE_TOO_LONG e MEDIA_AUDIO_ALREADY_MONO em PT-BR e EN sem violações WCAG @fake-api", async ({
  page,
  fakeApi,
}) => {
  const runId = fakeApi.seedRun({
    recipe_id: "media-mill",
    recipe_version: 3,
    status: "succeeded_with_warnings",
    summary: { inputs: 2, ok: 1, rejected: 1, duplicates: 0, outputs: 1 },
    items: [
      {
        position: 0,
        upload_id: "7d3c2a1e-0000-4000-8000-000000000011",
        original_name: "longo.mp4",
        status: "rejected",
        error_code: "VIDEO_TRANSCODE_TOO_LONG",
        warnings: [],
        notices: [],
        counts: {},
        duplicate_of: null,
        formula_cells: null,
        comparison: null,
      },
      {
        position: 1,
        upload_id: "7d3c2a1e-0000-4000-8000-000000000012",
        original_name: "voz.mp4",
        status: "ok",
        error_code: null,
        warnings: [],
        notices: ["MEDIA_AUDIO_ALREADY_MONO"],
        counts: {},
        duplicate_of: null,
        formula_cells: null,
        comparison: null,
      },
    ],
  });

  const execucao = new ExecucaoPage(page);
  await execucao.open(runId);

  await expect(
    page.getByText(
      "O trecho do vídeo passa de 60 s após o recorte, o teto da conversão para WebM VP9. Recorte para até 60 s e tente de novo.",
    ),
  ).toBeVisible();
  await expect(
    page.getByText(
      "O áudio de origem já era mono (1 canal) e foi mantido em 1 canal sem duplicar.",
    ),
  ).toBeVisible();
  await expectNoWcagViolations(page, "media-mill-v3-run-pt");

  await page.getByRole("button", { name: "EN — English", exact: true }).click();
  await expect(
    page.getByText(
      "The video segment exceeds 60 s after trimming, the cap for WebM VP9 transcoding. Trim to 60 s or less and try again.",
    ),
  ).toBeVisible();
  await expect(
    page.getByText(
      "The source audio was already mono (1 channel) and was kept as 1 channel without upmixing.",
    ),
  ).toBeVisible();
  await expectNoWcagViolations(page, "media-mill-v3-run-en");
});
