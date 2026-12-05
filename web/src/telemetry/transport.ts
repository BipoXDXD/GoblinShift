import { CSRF_HEADER, type CsrfTokenSource } from "../api/csrf";
import { MAX_BATCH_BYTES, TELEMETRY_PATH, type ClientTelemetryBatch } from "./contract";

export interface TelemetryTransport {
  send(batch: ClientTelemetryBatch, signal: AbortSignal): Promise<void>;
}

interface TransportOptions {
  readonly fetch: typeof fetch;
  readonly csrfToken: CsrfTokenSource;
}

/** Transporte independente: não passa por ApiClient nem instrumenta sua própria falha. */
export function createTelemetryTransport(options: TransportOptions): TelemetryTransport {
  return {
    async send(batch, signal): Promise<void> {
      const token = options.csrfToken();
      if (token === null) return;
      const body = JSON.stringify(batch);
      if (new TextEncoder().encode(body).length > MAX_BATCH_BYTES) return;
      const response = await options.fetch(TELEMETRY_PATH, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", [CSRF_HEADER]: token },
        body,
        keepalive: true,
        signal,
      });
      // Nenhum corpo de erro é lido/retido. O reporter descarta lotes não confirmados.
      if (!response.ok) throw new Error("telemetry_delivery_failed");
    },
  };
}
