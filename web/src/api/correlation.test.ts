import { describe, expect, it, vi } from "vitest";
import { z } from "zod";

import { createApiClient } from "./client";

const REQUEST = "00000000-0000-4000-8000-000000000001";
const schema = z.object({ id: z.string() });

function clientFor(response: Response | Error) {
  const fetcher = vi.fn<typeof fetch>(() =>
    response instanceof Error ? Promise.reject(response) : Promise.resolve(response),
  );
  return {
    fetcher,
    client: createApiClient({ fetch: fetcher, csrfToken: () => null, now: Date.now }),
  };
}

describe("correlação vem somente do header de resposta", () => {
  it("sucesso validado preserva header e não envia ID/trace de navegador", async () => {
    const h = clientFor(new Response('{"id":"ok"}', { headers: { "X-Request-ID": REQUEST } }));
    expect(await h.client.request({ method: "GET", path: "/api/v1/runs", schema })).toMatchObject({
      requestId: REQUEST,
      data: { id: "ok" },
    });
    const headers = new Headers(h.fetcher.mock.calls[0]?.[1]?.headers);
    expect(headers.has("X-Request-ID")).toBe(false);
    expect(headers.has("traceparent")).toBe(false);
  });
  it.each(['{"id":1}', "not-json"])(
    "parse inválido preserva ID sem eco do corpo %s",
    async (body) => {
      const h = clientFor(new Response(body, { headers: { "X-Request-ID": REQUEST } }));
      await expect(
        h.client.request({ method: "GET", path: "/api/v1/runs", schema }),
      ).rejects.toMatchObject({ requestId: REQUEST, failure: { kind: "unexpected-response" } });
    },
  );
  it("falha lendo o corpo conserva o header recebido", async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.error(new Error("CANARY"));
      },
    });
    const h = clientFor(new Response(body, { headers: { "X-Request-ID": REQUEST } }));
    await expect(
      h.client.request({ method: "GET", path: "/api/v1/runs", schema }),
    ).rejects.toMatchObject({
      requestId: REQUEST,
      failure: { kind: "network" },
      message: "chamada à API falhou: network",
    });
  });
  it("rede antes dos headers e header inválido não inventam UUID", async () => {
    const h = clientFor(new TypeError("CANARY"));
    await expect(
      h.client.request({ method: "GET", path: "/api/v1/runs", schema }),
    ).rejects.toMatchObject({ requestId: null });
    const invalid = clientFor(
      new Response('{"id":"ok"}', { headers: { "X-Request-ID": "CANARY" } }),
    );
    expect(
      (await invalid.client.request({ method: "GET", path: "/api/v1/runs", schema })).requestId,
    ).toBeNull();
  });
  it("texto de preview conserva o mesmo mecanismo de correlação", async () => {
    const h = clientFor(new Response("coluna\nvalor", { headers: { "X-Request-ID": REQUEST } }));
    expect(await h.client.requestText({ path: "/api/v1/artifacts/preview" })).toMatchObject({
      requestId: REQUEST,
      data: "coluna\nvalor",
    });
  });
});
