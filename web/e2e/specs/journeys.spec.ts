// Jornadas principais das receitas, de ponta a ponta pela interface: escolher os arquivos,
// reordenar só por botões (alternativa ao arrasto, WCAG 2.5.7), preencher parâmetros, executar,
// acompanhar até concluir e baixar o pacote e um arquivo avulso.
import { statSync } from "node:fs";

import {
  CSV_FILES,
  DOWNLOADS_FILES,
  PDF_FILES,
  MP4_FILES,
  PNG_FILES,
  type InputFile,
} from "../fixtures/files";
import { BancadaPage, type RecipeId } from "../pages/BancadaPage";
import { ExecucaoPage } from "../pages/ExecucaoPage";
import { expect, test } from "../support/test";
import type { FakeApi } from "../support/fakeApi";
import type { Page } from "@playwright/test";

interface Journey {
  readonly recipeId: RecipeId;
  readonly files: readonly [InputFile, InputFile];
  readonly fillParameters: (bancada: BancadaPage) => Promise<void>;
  /** Parâmetros que o POST /runs tem que levar depois do preenchimento. */
  readonly expectedParameters: Record<string, unknown>;
  /** Saída avulsa a baixar; `null` quando o nome não vem da entrada (PDF Press: só o pacote). */
  readonly singleDownload?: null;
  /** Saída avulsa na API real, que renomeia; a falsa repete o nome do primeiro da lista. */
  readonly realOutput?: Output;
}

/** Uma saída para baixar: o texto do link e o nome que o download recebe. */
interface Output {
  readonly link: string;
  readonly fileName: string;
}

const JOURNEYS: readonly Journey[] = [
  {
    recipeId: "csv-janitor",
    files: CSV_FILES,
    fillParameters: async (bancada) => {
      await bancada.choose("Delimitador dos arquivos de saída", "Ponto e vírgula (;)");
      await bancada.fill("Colunas sem espaços nas pontas", "nome");
    },
    expectedParameters: { output_delimiter: ";", trim_columns: ["nome"] },
  },
  {
    recipeId: "image-forge",
    files: PNG_FILES,
    fillParameters: async (bancada) => {
      await bancada.choose("Formato de saída", "JPEG");
      await bancada.fill("Largura máxima, em pixels", "800");
    },
    expectedParameters: { output_format: "jpeg", max_width: 800 },
    realOutput: { link: "images/azul.jpg", fileName: "azul.jpg" },
  },
  {
    recipeId: "downloads-detox",
    files: DOWNLOADS_FILES,
    fillParameters: async (bancada) => {
      await bancada.choose("Nomes dos arquivos", "Numerar na ordem de entrada");
      await bancada.fill("Prefixo da numeração", "lote");
    },
    expectedParameters: { name_mode: "indexed", name_prefix: "lote" },
    realOutput: { link: "tables/lote-001.csv", fileName: "lote-001.csv" },
  },
  {
    recipeId: "pdf-press",
    files: PDF_FILES,
    fillParameters: async (bancada) => {
      await bancada.choose("O que fazer com os PDFs", "Montar um PDF com as páginas escolhidas");
      await bancada.press("Adicionar item");
      await bancada.choose("PDF do item 1", "contrato.pdf");
      // Um PDF sem nenhuma página escolhida conclui com aviso na API real: os dois entram.
      await bancada.press("Adicionar item");
      await bancada.choose("PDF do item 2", "anexo.pdf");
    },
    expectedParameters: {
      operation: "select",
      select: [
        { first_page: 1, last_page: 1, rotation: 0 },
        { first_page: 1, last_page: 1, rotation: 0 },
      ],
    },
    singleDownload: null,
  },
];

for (const journey of JOURNEYS) {
  test(`${journey.recipeId}: arquivos → reordenar por botões → parâmetros → executar → baixar`, async ({
    page,
    api,
  }) => {
    const [first, second] = journey.files;
    const bancada = new BancadaPage(page);
    await bancada.open(journey.recipeId);

    await bancada.addFiles(journey.files);
    const moveUp = page.getByRole("button", { name: `Mover para cima ${second.name}` });
    await expect
      .poll(() => moveUp.isVisible(), { message: "[sabotage:reorder-buttons-visible]" })
      .toBe(true);
    expect(await bancada.order()).toEqual([first.name, second.name]);

    await bancada.moveUp(second.name);
    expect(await bancada.order()).toEqual([second.name, first.name]);
    await expect(page.getByText(`${second.name} movido para a posição 1 de 2.`)).toBeAttached();

    await journey.fillParameters(bancada);
    await bancada.run();

    const execucao = new ExecucaoPage(page);
    await execucao.waitForStatus("Concluída");
    if (api !== null) {
      expectCommand(api, journey, [second.name, first.name]);
    }

    await expectDownload(page, execucao, sameName(`${journey.recipeId}.zip`));
    if (journey.singleDownload !== null) {
      const real = api === null ? journey.realOutput : undefined;
      await expectDownload(page, execucao, real ?? sameName(second.name));
    }
  });
}

test("media-mill: vídeos → áudio FLAC, três miniaturas e trecho → executar → ver miniaturas → baixar @fake-api", async ({
  page,
  fakeApi,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("media-mill");

  await bancada.addFiles(MP4_FILES);
  // O vídeo enviado nunca aparece na tela: nem player, nem imagem do arquivo escolhido.
  await expect(page.locator("video, audio, img[src^='blob:']")).toHaveCount(0);
  await bancada.pick("FLAC (compressão sem perdas)");
  await bancada.pick("Três, em 10%, 50% e 90% da duração");
  await bancada.fill("Fim do trecho", "1:30,5");
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  expectCommand(
    fakeApi,
    {
      recipeId: "media-mill",
      files: MP4_FILES,
      fillParameters: () => Promise.resolve(),
      expectedParameters: {
        audio_format: "flac",
        thumbnail_count: 3,
        extract_audio: true,
        audio_bitrate_kbps: 192,
        trim_start_ms: 0,
        trim_end_ms: 90500,
      },
    },
    MP4_FILES.map((file) => file.name),
  );
  // A Bancada escreve a versão 3; v1 e v2 só abrem nela (preset ou execução antiga).
  expect(fakeApi.createdRuns[0]?.recipe_version).toBe(3);
  // Pelo preview genérico (ADR 037): `<img>` na rota de preview, nunca fetch → Blob.
  await expect
    .poll(() => execucao.imagePreviews())
    .toEqual([
      "Pré-visualização de thumbnails/ferias-10pct.jpg",
      "Pré-visualização de thumbnails/aniversario-10pct.jpg",
    ]);
  await expect(page.locator("img[src^='blob:']")).toHaveCount(0);

  await expectDownload(page, execucao, sameName("media-mill.zip"));
});

test("image-forge: do exemplo ao resultado, a um clique da abertura", async ({ page, api }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Testar com um exemplo" }).click();

  // A Bancada carrega a amostra sozinha e tira o `?exemplo=1` da URL (recarregar não repete).
  await expect(page).toHaveURL(/\/bancada\/image-forge$/);
  const bancada = new BancadaPage(page);
  await expect(
    bancada.entry("exemplo-oficina.jpg").getByText("Enviado", { exact: true }),
  ).toHaveCount(1);
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  if (api !== null) {
    expect(api.createdRuns).toHaveLength(1);
    expect(api.createdRuns[0]?.recipe_id).toBe("image-forge");
  }
  await expectDownload(page, execucao, sameName("image-forge.zip"));
});

function expectCommand(api: FakeApi, journey: Journey, order: readonly string[]): void {
  expect(api.createdRuns).toHaveLength(1);
  const [command] = api.createdRuns;
  expect(command?.recipe_id).toBe(journey.recipeId);
  expect((command?.input_upload_ids ?? []).map((id) => api.uploadName(id))).toEqual(order);
  expect(command?.parameters).toMatchObject(journey.expectedParameters);
}

function sameName(name: string): Output {
  return { link: name, fileName: name };
}

async function expectDownload(page: Page, execucao: ExecucaoPage, output: Output): Promise<void> {
  const download = await execucao.download(output.link);
  expect(download.suggestedFilename()).toBe(output.fileName);
  expect(statSync(await download.path()).size).toBeGreaterThan(0);
  // Download por navegação não tira a pessoa da tela da execução.
  await expect(page).toHaveURL(/\/execucoes\//);
}
