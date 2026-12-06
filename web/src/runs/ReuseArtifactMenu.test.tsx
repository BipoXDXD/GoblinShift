import { renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { appRoutes, preloadRoutes } from "../test/appRoutes";
import { axeViolations } from "../test/axe";
import { catalogHandler } from "../test/catalog";
import { fakeApi, jsonResponse, problemResponse, runBody, RUN_ID } from "../test/fakeApi";
import { fakeUploader } from "../test/fakeUploader";
import { currentUrl, renderRoutes } from "../test/renderRoutes";
import type { UploadDetails } from "../upload/api";
import { useUploadBatch } from "../upload/useUploadBatch";
import type { ResultReference } from "./commands";
import { ReuseArtifactMenu } from "./ReuseArtifactMenu";

await preloadRoutes(
  `/execucoes/${RUN_ID}`,
  "/bancada/downloads-detox",
  "/bancada/image-forge",
  "/bancada/csv-janitor",
  "/bancada/pdf-press",
);

const ARTIFACT_ID = "7d3c2a1e-0000-4000-8000-0000000000d1";
const UPLOAD_ID = "7d3c2a1e-0000-4000-8000-0000000000e1";
const SHA256 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";

function outputArtifact(fileName: string): ResultReference {
  return {
    artifact_id: ARTIFACT_ID,
    logical_name: fileName,
    role: "output",
    file_name: fileName,
    availability: "available",
    source_artifact_id: null,
  };
}

function uploadDetails(overrides: Partial<UploadDetails> = {}): UploadDetails {
  return {
    id: UPLOAD_ID,
    name: "foto.png",
    size: 4096,
    state: "ready",
    availability: "available",
    sha256: SHA256,
    created_at: "2026-10-14T12:00:00Z",
    ready_at: "2026-10-14T12:00:00Z",
    expires_at: "2026-10-15T12:00:00Z",
    ...overrides,
  };
}

function renderMenu(
  fileName: string,
  currentRecipeId?: string,
  handlers: Readonly<Record<string, () => Response | null>> = {},
) {
  const api = fakeApi(handlers);
  const view = renderRoutes({
    routes: [
      {
        path: "/menu",
        element: (
          <ReuseArtifactMenu
            artifact={outputArtifact(fileName)}
            {...(currentRecipeId === undefined ? {} : { currentRecipeId })}
          />
        ),
      },
      { path: "/bancada/:recipeId", element: <p>bancada-destino</p> },
    ],
    path: "/menu",
    client: api.client,
  });
  return { ...view, api };
}

describe("ReuseArtifactMenu", () => {
  it.each([
    ["foto.png", "image-forge", ["Downloads Detox", "Image Forge"]],
    ["clientes.csv", "csv-janitor", ["Downloads Detox", "CSV Janitor"]],
    ["contrato.pdf", "pdf-press", ["Downloads Detox", "PDF Press"]],
    ["clipe.mp4", "media-mill", ["Downloads Detox", "Media Mill"]],
    ["notas.txt", "downloads-detox", ["Downloads Detox"]],
  ])(
    "oferece receitas compatíveis para %s (atual %s)",
    async (fileName, currentRecipeId, expectedItems) => {
      const user = userEvent.setup();
      renderMenu(fileName, currentRecipeId);

      await user.click(screen.getByRole("button", { name: "Usar em outra receita…" }));

      const menu = screen.getByRole("menu");
      expect(menu).toBeVisible();
      expect(
        Array.from(menu.querySelectorAll('[role="menuitem"]'), (item) => item.textContent),
      ).toEqual(expectedItems);
    },
  );

  it("navega pelo menu via teclado e fecha com Escape devolvendo o foco", async () => {
    const user = userEvent.setup();
    const { container } = renderMenu("foto.png", "image-forge");
    const trigger = screen.getByRole("button", { name: "Usar em outra receita…" });

    expect(await axeViolations(container)).toEqual([]);

    trigger.focus();
    await user.keyboard("{ArrowDown}");
    const items = screen.getAllByRole("menuitem");
    expect(items[0]).toHaveFocus();
    expect(await axeViolations(container)).toEqual([]);

    await user.keyboard("{ArrowDown}");
    expect(items[1]).toHaveFocus();
    await user.keyboard("{Home}");
    expect(items[0]).toHaveFocus();
    await user.keyboard("{End}");
    expect(items[1]).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("chama POST /artifacts/{id}/reuse com Idempotency-Key e navega para ?upload=<id>", async () => {
    const user = userEvent.setup();
    const { api, router } = renderMenu("foto.png", "image-forge", {
      [`POST /api/v1/artifacts/${ARTIFACT_ID}/reuse`]: () => jsonResponse(uploadDetails(), 201),
    });

    await user.click(screen.getByRole("button", { name: "Usar em outra receita…" }));
    await user.click(screen.getByRole("menuitem", { name: "Downloads Detox" }));

    await waitFor(() => {
      expect(currentUrl(router)).toBe(`/bancada/downloads-detox?upload=${UPLOAD_ID}`);
    });
    const reuseRequest = api.requests.find((request) =>
      new URL(request.url).pathname.endsWith(`/artifacts/${ARTIFACT_ID}/reuse`),
    );
    expect(reuseRequest?.headers.get("idempotency-key")).toBeTruthy();
  });

  it("mostra erro quando POST /artifacts/{id}/reuse falha", async () => {
    const user = userEvent.setup();
    renderMenu("foto.png", "image-forge", {
      [`POST /api/v1/artifacts/${ARTIFACT_ID}/reuse`]: () => problemResponse(409, "STATE_CONFLICT"),
    });

    await user.click(screen.getByRole("button", { name: "Usar em outra receita…" }));
    await user.click(screen.getByRole("menuitem", { name: "Downloads Detox" }));

    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("não aparece em artefatos que não são output ou indisponíveis na RunPage", async () => {
    const api = fakeApi({
      [`GET /api/v1/runs/${RUN_ID}`]: () =>
        jsonResponse(runBody({ status: "succeeded", recipe_id: "csv-janitor" })),
      [`GET /api/v1/runs/${RUN_ID}/results`]: () =>
        jsonResponse({
          published: true,
          expires_at: "2026-10-21T12:00:00Z",
          artifacts: [
            {
              artifact_id: ARTIFACT_ID,
              logical_name: "relatorio.json",
              role: "report",
              file_name: "relatorio.json",
              availability: "available",
              source_artifact_id: null,
            },
          ],
        }),
    });
    renderRoutes({
      routes: appRoutes(api.client),
      path: `/execucoes/${RUN_ID}`,
      client: api.client,
    });

    await screen.findByRole("link", { name: "Baixar relatorio.json" });
    expect(screen.queryByRole("button", { name: "Usar em outra receita…" })).toBeNull();
  });
});

describe("Pré-carregamento ?upload=<uuid> na Bancada", () => {
  it("semeia useUploadBatch já pronto sem criar intenção nem PUT", () => {
    const api = fakeApi({});
    const { uploader } = fakeUploader({ autoResolve: false });
    const upload = uploadDetails({ name: "saida-anterior.png", size: 8192 });
    const { result } = renderHook(() =>
      useUploadBatch({
        client: api.client,
        uploader,
        rateLimit: { maxAttempts: 1, fallbackDelayMs: 0, random: () => 0 },
        fetchSample: () => Promise.reject(new Error("sem amostra")),
        preloadedUpload: upload,
      }),
    );

    expect(result.current.entries).toHaveLength(1);
    const [entry] = result.current.entries;
    expect(entry?.file.name).toBe("saida-anterior.png");
    expect(entry?.file.size).toBe(8192);
    expect(entry?.state).toEqual({ status: "ready", uploadId: UPLOAD_ID, sha256: SHA256 });
    expect(api.requests).toHaveLength(0);
  });

  it("abre a Bancada com ?upload=<uuid> pronto e executa usando o upload_id reutilizado", async () => {
    const user = userEvent.setup();
    const acceptedRun = {
      ...runBody({ recipe_id: "downloads-detox" }),
      idempotency_expires_at: "2026-10-15T12:00:00Z",
    };
    const api = fakeApi({
      "GET /api/v1/catalog": catalogHandler(),
      [`GET /api/v1/uploads/${UPLOAD_ID}`]: () =>
        jsonResponse(uploadDetails({ name: "foto-tratada.png", size: 2048 })),
      "POST /api/v1/runs": () => jsonResponse(acceptedRun, 202),
      [`GET /api/v1/runs/${RUN_ID}`]: () =>
        jsonResponse(runBody({ recipe_id: "downloads-detox", status: "succeeded" })),
    });
    const { uploader } = fakeUploader({ autoResolve: false });
    const { router } = renderRoutes({
      routes: appRoutes(api.client, { uploader }),
      path: `/bancada/downloads-detox?upload=${UPLOAD_ID}`,
      client: api.client,
    });

    expect(await screen.findByText("foto-tratada.png")).toBeVisible();
    expect(screen.getByText("Enviado")).toBeVisible();
    expect(screen.getByText("Arquivo pronto para uso: foto-tratada.png.")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await waitFor(() => {
      expect(currentUrl(router)).toBe(`/execucoes/${RUN_ID}`);
    });
    const postRuns = api.requests.filter(
      (request) => request.method === "POST" && new URL(request.url).pathname === "/api/v1/runs",
    );
    expect(postRuns).toHaveLength(1);
    const postUploads = api.requests.filter(
      (request) => request.method === "POST" && new URL(request.url).pathname === "/api/v1/uploads",
    );
    expect(postUploads).toHaveLength(0);
  });

  it.each([
    [
      "não encontrado (404)",
      () => problemResponse(404, "NOT_FOUND"),
      "Este arquivo reutilizado não está mais disponível ou já expirou.",
    ],
    [
      "expirado",
      () => jsonResponse(uploadDetails({ availability: "expired" })),
      "Este arquivo reutilizado não está mais disponível ou já expirou.",
    ],
    [
      "ainda enviando",
      () => jsonResponse(uploadDetails({ state: "receiving" })),
      "Este arquivo ainda não terminou de ser preparado.",
    ],
  ])("mostra aviso quando o upload pré-carregado está %s", async (_label, handler, expected) => {
    const api = fakeApi({
      "GET /api/v1/catalog": catalogHandler(),
      [`GET /api/v1/uploads/${UPLOAD_ID}`]: handler,
    });
    renderRoutes({
      routes: appRoutes(api.client),
      path: `/bancada/downloads-detox?upload=${UPLOAD_ID}`,
      client: api.client,
    });

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(expected);
    expect(screen.getByLabelText("Escolher arquivos")).toBeEnabled();
  });
});
