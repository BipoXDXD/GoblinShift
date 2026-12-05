import { act, renderHook } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/response";
import type { ClientTelemetryEvent } from "./contract";
import type { ClassifiedOutcome } from "./classification";
import { observeStage, processingStart, rememberProcessingStart, startStage } from "./observations";
import type { ClientTelemetry } from "./reporter";
import { useStageObservation } from "./useStageObservation";

const RUN = "00000000-0000-4000-8000-000000000001";
const REQUEST = "00000000-0000-4000-8000-000000000002";
let now = 0;
beforeEach(() => {
  now = 0;
  vi.useFakeTimers();
  vi.spyOn(performance, "now").mockImplementation(() => now);
});
afterEach(() => {
  vi.useRealTimers();
});

function recorder() {
  const events: ClientTelemetryEvent[] = [];
  const telemetry: ClientTelemetry = {
    record: (event) => {
      events.push(event);
    },
    flush: () => undefined,
    dispose: () => undefined,
  };
  return { telemetry, events };
}

describe("observação por etapa depois do commit", () => {
  it("resposta aos20ms só vira success depois de UI confirmada aos80ms", () => {
    const h = recorder();
    const initial: { result: ClassifiedOutcome | null } = { result: null };
    const view = renderHook(
      ({ result }: { result: ClassifiedOutcome | null }) => {
        useStageObservation({
          telemetry: h.telemetry,
          stage: "result",
          runId: RUN,
          complete: true,
          result,
          error: null,
          requestId: REQUEST,
        });
      },
      { initialProps: initial },
    );
    now = 20;
    expect(h.events).toHaveLength(0);
    now = 80;
    view.rerender({ result: { outcome: "success" } });
    expect(h.events).toEqual([
      {
        stage: "result",
        outcome: "success",
        duration_ms: 80,
        observation: "complete",
        run_id: RUN,
        request_id: REQUEST,
      },
    ]);
    view.rerender({ result: { outcome: "success" } });
    expect(h.events).toHaveLength(1);
  });
  it("Strict Mode não duplica terminal; remount é outro segmento partial", async () => {
    const h = recorder();
    const useObservedStage = () => {
      useStageObservation({
        telemetry: h.telemetry,
        stage: "processing",
        runId: RUN,
        result: { outcome: "success" },
        error: null,
      });
    };
    const view = renderHook(useObservedStage, { wrapper: StrictMode });
    expect(h.events).toHaveLength(1);
    view.unmount();
    await act(async () => {
      await Promise.resolve();
    });
    renderHook(useObservedStage, { wrapper: StrictMode });
    expect(h.events).toHaveLength(2);
    expect(h.events.every((event) => event.observation === "partial")).toBe(true);
  });
  it("início aceito só é completo no mesmo documento/sessão/Run", async () => {
    const h = recorder();
    const marker = rememberProcessingStart({
      reporter: h.telemetry,
      runId: RUN,
      startedAt: 0,
      requestId: REQUEST,
    });
    now = 100;
    expect(processingStart(marker, recorder().telemetry, RUN)).toBeNull();
    expect(processingStart(marker, h.telemetry, REQUEST)).toBeNull();
    renderHook(
      () => {
        useStageObservation({
          telemetry: h.telemetry,
          stage: "processing",
          runId: RUN,
          runConfirmed: false,
          marker,
          result: { outcome: "success" },
          error: null,
        });
      },
      { wrapper: StrictMode },
    );
    expect(h.events).toEqual([
      {
        stage: "processing",
        outcome: "success",
        observation: "complete",
        duration_ms: 100,
        run_id: RUN,
        request_id: REQUEST,
      },
    ]);
    expect(processingStart(marker, h.telemetry, RUN)).toBeNull();
    const stale = rememberProcessingStart({
      reporter: h.telemetry,
      runId: RUN,
      startedAt: 100,
      requestId: null,
    });
    vi.resetModules();
    const newDocument = await import("./observations");
    expect(newDocument.processingStart(stale, h.telemetry, RUN)).toBeNull();
  });
  it("erros seguidos formam episódio; recuperação permite outro, mantendo espera total", () => {
    const h = recorder();
    const error = new ApiError({ kind: "network" });
    const view = renderHook(
      ({ failed, done }: { failed: boolean; done: boolean }) => {
        useStageObservation({
          telemetry: h.telemetry,
          stage: "processing",
          runId: RUN,
          result: done ? { outcome: "success" } : null,
          error: failed ? error : null,
          recovered: !failed,
        });
      },
      { initialProps: { failed: false, done: false } },
    );
    now = 100;
    view.rerender({ failed: true, done: false });
    now = 200;
    view.rerender({ failed: true, done: false });
    expect(h.events).toHaveLength(1);
    now = 300;
    view.rerender({ failed: false, done: false });
    now = 400;
    view.rerender({ failed: true, done: false });
    expect(h.events).toHaveLength(2);
    now = 500;
    view.rerender({ failed: false, done: true });
    expect(h.events[2]).toMatchObject({
      outcome: "success",
      duration_ms: 500,
      observation: "partial",
    });
  });
  it("refetch pending sem dado não finge recuperação nem duplica erro contínuo", () => {
    const h = recorder();
    const view = renderHook(
      ({ error, recovered }: { error: ApiError | null; recovered: boolean }) => {
        useStageObservation({
          telemetry: h.telemetry,
          stage: "processing",
          result: null,
          error,
          recovered,
        });
      },
      { initialProps: { error: null as ApiError | null, recovered: false } },
    );
    now = 100;
    view.rerender({ error: new ApiError({ kind: "network" }), recovered: false });
    view.rerender({ error: null, recovered: false });
    now = 200;
    view.rerender({ error: new ApiError({ kind: "network" }), recovered: false });
    expect(h.events).toHaveLength(1);
    view.rerender({ error: null, recovered: true });
    now = 300;
    view.rerender({ error: new ApiError({ kind: "network" }), recovered: false });
    expect(h.events).toHaveLength(2);
  });
  it("referência só é enviada após confirmação, sem reiniciar relógio ou episódio", () => {
    const h = recorder();
    const view = renderHook(
      ({
        confirmed,
        error,
        done,
      }: {
        confirmed: boolean;
        error: ApiError | null;
        done: boolean;
      }) => {
        useStageObservation({
          telemetry: h.telemetry,
          stage: "processing",
          runId: RUN,
          runConfirmed: confirmed,
          result: done ? { outcome: "success" } : null,
          error,
          recovered: confirmed,
        });
      },
      { initialProps: { confirmed: false, error: null as ApiError | null, done: false } },
    );
    now = 100;
    view.rerender({
      confirmed: false,
      error: new ApiError({ kind: "network" }, REQUEST),
      done: false,
    });
    expect(h.events[0]).toMatchObject({ duration_ms: 100, request_id: REQUEST });
    expect(h.events[0]).not.toHaveProperty("run_id");
    view.rerender({ confirmed: false, error: null, done: false });
    now = 200;
    view.rerender({ confirmed: false, error: new ApiError({ kind: "network" }), done: false });
    expect(h.events).toHaveLength(1);
    now = 500;
    view.rerender({ confirmed: true, error: null, done: true });
    expect(h.events[1]).toMatchObject({
      outcome: "success",
      run_id: RUN,
      observation: "partial",
      duration_ms: 500,
    });
    expect(h.events).toHaveLength(2);
  });
  it("cleanup não prova cancelamento e callbacks depois dele não criam sucesso", async () => {
    const h = recorder();
    const view = renderHook(() => {
      useStageObservation({
        telemetry: h.telemetry,
        stage: "processing",
        result: null,
        error: null,
      });
    });
    now = 90;
    view.unmount();
    await act(async () => {
      await Promise.resolve();
    });
    expect(h.events).toEqual([
      {
        stage: "processing",
        outcome: "observation_ended",
        duration_ms: 90,
        observation: "partial",
        request_id: null,
      },
    ]);
  });
  it("troca de sessão não reatribui cache/callback antigo; nova identidade abre segmento B", () => {
    const a = recorder();
    const b = recorder();
    const view = renderHook(
      ({
        telemetry,
        runId,
        done,
      }: {
        telemetry: ClientTelemetry;
        runId: string;
        done: boolean;
      }) => {
        useStageObservation({
          telemetry,
          stage: "processing",
          runId,
          result: done ? { outcome: "success" } : null,
          error: done ? null : new ApiError({ kind: "network" }),
        });
      },
      { initialProps: { telemetry: a.telemetry, runId: RUN, done: false } },
    );
    expect(a.events[0]?.outcome).toBe("technical_failure");
    view.rerender({ telemetry: b.telemetry, runId: RUN, done: false });
    now = 100;
    view.rerender({ telemetry: b.telemetry, runId: RUN, done: true });
    expect(b.events).toHaveLength(0);
    view.rerender({ telemetry: b.telemetry, runId: REQUEST, done: true });
    expect(b.events).toHaveLength(1);
    expect(b.events[0]).toMatchObject({
      run_id: REQUEST,
      outcome: "success",
      observation: "partial",
    });
  });
  it("suspensão de25h termina partial no teto, nunca success truncado", async () => {
    const h = recorder();
    const view = renderHook(
      ({ done }: { done: boolean }) => {
        useStageObservation({
          telemetry: h.telemetry,
          stage: "processing",
          complete: true,
          result: done ? { outcome: "success" } : null,
          error: null,
        });
      },
      { initialProps: { done: false } },
    );
    now = 25 * 60 * 60 * 1000;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(86_400_000);
    });
    view.rerender({ done: true });
    expect(h.events).toEqual([
      {
        stage: "processing",
        outcome: "observation_ended",
        duration_ms: 86_400_000,
        observation: "partial",
      },
    ]);
  });
  it("cancelamento observado é diferente de encerramento de medição e relógio é monotônico", () => {
    const h = recorder();
    const stage = observeStage({ telemetry: h.telemetry, stage: "upload", complete: true });
    now = 55;
    stage.finish({ outcome: "canceled" });
    stage.finish({ outcome: "success" });
    expect(h.events).toEqual([
      {
        stage: "upload",
        outcome: "canceled",
        observation: "complete",
        duration_ms: 55,
        request_id: null,
      },
    ]);
    const clock = startStage("result", () => now);
    now = 75;
    expect(clock.finish({ outcome: "success", observation: "complete" })?.duration_ms).toBe(20);
    expect(clock.finish({ outcome: "success", observation: "complete" })).toBeNull();
  });
});
