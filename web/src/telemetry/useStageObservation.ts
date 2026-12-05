import { useEffect, useRef } from "react";

import type { ClientTelemetry } from "./reporter";
import type { ClientStage } from "./contract";
import type { ClassifiedOutcome } from "./classification";
import { isTelemetryPlaceholder } from "./TelemetryContext";
import {
  forgetProcessingStart,
  observeStage,
  processingStart,
  type StageObserver,
} from "./observations";

interface StageOptions {
  readonly telemetry: ClientTelemetry;
  readonly stage: ClientStage;
  readonly runId?: string;
  /** URL não comprova ownership; GET válido ou marca de POST confirma a referência. */
  readonly runConfirmed?: boolean;
  readonly marker?: unknown;
  readonly requestId?: string | null | undefined;
  readonly result: ClassifiedOutcome | null;
  readonly error: unknown;
  readonly complete?: boolean;
  /** Só uma resposta válida encerra episódio; refetch pending pode limpar error sem sucesso. */
  readonly recovered?: boolean;
}

/** Efeitos rodam após commit. Cleanup simulado do Strict Mode não fecha uma observação real. */
export function useStageObservation(options: StageOptions): void {
  const observer = useRef<StageObserver | null>(null);
  const identity = useRef<{
    stage: ClientStage;
    runId: string | undefined;
    marker: unknown;
    reporter: ClientTelemetry;
  } | null>(null);
  const lease = useRef<object | null>(null);
  const {
    telemetry,
    stage,
    runId,
    runConfirmed = true,
    marker,
    requestId,
    result,
    error,
    complete = false,
    recovered = false,
  } = options;
  useEffect(() => {
    const active = {};
    lease.current = active;
    const sameIdentity =
      identity.current?.stage === stage &&
      identity.current.runId === runId &&
      identity.current.marker === marker;
    // Estado/callback do segmento A não vira relato de B. Novo mount/identidade abre outro.
    if (
      sameIdentity &&
      identity.current !== null &&
      identity.current.reporter !== telemetry &&
      !isTelemetryPlaceholder(identity.current.reporter)
    ) {
      observer.current?.end();
      observer.current = null;
      return;
    }
    if (
      observer.current?.reporter !== telemetry ||
      identity.current?.stage !== stage ||
      identity.current.runId !== runId ||
      identity.current.marker !== marker
    ) {
      observer.current?.end();
      identity.current = { stage, runId, marker, reporter: telemetry };
      const mark = runId === undefined ? null : processingStart(marker, telemetry, runId);
      observer.current = observeStage({
        telemetry,
        stage,
        complete,
        ...(runId === undefined || (!runConfirmed && mark === null) ? {} : { runId }),
        ...(mark === null
          ? {}
          : { startedAt: mark.startedAt, requestId: mark.requestId, complete: true }),
        onFinish: () => {
          forgetProcessingStart(marker);
        },
      });
    }
    const current = observer.current;
    return () => {
      queueMicrotask(() => {
        if (lease.current === active) {
          current.end();
          observer.current = null;
        }
      });
    };
  }, [telemetry, stage, runId, runConfirmed, marker, complete]);
  useEffect(() => {
    const current = observer.current;
    if (current === null) return;
    if (runConfirmed) current.runId = runId;
    if (requestId !== undefined) current.requestId = requestId;
    if (error !== null && error !== undefined) current.failEpisode(error);
    else {
      if (recovered) current.recover();
      if (result !== null) current.finish(result);
    }
  }, [telemetry, runId, runConfirmed, requestId, result, error, recovered]);
}
