import { ApiError } from "../api/response";
import { classifyClientFailure, type ClassifiedOutcome } from "./classification";
import { MAX_OBSERVATION_MS, type ClientStage, type ClientTelemetryEvent } from "./contract";
import type { ClientTelemetry } from "./reporter";

export type StageResult = Omit<ClientTelemetryEvent, "stage" | "duration_ms">;

export interface StageClock {
  finish(result: StageResult): ClientTelemetryEvent | null;
}

/** Relógio puro: o resultado só é entregue quando o consumidor confirma seu estado na UI. */
export function startStage(
  stage: ClientStage,
  monotonicNow: () => number,
  started = monotonicNow(),
): StageClock {
  let finished = false;
  return {
    finish(result) {
      if (finished) return null;
      finished = true;
      const elapsed = Math.max(0, Math.floor(monotonicNow() - started));
      return elapsed >= MAX_OBSERVATION_MS
        ? {
            stage,
            outcome: "observation_ended",
            observation: "partial",
            duration_ms: MAX_OBSERVATION_MS,
            ...(result.run_id === undefined ? {} : { run_id: result.run_id }),
          }
        : { ...result, stage, duration_ms: elapsed };
    },
  };
}

export function recordObservation(
  telemetry: ClientTelemetry,
  event: ClientTelemetryEvent | null,
): void {
  if (event === null) return;
  try {
    telemetry.record(event);
  } catch {
    /* Observação não interfere na operação. */
  }
}

export interface StageObserver {
  readonly reporter: ClientTelemetry;
  readonly startedAt: number;
  requestId: string | null;
  runId: string | undefined;
  finish(result: ClassifiedOutcome): void;
  failEpisode(error: unknown): void;
  fail(error: unknown): void;
  recover(): void;
  end(): void;
  detach(): void;
}

interface ObserverOptions {
  readonly telemetry: ClientTelemetry;
  readonly stage: ClientStage;
  readonly runId?: string;
  readonly startedAt?: number;
  readonly complete?: boolean;
  readonly requestId?: string | null;
  readonly onFinish?: () => void;
}

/** Criado em interação/efeito, nunca durante renderização. Todo callback captura esta geração. */
export function observeStage(options: ObserverOptions): StageObserver {
  const startedAt = options.startedAt ?? performance.now();
  const clock = startStage(options.stage, () => performance.now(), startedAt);
  let finished = false;
  let failing = false;
  const elapsed = (): number => Math.max(0, Math.floor(performance.now() - startedAt));
  const reference = (): Pick<ClientTelemetryEvent, "run_id"> =>
    observer.runId === undefined ? {} : { run_id: observer.runId };
  const observer: StageObserver = {
    reporter: options.telemetry,
    startedAt,
    requestId: options.requestId ?? null,
    runId: options.runId,
    finish(result) {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      options.onFinish?.();
      const ended = result.outcome === "observation_ended" || elapsed() >= MAX_OBSERVATION_MS;
      recordObservation(
        options.telemetry,
        clock.finish({
          ...(ended ? { outcome: "observation_ended" as const } : result),
          ...reference(),
          observation: !ended && options.complete === true ? "complete" : "partial",
          request_id: observer.requestId,
        }),
      );
    },
    failEpisode(error) {
      if (finished || failing) return;
      if (elapsed() >= MAX_OBSERVATION_MS) {
        observer.end();
        return;
      }
      failing = true;
      if (error instanceof ApiError) observer.requestId = error.requestId;
      recordObservation(options.telemetry, {
        ...classifyClientFailure(error),
        ...reference(),
        stage: options.stage,
        duration_ms: Math.min(MAX_OBSERVATION_MS, elapsed()),
        observation: "partial",
        request_id: observer.requestId,
      });
    },
    recover() {
      failing = false;
    },
    fail(error) {
      if (error instanceof ApiError) observer.requestId = error.requestId;
      observer.finish(classifyClientFailure(error));
    },
    end() {
      observer.finish({ outcome: "observation_ended" });
    },
    detach() {
      finished = true;
      clearTimeout(timer);
    },
  };
  const timer = setTimeout(
    () => {
      observer.end();
    },
    Math.max(0, MAX_OBSERVATION_MS - elapsed()),
  );
  return observer;
}

interface NavigationMark {
  readonly reporter: ClientTelemetry;
  readonly runId: string;
  readonly startedAt: number;
  readonly requestId: string | null;
}
const marks = new Map<string, NavigationMark>();

/** history.state recebe apenas um nonce. Tempo, sessão e documento ficam neste módulo volátil. */
export function rememberProcessingStart(mark: NavigationMark): string {
  for (const [key, value] of marks) {
    if (performance.now() - value.startedAt >= MAX_OBSERVATION_MS) marks.delete(key);
  }
  while (marks.size >= 32) {
    const key = marks.keys().next().value;
    if (key !== undefined) marks.delete(key);
  }
  const key = crypto.randomUUID();
  marks.set(key, mark);
  return key;
}

export function processingStart(
  key: unknown,
  reporter: ClientTelemetry,
  runId: string,
): NavigationMark | null {
  if (typeof key !== "string") return null;
  const mark = marks.get(key);
  const age = mark === undefined ? -1 : performance.now() - mark.startedAt;
  return mark?.reporter === reporter && mark.runId === runId && age >= 0 && age < MAX_OBSERVATION_MS
    ? mark
    : null;
}

export function forgetProcessingStart(key: unknown): void {
  if (typeof key === "string") marks.delete(key);
}
