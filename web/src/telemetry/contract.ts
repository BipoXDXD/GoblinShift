import { z } from "zod";

import { PROBLEM_CODES } from "../api/problem";
import type { operations } from "../api/schema";

export type ClientTelemetryBatch =
  operations["reportClientTelemetry"]["requestBody"]["content"]["application/json"];
export type ClientTelemetryEvent = ClientTelemetryBatch["events"][number];
export type ClientStage = ClientTelemetryEvent["stage"];
export type ClientOutcome = ClientTelemetryEvent["outcome"];
export type ClientFailureKind = NonNullable<ClientTelemetryEvent["failure_kind"]>;
export type ClientErrorCode = NonNullable<ClientTelemetryEvent["error_code"]>;

export const MAX_OBSERVATION_MS = 86_400_000;
export const TELEMETRY_PATH = "/api/v1/telemetry/client";
export const MAX_BATCH_BYTES = 4096;
export const MAX_BATCH_EVENTS = 8;

export const RUN_ERROR_CODES = [
  "NO_VALID_OUTPUTS",
  "OUTPUT_LIMIT_EXCEEDED",
  "REPORT_LIMIT_EXCEEDED",
  "RESOURCE_LIMIT_EXCEEDED",
  "INPUT_LIMIT_EXCEEDED",
  "PDF_INVALID",
  "PDF_UNSUPPORTED_FEATURE",
  "PDF_PAGE_NOT_FOUND",
  "EXECUTOR_UNAVAILABLE",
  "QUEUE_EXPIRED",
  "DEADLINE_EXCEEDED",
  "INFRA_POISON",
  "INPUT_TAMPERED",
  "CANCELED",
] as const;
export const CLIENT_ERROR_CODES = [...PROBLEM_CODES, ...RUN_ERROR_CODES, "UNKNOWN"] as const;

export const clientTelemetryEventSchema = z
  .strictObject({
    stage: z.enum(["upload", "processing", "result"]),
    outcome: z.enum([
      "success",
      "rejected",
      "canceled",
      "technical_failure",
      "download_started",
      "observation_ended",
    ]),
    duration_ms: z.number().int().min(0).max(MAX_OBSERVATION_MS),
    observation: z.enum(["complete", "partial"]),
    request_id: z.uuid().nullable().exactOptional(),
    run_id: z.uuid().nullable().exactOptional(),
    failure_kind: z
      .enum(["network", "timeout", "unexpected_response", "api_problem", "internal"])
      .nullable()
      .exactOptional(),
    error_code: z.enum(CLIENT_ERROR_CODES).nullable().exactOptional(),
  })
  .superRefine((event, context) => {
    const invalidFailure =
      (event.outcome === "technical_failure") !==
      (event.failure_kind !== null && event.failure_kind !== undefined);
    const invalidDownload =
      event.outcome === "download_started" &&
      (event.stage !== "result" ||
        event.observation !== "partial" ||
        event.duration_ms !== 0 ||
        (event.error_code !== null && event.error_code !== undefined));
    const invalidEnd =
      event.outcome === "observation_ended" &&
      (event.observation !== "partial" ||
        (event.error_code !== null && event.error_code !== undefined));
    if (invalidFailure || invalidDownload || invalidEnd) {
      context.addIssue({ code: "custom", message: "Observação inconsistente." });
    }
  });

export const clientTelemetryBatchSchema = z.strictObject({
  version: z.literal(1),
  events: z.array(clientTelemetryEventSchema).min(1).max(MAX_BATCH_EVENTS),
});
