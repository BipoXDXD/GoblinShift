import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ClientTelemetryBatch, ClientTelemetryEvent } from "./contract";
import { createClientTelemetry, type ClientTelemetry } from "./reporter";

const event: ClientTelemetryEvent = {
  stage: "upload",
  outcome: "success",
  duration_ms: 1,
  observation: "complete",
};
const reporters: ClientTelemetry[] = [];
beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  reporters.splice(0).forEach((reporter) => {
    reporter.dispose();
  });
  vi.useRealTimers();
});

function harness(pending = false) {
  const batches: ClientTelemetryBatch[] = [];
  const signals: AbortSignal[] = [];
  let token: string | null = "session-A";
  let finish: (() => void) | undefined;
  const send = vi.fn((batch: ClientTelemetryBatch, signal: AbortSignal): Promise<void> => {
    batches.push(batch);
    signals.push(signal);
    return pending
      ? new Promise<void>((resolve) => {
          finish = resolve;
        })
      : Promise.resolve();
  });
  const reporter = createClientTelemetry({
    transport: { send },
    monotonicNow: Date.now,
    sessionKey: () => token,
  });
  reporters.push(reporter);
  return {
    reporter,
    batches,
    signals,
    send,
    finish: () => {
      finish?.();
    },
    changeSession: (value: string | null) => {
      token = value;
    },
  };
}

describe("fila analítica finita", () => {
  it("sete esperam 5s e oito disparam sem esperar", async () => {
    const first = harness();
    for (let i = 0; i < 7; i++) first.reporter.record(event);
    await vi.advanceTimersByTimeAsync(4999);
    expect(first.batches).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(first.batches[0]?.events).toHaveLength(7);
    const second = harness();
    for (let i = 0; i < 8; i++) second.reporter.record(event);
    expect(second.batches[0]?.events).toHaveLength(8);
  });
  it("limita 32 pendentes, descarta o mais antigo e tem um envio em voo", async () => {
    const h = harness(true);
    for (let i = 0; i < 8; i++) h.reporter.record(event);
    for (let i = 1; i <= 33; i++) h.reporter.record({ ...event, duration_ms: i });
    expect(h.send).toHaveBeenCalledTimes(1);
    h.finish();
    await Promise.resolve();
    expect(h.send).toHaveBeenCalledTimes(2);
    expect(h.batches[1]?.events.map((item) => item.duration_ms)).toEqual([2, 3, 4, 5, 6, 7, 8, 9]);
  });
  it("aborta aos 2s e não reinsere nem repete lote perdido", async () => {
    const h = harness(true);
    h.reporter.record(event);
    h.reporter.flush();
    await vi.advanceTimersByTimeAsync(1999);
    expect(h.signals[0]?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(h.signals[0]?.aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(h.send).toHaveBeenCalledTimes(1);
  });
  it("rejeição assíncrona ou erro síncrono nunca escapam nem geram retry", async () => {
    for (const send of [
      () => Promise.reject(new Error("CANARY")),
      () => {
        throw new Error("CANARY");
      },
    ]) {
      const reporter = createClientTelemetry({
        transport: { send },
        monotonicNow: Date.now,
        sessionKey: () => "a",
      });
      reporters.push(reporter);
      expect(() => {
        reporter.record(event);
        reporter.flush();
      }).not.toThrow();
      await vi.advanceTimersByTimeAsync(10_000);
    }
  });
  it("troca de cookie invalida fila, callback antigo e pedido em voo", () => {
    const h = harness(true);
    h.reporter.record(event);
    h.reporter.flush();
    h.reporter.record(event);
    h.changeSession("session-B");
    h.reporter.record(event);
    h.reporter.flush();
    expect(h.signals[0]?.aborted).toBe(true);
    expect(h.send).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });
  it("hidden antecipa flush sem inventar evento nem repetir ao voltar", async () => {
    const h = harness();
    h.reporter.record(event);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    await Promise.resolve();
    expect(h.send).toHaveBeenCalledTimes(1);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(h.send).toHaveBeenCalledTimes(1);
  });
  it("dispose perde a fila e observação inválida não viaja", async () => {
    const h = harness();
    h.reporter.record(event);
    h.reporter.dispose();
    await vi.advanceTimersByTimeAsync(5000);
    expect(h.send).not.toHaveBeenCalled();
    const next = harness();
    next.reporter.record({ ...event, duration_ms: -1 });
    next.reporter.flush();
    expect(next.send).not.toHaveBeenCalled();
  });
  it("lote completo com referências e códigos máximos cabe nos 4096 bytes", () => {
    const h = harness();
    for (let i = 0; i < 8; i++)
      h.reporter.record({
        stage: "processing",
        outcome: "technical_failure",
        failure_kind: "unexpected_response",
        duration_ms: 86_400_000,
        observation: "partial",
        error_code: "PDF_UNSUPPORTED_FEATURE",
        request_id: "00000000-0000-4000-8000-000000000001",
        run_id: "00000000-0000-4000-8000-000000000002",
      });
    expect(h.batches[0]?.events).toHaveLength(8);
    expect(new TextEncoder().encode(JSON.stringify(h.batches[0])).length).toBeLessThanOrEqual(4096);
  });
});
