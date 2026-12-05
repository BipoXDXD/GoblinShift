import type { CsrfTokenSource } from "../api/csrf";
import {
  clientTelemetryEventSchema,
  MAX_BATCH_BYTES,
  MAX_BATCH_EVENTS,
  type ClientTelemetryBatch,
  type ClientTelemetryEvent,
} from "./contract";
import type { TelemetryTransport } from "./transport";

export interface ClientTelemetry {
  record(event: ClientTelemetryEvent): void;
  flush(): void;
  dispose(): void;
}

interface ReporterOptions {
  readonly transport: TelemetryTransport;
  readonly monotonicNow: () => number;
  readonly sessionKey: CsrfTokenSource;
  readonly onSessionMismatch?: () => void;
}

interface Flight {
  readonly controller: AbortController;
  readonly timer: ReturnType<typeof setTimeout>;
}

/** Uma instância pertence a uma geração da sessão. Referências antigas nunca encaminham à nova. */
export function createClientTelemetry(options: ReporterOptions): ClientTelemetry {
  const session = readSession(options.sessionKey);
  const queue: ClientTelemetryEvent[] = [];
  const local = { dropped: 0 };
  let disposed = false;
  let firstQueuedAt = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let flight: Flight | null = null;

  const dispose = (): void => {
    disposed = true;
    queue.length = 0;
    clearTimeout(timer);
    if (flight !== null) {
      clearTimeout(flight.timer);
      flight.controller.abort();
      flight = null;
    }
    document.removeEventListener("visibilitychange", visibility);
  };
  const belongsToSession = (): boolean => {
    if (disposed) return false;
    if (readSession(options.sessionKey) !== session) {
      dispose();
      options.onSessionMismatch?.();
      return false;
    }
    return session !== null;
  };
  const arm = (): void => {
    clearTimeout(timer);
    if (disposed || flight !== null || queue.length === 0) return;
    const delay = Math.max(0, 5000 - (options.monotonicNow() - firstQueuedAt));
    timer = setTimeout(flush, delay);
  };
  const settled = (completed: Flight): void => {
    if (flight !== completed) return;
    clearTimeout(completed.timer);
    flight = null;
    if (!belongsToSession() || queue.length === 0) return;
    if (
      queue.length >= MAX_BATCH_EVENTS ||
      document.visibilityState === "hidden" ||
      options.monotonicNow() - firstQueuedAt >= 5000
    )
      flush();
    else arm();
  };
  const flush = (): void => {
    try {
      if (!belongsToSession() || flight !== null || queue.length === 0) return;
      clearTimeout(timer);
      const events: ClientTelemetryEvent[] = [];
      while (queue.length > 0 && events.length < MAX_BATCH_EVENTS) {
        const next = queue[0];
        if (next === undefined) break;
        if (byteLength([...events, next]) > MAX_BATCH_BYTES) break;
        events.push(next);
        queue.shift();
      }
      if (queue.length > 0) firstQueuedAt = options.monotonicNow();
      if (events.length === 0) return;
      const controller = new AbortController();
      const current: Flight = {
        controller,
        timer: setTimeout(() => {
          controller.abort();
          settled(current);
        }, 2000),
      };
      flight = current;
      const batch: ClientTelemetryBatch = { version: 1, events };
      try {
        void options.transport.send(batch, controller.signal).then(
          () => {
            settled(current);
          },
          () => {
            settled(current);
          },
        );
      } catch {
        settled(current);
      }
    } catch {
      // Falha analítica nunca propaga para quem executou a operação do produto.
    }
  };
  const visibility = (): void => {
    if (!belongsToSession()) return;
    if (document.visibilityState === "hidden") flush();
    else arm();
  };
  document.addEventListener("visibilitychange", visibility);
  return {
    record(event): void {
      try {
        if (!belongsToSession()) return;
        const parsed = clientTelemetryEventSchema.safeParse(event);
        if (!parsed.success || byteLength([parsed.data]) > MAX_BATCH_BYTES) {
          local.dropped += 1;
          return;
        }
        if (queue.length === 32) {
          queue.shift();
          local.dropped += 1;
        }
        if (queue.length === 0) firstQueuedAt = options.monotonicNow();
        queue.push(parsed.data);
        if (queue.length >= MAX_BATCH_EVENTS) flush();
        else arm();
      } catch {
        local.dropped += 1;
      }
    },
    flush,
    dispose,
  };
}

function byteLength(events: readonly ClientTelemetryEvent[]): number {
  return new TextEncoder().encode(JSON.stringify({ version: 1, events })).length;
}

function readSession(source: CsrfTokenSource): string | null {
  try {
    return source();
  } catch {
    return null;
  }
}
