import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, onTestFinished } from "vitest";

import { appRoutes, preloadRoutes } from "../test/appRoutes";
import { catalogHandler } from "../test/catalog";
import {
  fakeApi,
  jsonResponse,
  problemResponse,
  runBody,
  RUN_ID,
  screenRequests,
} from "../test/fakeApi";
import { presetBody, PRESET_ID } from "../test/presets";
import { renderRoutes } from "../test/renderRoutes";
import { TEXT } from "../text";
import { DRAFT_TTL_MS, saveDraft } from "./draft";

await preloadRoutes(
  "/bancada/csv-janitor",
  "/bancada/image-forge",
  "/bancada/media-mill",
  "/historico",
);

const PARAMETERS = {
  input_delimiter: ",",
  output_delimiter: ";",
  trim_columns: ["email"],
  case_rules: [],
  filters: [],
  deduplicate_by: [],
  output_columns: null,
  formula_guard: "tab_prefix",
};

/**
 * O texto de cada região `role="status"` no momento em que ela entrou no DOM, antes de qualquer
 * efeito de um quadro seguinte.
 */
function recordStatusInsertions(): Map<Element, string> {
  const inserted = new Map<Element, string>();
  const observer = new MutationObserver((mutations) => {
    for (const node of mutations.flatMap((mutation) => [...mutation.addedNodes])) {
      if (!(node instanceof Element)) {
        continue;
      }
      const regions = [node, ...node.querySelectorAll("[role=status]")].filter(
        (element) => element.getAttribute("role") === "status",
      );
      for (const region of regions) {
        inserted.set(region, region.textContent);
      }
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });
  onTestFinished(() => {
    observer.disconnect();
  });
  return inserted;
}

/** As regiões `role="status"` com o aviso de origem da execução. */
function reuseAnnouncers(): HTMLElement[] {
  return screen
    .getAllByRole("status")
    .filter((region) => region.textContent.startsWith("Parâmetros da execução de"));
}

function setup(run: () => Response, path = `/bancada/csv-janitor?execucao=${RUN_ID}`) {
  const api = fakeApi({
    "GET /api/v1/catalog": catalogHandler(),
    [`GET /api/v1/runs/${RUN_ID}`]: run,
    [`GET /api/v1/presets/${PRESET_ID}`]: () => jsonResponse(presetBody()),
  });
  renderRoutes({ routes: appRoutes(api.client), path, client: api.client });
  return api;
}

describe("Bancada aberta pela execução (reutilizar parâmetros)", () => {
  it("pré-preenche com os parâmetros da execução e diz de qual", async () => {
    setup(() => jsonResponse(runBody({ status: "succeeded", parameters: PARAMETERS })));

    expect(await screen.findByText(/^Parâmetros da execução de /)).toBeVisible();
    expect(screen.getByLabelText("Delimitador dos arquivos de saída")).toHaveValue(";");
    expect(screen.getByLabelText("Colunas sem espaços nas pontas")).toHaveValue("email");
  });

  it("parâmetros que já não estão guardados abrem os padrões com o motivo", async () => {
    setup(() => jsonResponse(runBody({ status: "succeeded", parameters: null })));

    expect(await screen.findByText(/não estão mais guardados/)).toBeVisible();
    expect(screen.getByLabelText("Delimitador dos arquivos de saída")).toHaveValue(",");
  });

  it("parâmetros da v1 abrem na v2 com aviso", async () => {
    setup(
      () =>
        jsonResponse(
          runBody({
            recipe_id: "image-forge",
            recipe_version: 1,
            status: "succeeded",
            parameters: {
              max_width: 800,
              max_height: 1600,
              output_format: "png",
              jpeg_quality: 85,
              jpeg_background: "#FFFFFF",
              make_thumbnails: false,
            },
          }),
        ),
      `/bancada/image-forge?execucao=${RUN_ID}`,
    );

    const notice = await screen.findByText(/^Parâmetros da execução de /);
    expect(notice).toHaveTextContent(TEXT.workbench.olderVersionLoaded(1));
    expect(screen.getByRole("combobox", { name: "Formato de saída" })).toHaveValue("png");
    expect(screen.getByRole("textbox", { name: "Largura máxima, em pixels" })).toHaveValue("800");
    expect(
      screen.getByRole("radio", { name: "Caber na caixa (mantém a proporção)" }),
    ).toBeChecked();
  });

  it("execução de outra receita abre os padrões e avisa", async () => {
    setup(() =>
      jsonResponse(runBody({ recipe_id: "image-forge", status: "succeeded", parameters: {} })),
    );

    expect(await screen.findByText(/Esta execução é de outra receita/)).toBeVisible();
  });

  it("execução do PDF Press com páginas escolhidas reabre sem elas e pede para escolhê-las de novo", async () => {
    setup(
      () =>
        jsonResponse(
          runBody({
            recipe_id: "pdf-press",
            status: "succeeded",
            parameters: {
              operation: "select",
              pages_per_document: 1,
              select: [{ upload_id: "0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b", page_number: 2 }],
            },
          }),
        ),
      `/bancada/pdf-press?execucao=${RUN_ID}`,
    );

    const notice = await screen.findByText(/^Parâmetros da execução de /);
    expect(notice).toHaveTextContent(
      "As páginas escolhidas dependem dos arquivos enviados; escolha-as de novo.",
    );
    expect(screen.queryByText(/Esta execução é de outra receita/)).toBeNull();
    expect(screen.getByRole("combobox", { name: "O que fazer com os PDFs" })).toHaveValue("select");
  });

  it("com a execução já em cache, a região viva nasce vazia e só depois recebe o aviso", async () => {
    const run = runBody({ status: "succeeded", parameters: PARAMETERS });
    const api = fakeApi({
      "GET /api/v1/catalog": catalogHandler(),
      "GET /api/v1/runs": () => jsonResponse({ data: [run], next_cursor: null }),
      [`GET /api/v1/runs/${RUN_ID}`]: () => jsonResponse(run),
    });
    const { router } = renderRoutes({
      routes: appRoutes(api.client),
      path: "/historico",
      client: api.client,
    });
    const user = userEvent.setup();
    const reuse = async (): Promise<void> => {
      await user.click(await screen.findByRole("link", { name: /^Reutilizar parâmetros/ }));
      // O aviso aparece duas vezes: no parágrafo visível e na região viva.
      await screen.findAllByText(/^Parâmetros da execução de /);
    };
    await reuse();
    await router.navigate("/historico");
    // Na volta, catálogo e execução vêm do cache: a Bancada monta já com o aviso pronto. O clique é
    // um evento discreto, e o React roda os efeitos dele sem esperar o navegador pintar.
    const inserted = recordStatusInsertions();

    await reuse();

    await waitFor(() => {
      expect(reuseAnnouncers()).toHaveLength(1);
    });
    // Montada já com o texto, a região não seria anunciada (WCAG 4.1.3).
    expect(inserted.get(reuseAnnouncers()[0] ?? document.body)).toBe("");
  });

  it("execução que não existe mostra a falha e a Bancada com os padrões", async () => {
    setup(() => problemResponse(404, "NOT_FOUND"));

    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.getByLabelText("Escolher arquivos")).toBeInTheDocument();
  });

  it("com ?preset= e ?execucao= juntos, vale o preset e a execução nem é pedida", async () => {
    const api = setup(
      () => jsonResponse(runBody({ status: "succeeded", parameters: PARAMETERS })),
      `/bancada/csv-janitor?execucao=${RUN_ID}&preset=${PRESET_ID}`,
    );

    expect(await screen.findByText(/^Parâmetros do preset Clientes do mês\./)).toBeVisible();
    expect(screen.getByLabelText("Colunas sem espaços nas pontas")).toHaveValue("nome");
    expect(
      screenRequests(api.requests).filter((request) => request.url.includes("/runs/")),
    ).toEqual([]);
  });

  it("parâmetros da v1 do Media Mill abrem na v3 com aviso", async () => {
    setup(
      () =>
        jsonResponse(
          runBody({
            recipe_id: "media-mill",
            recipe_version: 1,
            status: "succeeded",
            parameters: {
              extract_audio: true,
              audio_format: "flac",
              audio_stream_index: 1,
              thumbnail_count: 3,
            },
          }),
        ),
      `/bancada/media-mill?execucao=${RUN_ID}`,
    );

    const notice = await screen.findByText(/^Parâmetros da execução de /);
    expect(notice).toHaveTextContent(TEXT.workbench.olderVersionLoaded(1));
    expect(screen.getByRole("radio", { name: "FLAC (compressão sem perdas)" })).toBeChecked();
    expect(screen.getByRole("textbox", { name: "Faixa de áudio" })).toHaveValue("1");
    expect(screen.getByRole("radio", { name: "Três, em 10%, 50% e 90% da duração" })).toBeChecked();
    expect(screen.getByRole("textbox", { name: "Fim do trecho" })).toHaveValue("");
  });

  it("parâmetros da v2 do Media Mill abrem na v3 com aviso", async () => {
    setup(
      () =>
        jsonResponse(
          runBody({
            recipe_id: "media-mill",
            recipe_version: 2,
            status: "succeeded",
            parameters: {
              extract_audio: true,
              audio_format: "mp3",
              audio_bitrate_kbps: 256,
              audio_stream_index: null,
              thumbnail_count: 3,
              trim_start_ms: 5000,
              trim_end_ms: 45000,
            },
          }),
        ),
      `/bancada/media-mill?execucao=${RUN_ID}`,
    );

    const notice = await screen.findByText(/^Parâmetros da execução de /);
    expect(notice).toHaveTextContent(TEXT.workbench.olderVersionLoaded(2));
    expect(
      screen.getByRole("radio", { name: "MP3 (com perda, toca em qualquer lugar)" }),
    ).toBeChecked();
    expect(screen.getByRole("combobox", { name: "Qualidade do áudio, em kbps" })).toHaveValue(
      "256",
    );
    expect(screen.getByRole("textbox", { name: "Início do trecho" })).toHaveValue("0:05");
    expect(screen.getByRole("textbox", { name: "Fim do trecho" })).toHaveValue("0:45");
    expect(
      screen.getByRole("checkbox", { name: "Converter vídeo curto para WebM (VP9)" }),
    ).not.toBeChecked();
  });
});

describe("Bancada: rascunho pós-401", () => {
  afterEach(() => {
    window.sessionStorage.clear();
  });

  function setupSubmit(runs: () => Response, path = "/bancada/csv-janitor") {
    const api = fakeApi({
      "GET /api/v1/catalog": catalogHandler(),
      "POST /api/v1/uploads": () =>
        jsonResponse(
          {
            items: [
              {
                id: "0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b",
                name: "sigilo.csv",
                size: 8,
                state: "created",
                expires_at: "2026-10-15T12:00:00Z",
                content: {
                  method: "PUT",
                  url: "/api/v1/uploads/0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b/content",
                  headers: { "Content-Type": "application/octet-stream" },
                },
              },
            ],
          },
          201,
        ),
      "PUT /api/v1/uploads/0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b/content": () =>
        jsonResponse({
          id: "0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b",
          state: "ready",
          size: 8,
          sha256: "0".repeat(64),
        }),
      [`GET /api/v1/presets/${PRESET_ID}`]: () => jsonResponse(presetBody()),
      [`GET /api/v1/runs/${RUN_ID}`]: () =>
        jsonResponse(runBody({ status: "succeeded", parameters: PARAMETERS })),
      "POST /api/v1/runs": runs,
    });
    const view = renderRoutes({ routes: appRoutes(api.client), path, client: api.client });
    return { ...view, api, user: userEvent.setup() };
  }

  it("401 ao processar guarda o rascunho e a volta o restaura com o aviso", async () => {
    const first = setupSubmit(() => problemResponse(401, "AUTHENTICATION_REQUIRED"));
    await first.user.upload(await screen.findByLabelText("Escolher arquivos"), [
      new File(["a,b\n1,2\n"], "sigilo.csv", { type: "text/csv" }),
    ]);
    await screen.findByText("Enviado");
    await first.user.selectOptions(
      screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" }),
      ";",
    );

    await first.user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("region", { name: "Entre para continuar" });
    const rawDraft = window.sessionStorage.getItem("gs-rascunho:csv-janitor");
    expect(rawDraft).not.toBeNull();
    expect(rawDraft).not.toContain("sigilo.csv");
    expect(rawDraft).not.toContain("0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b");
    first.unmount();

    setupSubmit(() => problemResponse(500, "INTERNAL_ERROR"));

    expect(await screen.findByText(TEXT.workbench.draftRestored)).toBeVisible();
    expect(screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" })).toHaveValue(
      ";",
    );
    expect(window.sessionStorage.getItem("gs-rascunho:csv-janitor")).toBeNull();
  });

  it("401 com REAUTH_REQUIRED também guarda o rascunho e a volta o restaura", async () => {
    const first = setupSubmit(() => problemResponse(401, "REAUTH_REQUIRED"));
    await first.user.upload(await screen.findByLabelText("Escolher arquivos"), [
      new File(["a,b\n1,2\n"], "sigilo.csv", { type: "text/csv" }),
    ]);
    await screen.findByText("Enviado");
    await first.user.selectOptions(
      screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" }),
      ";",
    );

    await first.user.click(screen.getByRole("button", { name: "Executar" }));
    await screen.findByRole("region", { name: "Entre de novo para confirmar" });
    expect(window.sessionStorage.getItem("gs-rascunho:csv-janitor")).not.toBeNull();
    first.unmount();

    setupSubmit(() => problemResponse(500, "INTERNAL_ERROR"));

    expect(await screen.findByText(TEXT.workbench.draftRestored)).toBeVisible();
    expect(screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" })).toHaveValue(
      ";",
    );
  });

  it("rascunho de outra receita não entra", async () => {
    saveDraft(() => window.sessionStorage, {
      recipeId: "csv-janitor",
      recipeVersion: "2",
      stored: { kind: "kept", parameters: { output_delimiter: ";" } },
      savedAtMs: Date.now(),
    });

    setupSubmit(() => problemResponse(500, "INTERNAL_ERROR"), "/bancada/image-forge");

    await screen.findByLabelText("Escolher arquivos");
    expect(screen.queryByText(TEXT.workbench.draftRestored)).toBeNull();
    expect(window.sessionStorage.getItem("gs-rascunho:csv-janitor")).not.toBeNull();
  });

  it("rascunho expirado ou de outra versão não entra e é apagado", async () => {
    saveDraft(() => window.sessionStorage, {
      recipeId: "csv-janitor",
      recipeVersion: "2",
      stored: { kind: "kept", parameters: { output_delimiter: ";" } },
      savedAtMs: Date.now() - DRAFT_TTL_MS - 1_000,
    });

    const expired = setupSubmit(() => problemResponse(500, "INTERNAL_ERROR"));
    await screen.findByLabelText("Escolher arquivos");
    expect(screen.queryByText(TEXT.workbench.draftRestored)).toBeNull();
    expect(screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" })).toHaveValue(
      ",",
    );
    expect(window.sessionStorage.getItem("gs-rascunho:csv-janitor")).toBeNull();
    expired.unmount();

    saveDraft(() => window.sessionStorage, {
      recipeId: "csv-janitor",
      recipeVersion: "1",
      stored: { kind: "kept", parameters: { output_delimiter: ";" } },
      savedAtMs: Date.now(),
    });

    setupSubmit(() => problemResponse(500, "INTERNAL_ERROR"));
    await screen.findByLabelText("Escolher arquivos");
    expect(screen.queryByText(TEXT.workbench.draftRestored)).toBeNull();
    expect(screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" })).toHaveValue(
      ",",
    );
    expect(window.sessionStorage.getItem("gs-rascunho:csv-janitor")).toBeNull();
  });

  it("preset na URL vence o rascunho e apaga o salvo", async () => {
    saveDraft(() => window.sessionStorage, {
      recipeId: "csv-janitor",
      recipeVersion: "2",
      stored: { kind: "kept", parameters: { output_delimiter: "\t" } },
      savedAtMs: Date.now(),
    });

    setupSubmit(
      () => problemResponse(500, "INTERNAL_ERROR"),
      `/bancada/csv-janitor?preset=${PRESET_ID}`,
    );

    expect(await screen.findByText(/^Parâmetros do preset Clientes do mês\./)).toBeVisible();
    expect(screen.getByLabelText("Delimitador dos arquivos de saída")).toHaveValue(";");
    expect(screen.queryByText(TEXT.workbench.draftRestored)).toBeNull();
    await act(() => Promise.resolve());
    expect(window.sessionStorage.getItem("gs-rascunho:csv-janitor")).toBeNull();
  });

  it("401 no PDF Press em select guarda operação sem persistir upload_id ou nome de arquivo", async () => {
    const view = setupSubmit(
      () => problemResponse(401, "AUTHENTICATION_REQUIRED"),
      "/bancada/pdf-press",
    );
    await view.user.upload(await screen.findByLabelText("Escolher arquivos"), [
      new File(["%PDF-1.4\n"], "sigilo.pdf", { type: "application/pdf" }),
    ]);
    await screen.findByText("Enviado");
    await view.user.selectOptions(
      screen.getByRole("combobox", { name: "O que fazer com os PDFs" }),
      "select",
    );
    await view.user.click(screen.getByRole("button", { name: "Adicionar item" }));
    await view.user.selectOptions(
      screen.getByRole("combobox", { name: "PDF do item 1" }),
      "sigilo.pdf",
    );
    await view.user.type(screen.getByRole("textbox", { name: "Páginas do item 1" }), "1");

    await view.user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("region", { name: "Entre para continuar" });
    const rawDraft = window.sessionStorage.getItem("gs-rascunho:pdf-press");
    expect(rawDraft).not.toBeNull();
    expect(rawDraft).not.toContain("sigilo.pdf");
    expect(rawDraft).not.toContain("0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b");
    expect(rawDraft).toContain('"operation":"select"');
  });
});
