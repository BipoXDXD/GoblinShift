import { describe, expect, it, vi } from "vitest";

import { createTelemetryTransport } from "./transport";
import type { ClientTelemetryBatch } from "./contract";

const batch: ClientTelemetryBatch = {
  version: 1,
  events: [
    { stage: "result", outcome: "download_started", observation: "partial", duration_ms: 0 },
  ],
};

describe("transporte analítico independente", () => {
  it("usa a própria origem, CSRF e keepalive sem cabeçalho de trace/ID", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    const signal = new AbortController().signal;
    await createTelemetryTransport({ fetch: fetcher, csrfToken: () => "csrf" }).send(batch, signal);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith("/api/v1/telemetry/client", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": "csrf" },
      body: JSON.stringify(batch),
      keepalive: true,
      signal,
    });
    const body = fetcher.mock.calls[0]?.[1]?.body;
    expect(typeof body).toBe("string");
    expect(
      new TextEncoder().encode(typeof body === "string" ? body : "").length,
    ).toBeLessThanOrEqual(4096);
  });
  it.each([429, 500, 503])("não repete status %s nem lê corpo remoto", async (status) => {
    const response = new Response("CANARY", { status });
    const read = vi.spyOn(response, "text");
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(response);
    await expect(
      createTelemetryTransport({ fetch: fetcher, csrfToken: () => "csrf" }).send(
        batch,
        new AbortController().signal,
      ),
    ).rejects.toThrow("telemetry_delivery_failed");
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(read).not.toHaveBeenCalled();
  });
  it("sem cookie não abre conexão", async () => {
    const fetcher = vi.fn<typeof fetch>();
    await createTelemetryTransport({ fetch: fetcher, csrfToken: () => null }).send(
      batch,
      new AbortController().signal,
    );
    expect(fetcher).not.toHaveBeenCalled();
  });
});
