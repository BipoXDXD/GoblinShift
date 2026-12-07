// Receitas v3 (ADR 077): novos campos, presets, avisos e comparação AVIF em desktop e mobile,
// com verificação WCAG 2.2 AA via axe-core.
import { CSV_FILES, DOWNLOADS_FILES, PDF_FILES, PNG_FILES } from "../fixtures/files";
import { BancadaPage } from "../pages/BancadaPage";
import { ExecucaoPage } from "../pages/ExecucaoPage";
import { expectNoWcagViolations } from "../support/axe";
import { expect, test } from "../support/test";

test("image-forge v3: preset AVIF 1600, tamanho-alvo e axe @fake-api", async ({
  page,
  fakeApi,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("image-forge");

  const presetsGroup = page.getByRole("group", { name: "Ajustes prontos" });
  await expect(presetsGroup.getByRole("button")).toHaveText([
    "Web 1600",
    "E-mail 1024",
    "Redes 1080",
    "AVIF 1600",
  ]);
  await presetsGroup.getByRole("button", { name: "AVIF 1600" }).click();

  await expect(page.getByLabel("Formato de saída", { exact: true })).toHaveValue("avif");
  await expect(page.getByLabel("Qualidade do AVIF", { exact: true })).toHaveValue("65");
  await expect(page.getByLabel("Otimizar compressão do PNG", { exact: true })).toBeDisabled();
  await expect(
    page.getByLabel("Reduzir cores do PNG (quantização)", { exact: true }),
  ).toBeDisabled();

  await bancada.fill("Tamanho máximo por imagem, em bytes", "150000");
  await bancada.addFiles(PNG_FILES);
  await expectNoWcagViolations(page, "recipes-v3-image-forge");
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  expect(fakeApi.createdRuns[0]).toMatchObject({
    recipe_id: "image-forge",
    recipe_version: 3,
    parameters: {
      output_format: "avif",
      avif_quality: 65,
      target_max_bytes: 150_000,
    },
  });
});

test("csv-janitor v3: ordenação, renomeação, opções de limpeza e axe @fake-api", async ({
  page,
  fakeApi,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("csv-janitor");

  const dedupNorm = page.getByLabel(
    "Comparar duplicatas ignorando maiúsculas e espaços nas pontas",
    { exact: true },
  );
  await expect(dedupNorm).toBeDisabled();
  await bancada.fill("Remover duplicatas pelas colunas", "email");
  await expect(dedupNorm).toBeEnabled();
  await dedupNorm.check();
  await bancada.check("Remover colunas inteiramente vazias");
  await bancada.check("Preencher linhas com menos colunas que o cabeçalho");

  await bancada.press("Adicionar ordenação");
  await bancada.fill("Coluna (linha 1)", "valor");
  await bancada.choose("Ordem (linha 1)", "Decrescente (Z–A / maior–menor)");
  await bancada.check("Ordenar como número (linha 1)");

  await bancada.press("Adicionar renomeação");
  await bancada.fill("Nome atual (linha 1)", "nome");
  await bancada.fill("Novo nome (linha 1)", "nome_completo");

  await bancada.addFiles(CSV_FILES);
  await expectNoWcagViolations(page, "recipes-v3-csv-janitor");
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  expect(fakeApi.createdRuns[0]).toMatchObject({
    recipe_id: "csv-janitor",
    recipe_version: 3,
    parameters: {
      deduplicate_by: ["email"],
      deduplicate_normalized: true,
      drop_empty_columns: true,
      fill_short_rows: true,
      sort_by: [{ column: "valor", direction: "desc", numeric: true }],
      rename_columns: { nome: "nome_completo" },
    },
  });
});

test("pdf-press v3: split por intervalos livres sem pages_per_document e axe @fake-api", async ({
  page,
  fakeApi,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("pdf-press");

  await bancada.choose("O que fazer com os PDFs", "Separar cada PDF em partes");
  await bancada.pick("Por intervalos livres de páginas");
  await expect(page.getByLabel("Páginas por parte", { exact: true })).toHaveCount(0);
  await bancada.fill("Intervalos de páginas", "1-3, 5, 8-");

  await bancada.addFiles(PDF_FILES);
  await expectNoWcagViolations(page, "recipes-v3-pdf-press");
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  expect(fakeApi.createdRuns[0]).toMatchObject({
    recipe_id: "pdf-press",
    recipe_version: 3,
    parameters: {
      operation: "split",
      split_ranges: [
        { first_page: 1, last_page: 3 },
        { first_page: 5, last_page: 5 },
        { first_page: 8, last_page: null },
      ],
    },
  });
  expect(fakeApi.createdRuns[0]?.parameters).not.toHaveProperty("pages_per_document");
});

test("downloads-detox v3: name_case slug, name_template e exclusividade com indexed @fake-api", async ({
  page,
  fakeApi,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("downloads-detox");

  await bancada.choose("Padronização dos nomes", "Minúsculas com hífens (slug)");
  const templateField = page.getByLabel("Modelo de nome personalizado", { exact: true });
  await templateField.fill("{kind}-{index}-{name}");

  await bancada.choose("Nomes dos arquivos", "Numerar na ordem de entrada");
  await expect(templateField).toBeDisabled();
  await bancada.choose("Nomes dos arquivos", "Manter os nomes originais");
  await expect(templateField).toBeEnabled();
  await expect(templateField).toHaveValue("{kind}-{index}-{name}");

  await bancada.addFiles(DOWNLOADS_FILES);
  await expectNoWcagViolations(page, "recipes-v3-downloads-detox");
  await bancada.run();

  const execucao = new ExecucaoPage(page);
  await execucao.waitForStatus("Concluída");
  expect(fakeApi.createdRuns[0]).toMatchObject({
    recipe_id: "downloads-detox",
    recipe_version: 3,
    parameters: {
      name_mode: "preserve",
      name_case: "slug",
      name_template: "{kind}-{index}-{name}",
    },
  });
});

test("execução v3: exibe os 3 novos avisos e comparação em AVIF sem violações WCAG @fake-api", async ({
  page,
  fakeApi,
}) => {
  const runId = fakeApi.seedRun({
    recipe_id: "image-forge",
    recipe_version: 3,
    status: "succeeded_with_warnings",
    summary: { inputs: 3, ok: 3, rejected: 0, duplicates: 0, outputs: 3 },
    items: [
      {
        position: 0,
        upload_id: "7d3c2a1e-0000-4000-8000-000000000000",
        original_name: "foto.png",
        status: "ok",
        error_code: null,
        warnings: ["IMAGE_TARGET_SIZE_UNMET"],
        notices: [],
        counts: {},
        duplicate_of: null,
        formula_cells: null,
        comparison: {
          kind: "image",
          width_before: 1600,
          height_before: 900,
          width_after: 1600,
          height_after: 900,
          format_before: "png",
          format_after: "avif",
          bytes_before: 500_000,
          bytes_after: 180_000,
        },
      },
      {
        position: 1,
        upload_id: "7d3c2a1e-0000-4000-8000-000000000001",
        original_name: "tabela.csv",
        status: "ok",
        error_code: null,
        warnings: ["CSV_SHORT_ROWS_FILLED"],
        notices: [],
        counts: {},
        duplicate_of: null,
        formula_cells: null,
        comparison: null,
      },
      {
        position: 2,
        upload_id: "7d3c2a1e-0000-4000-8000-000000000002",
        original_name: "notas.txt",
        status: "ok",
        error_code: null,
        warnings: ["DETOX_EMPTY_FILE"],
        notices: [],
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
      "O tamanho-alvo pedido não pôde ser atingido nem na qualidade mínima; o menor arquivo encontrado foi gravado.",
    ),
  ).toBeVisible();
  await expect(
    page.getByText(
      "Havia linhas com menos colunas que o cabeçalho; os campos faltantes foram preenchidos como vazios.",
    ),
  ).toBeVisible();
  await expect(
    page.getByText("O arquivo de texto estava vazio (0 bytes) e foi mantido assim."),
  ).toBeVisible();
  await expect(page.getByText("AVIF", { exact: true })).toBeVisible();

  await expectNoWcagViolations(page, "recipes-v3-warnings-avif");
});

test("csv-janitor v3: troca PT-BR -> EN ao vivo traduz campos e erros dinâmicos @fake-api", async ({
  page,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("csv-janitor");

  await bancada.addFiles(CSV_FILES);
  await bancada.press("Adicionar ordenação");
  await expect(page.getByLabel("Coluna (linha 1)", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "EN — English", exact: true }).click();

  await expect(page.getByLabel("Column (row 1)", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add sort column", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "Sort rows by, column (row 1): enter the column name." }),
  ).toBeVisible();
  await expect(page.getByText("Error: Enter the column name.", { exact: true })).toBeVisible();
});
