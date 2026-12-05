import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { useEffect, type ReactElement, type ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiClientProvider } from "../api/ApiClientContext";
import { RunPage } from "../runs/RunPage";
import { fakeApi, problemResponse, runBody, RUN_ID, uploadIntentsHandler } from "../test/fakeApi";
import { testNow } from "../test/clock";
import { useUploadBatch } from "../upload/useUploadBatch";
import type { ReceivedContent } from "../upload/api";
import type { ContentUploader, UploadContentOptions } from "../upload/xhr";
import { ClientTelemetryProvider, useClientTelemetry } from "./TelemetryContext";
import { clientTelemetryBatchSchema, type ClientTelemetryEvent } from "./contract";
import type { ClientTelemetry } from "./reporter";

const REQUEST = "00000000-0000-4000-8000-000000000001";
const ARTIFACT = "00000000-0000-4000-8000-000000000002";
const clients: QueryClient[] = [];
afterEach(() => {
  clients.splice(0).forEach((client) => {
    client.clear();
  });
});

function collector() {
  const events: ClientTelemetryEvent[] = [];
  let cookie: string | null = "csrf-da-sessao";
  const session = (): string | null => cookie;
  let current: ClientTelemetry | null = null;
  const capture = (value: ClientTelemetry): void => {
    current = value;
  };
  const fetcher = vi.fn<typeof fetch>((_input, init) => {
    const raw: unknown = JSON.parse(typeof init?.body === "string" ? init.body : "null");
    events.push(...clientTelemetryBatchSchema.parse(raw).events);
    return Promise.resolve(new Response(null, { status: 204 }));
  });
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(queryClient);
  const wrapper = ({ children }: { children: ReactNode }): ReactElement => (
    <QueryClientProvider client={queryClient}>
      <ClientTelemetryProvider queryClient={queryClient} csrfToken={session} fetcher={fetcher}>
        <Probe capture={capture} />
        {children}
      </ClientTelemetryProvider>
    </QueryClientProvider>
  );
  return {
    events,
    wrapper,
    changeSession: (value: string | null) => {
      cookie = value;
    },
    flush: async () => {
      await act(async () => {
        current?.flush();
        await Promise.resolve();
      });
    },
  };
}

function Probe({ capture }: { readonly capture: (telemetry: ClientTelemetry) => void }): null {
  const telemetry = useClientTelemetry();
  useEffect(() => {
    capture(telemetry);
  }, [capture, telemetry]);
  return null;
}
function response(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    headers: { "Content-Type": "application/json", "X-Request-ID": REQUEST },
  });
}

describe("operações reais alimentam o transporte fechado", () => {
  it.each([false, true])(
    "404 sem Run confirmada não contamina lote (retorno download:%s)",
    async (redirected) => {
      const h = collector();
      const api = fakeApi({
        [`GET /api/v1/runs/${RUN_ID}`]: () => {
          const error = problemResponse(404, "NOT_FOUND");
          error.headers.set("X-Request-ID", REQUEST);
          return error;
        },
      });
      render(
        <ApiClientProvider client={api.client}>
          <h.wrapper>
            <MemoryRouter
              initialEntries={[`/execucoes/${RUN_ID}${redirected ? "?falha=GONE" : ""}`]}
            >
              <Routes>
                <Route path="/execucoes/:runId" element={<RunPage now={testNow} />} />
              </Routes>
            </MemoryRouter>
          </h.wrapper>
        </ApiClientProvider>,
      );
      expect(await screen.findByRole("alert")).toHaveTextContent("Não encontramos esta execução.");
      await h.flush();
      expect(h.events).toHaveLength(redirected ? 2 : 1);
      expect(h.events.find((event) => event.stage === "processing")).toMatchObject({
        stage: "processing",
        outcome: "rejected",
        error_code: "NOT_FOUND",
        request_id: REQUEST,
        observation: "partial",
      });
      expect(h.events.every((event) => event.run_id === undefined)).toBe(true);
      if (redirected)
        expect(h.events.find((event) => event.stage === "result")).toMatchObject({
          outcome: "rejected",
          error_code: "GONE",
          duration_ms: 0,
          observation: "partial",
        });
      h.changeSession("session-B");
      await h.flush();
      await h.flush();
      expect(h.events).toHaveLength(redirected ? 2 : 1);
    },
  );
  it("conclusão antiga do upload não é enviada com a sessão nova", async () => {
    const h = collector();
    const api = fakeApi({ "POST /api/v1/uploads": uploadIntentsHandler() });
    const pending: { options: UploadContentOptions; resolve: (result: ReceivedContent) => void }[] =
      [];
    const uploader: ContentUploader = {
      upload(options) {
        return new Promise((resolve) => {
          pending.push({ options, resolve });
        });
      },
    };
    const view = renderHook(
      () =>
        useUploadBatch({
          client: api.client,
          uploader,
          rateLimit: { maxAttempts: 1, fallbackDelayMs: 0, random: () => 0 },
          fetchSample: api.fetchMock,
        }),
      { wrapper: h.wrapper },
    );
    act(() => {
      view.result.current.add([new File(["A"], "CANARY-A.csv")]);
    });
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });
    h.changeSession("session-B");
    const old = pending[0];
    if (old === undefined) throw new Error("envio ausente");
    await act(async () => {
      old.options.observe?.({ outcome: "success", durationMs: 20, requestId: REQUEST });
      old.resolve({ id: ARTIFACT, state: "ready", size: 1, sha256: "a".repeat(64) });
      await Promise.resolve();
    });
    await h.flush();
    expect(h.events).toHaveLength(0);
    act(() => {
      view.result.current.add([new File(["B"], "CANARY-B.csv")]);
    });
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });
    const next = pending[1];
    if (next === undefined) throw new Error("envio ausente");
    const nextRequest = "00000000-0000-4000-8000-000000000003";
    await act(async () => {
      next.options.observe?.({ outcome: "success", durationMs: 20, requestId: nextRequest });
      next.resolve({ id: ARTIFACT, state: "ready", size: 1, sha256: "a".repeat(64) });
      await Promise.resolve();
    });
    await h.flush();
    expect(h.events).toHaveLength(1);
    expect(h.events[0]).toMatchObject({ stage: "upload", request_id: nextRequest });
    expect(JSON.stringify(h.events)).not.toContain("CANARY");
  });
  it("envio só confirma depois de ready commitado, incluindo tempo antes dos bytes", async () => {
    const h = collector();
    let clock = 0;
    vi.spyOn(performance, "now").mockImplementation(() => clock);
    const api = fakeApi({ "POST /api/v1/uploads": uploadIntentsHandler() });
    const pending: { options?: UploadContentOptions; resolve?: (result: ReceivedContent) => void } =
      {};
    const uploader: ContentUploader = {
      upload(options) {
        pending.options = options;
        return new Promise((resolve) => {
          pending.resolve = resolve;
        });
      },
    };
    const view = renderHook(
      () =>
        useUploadBatch({
          client: api.client,
          uploader,
          rateLimit: { maxAttempts: 1, fallbackDelayMs: 0, random: () => 0 },
          fetchSample: api.fetchMock,
        }),
      { wrapper: h.wrapper },
    );
    act(() => {
      view.result.current.add([new File(["CANARY-content"], "CANARY-name.csv")]);
    });
    await waitFor(() => {
      expect(pending.options).toBeDefined();
    });
    clock = 20;
    const options = pending.options;
    if (options === undefined) throw new Error("envio não começou");
    // O callback do transporte acontece antes do commit ready e não confirma a etapa.
    options.observe?.({ outcome: "success", durationMs: 20, requestId: REQUEST });
    await h.flush();
    expect(h.events).toHaveLength(0);
    clock = 80;
    const complete = pending.resolve;
    if (complete === undefined) throw new Error("envio sem callback");
    await act(async () => {
      complete({ id: ARTIFACT, state: "ready", size: 14, sha256: "a".repeat(64) });
      await Promise.resolve();
    });
    expect(view.result.current.entries[0]?.state.status).toBe("ready");
    await h.flush();
    expect(h.events).toEqual([
      {
        stage: "upload",
        outcome: "success",
        observation: "complete",
        duration_ms: 80,
        request_id: REQUEST,
      },
    ]);
    expect(JSON.stringify(h.events)).not.toContain("CANARY");
  });

  it("entrada direta é parcial, disponibilidade é separada e download nativo só registra início", async () => {
    const h = collector();
    const api = fakeApi({
      [`GET /api/v1/runs/${RUN_ID}`]: () => response(runBody({ status: "succeeded" })),
      [`GET /api/v1/runs/${RUN_ID}/results`]: () =>
        response({
          published: true,
          expires_at: null,
          artifacts: [
            {
              artifact_id: ARTIFACT,
              logical_name: "CANARY",
              role: "output",
              file_name: "CANARY.csv",
              availability: "available",
              source_artifact_id: null,
            },
          ],
        }),
    });
    render(
      <ApiClientProvider client={api.client}>
        <h.wrapper>
          <MemoryRouter initialEntries={[`/execucoes/${RUN_ID}`]}>
            <Routes>
              <Route path="/execucoes/:runId" element={<RunPage now={testNow} />} />
            </Routes>
          </MemoryRouter>
        </h.wrapper>
      </ApiClientProvider>,
    );
    const link = await screen.findByRole("link", { name: "Baixar CANARY.csv" });
    await h.flush();
    expect(
      h.events.some(
        (event) =>
          event.stage === "processing" &&
          event.outcome === "success" &&
          event.observation === "partial" &&
          event.request_id === REQUEST,
      ),
    ).toBe(true);
    expect(
      h.events.some(
        (event) =>
          event.stage === "result" && event.outcome === "success" && event.request_id === REQUEST,
      ),
    ).toBe(true);
    expect(link).toHaveAttribute("href", `/api/v1/artifacts/${ARTIFACT}/download`);
    expect(link).not.toHaveAttribute("download");
    const before = h.events.length;
    // Impede apenas o navegador de teste de navegar, depois do handler React do produto.
    document.addEventListener(
      "click",
      (event) => {
        expect(event.defaultPrevented).toBe(false);
        event.preventDefault();
      },
      { once: true },
    );
    fireEvent.click(link);
    await h.flush();
    expect(h.events.slice(before)).toEqual([
      {
        stage: "result",
        outcome: "download_started",
        duration_ms: 0,
        observation: "partial",
        run_id: RUN_ID,
      },
    ]);
    expect(JSON.stringify(h.events)).not.toContain("CANARY");
    expect(
      api.requests.filter((request) => new URL(request.url).pathname.endsWith("/download")),
    ).toHaveLength(0);
  });

  it("processamento rejeitado não vira falha técnica nem revela mensagem", async () => {
    const h = collector();
    const api = fakeApi({
      [`GET /api/v1/runs/${RUN_ID}`]: () =>
        response(
          runBody({ status: "failed", error: { code: "NO_VALID_OUTPUTS", message: "CANARY" } }),
        ),
    });
    render(
      <ApiClientProvider client={api.client}>
        <h.wrapper>
          <MemoryRouter initialEntries={[`/execucoes/${RUN_ID}`]}>
            <Routes>
              <Route path="/execucoes/:runId" element={<RunPage now={testNow} />} />
            </Routes>
          </MemoryRouter>
        </h.wrapper>
      </ApiClientProvider>,
    );
    await screen.findByText("CANARY");
    await h.flush();
    expect(
      h.events.some(
        (event) =>
          event.stage === "processing" &&
          event.outcome === "rejected" &&
          event.error_code === "NO_VALID_OUTPUTS",
      ),
    ).toBe(true);
    expect(h.events.some((event) => event.outcome === "technical_failure")).toBe(false);
    expect(JSON.stringify(h.events)).not.toContain("CANARY");
  });
});
