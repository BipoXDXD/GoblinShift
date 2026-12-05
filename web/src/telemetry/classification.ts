import { z } from "zod";

import { ApiError } from "../api/response";
import {
  CLIENT_ERROR_CODES,
  RUN_ERROR_CODES,
  type ClientOutcome,
  type ClientTelemetryEvent,
  type ClientErrorCode,
} from "./contract";

export type ClassifiedOutcome = Pick<ClientTelemetryEvent, "failure_kind" | "error_code"> & {
  outcome: ClientOutcome;
};

const errorCodeSchema = z.enum(CLIENT_ERROR_CODES);
const runCodes: ReadonlySet<string> = new Set(RUN_ERROR_CODES);
const domainRunCodes: ReadonlySet<string> = new Set([
  "NO_VALID_OUTPUTS",
  "OUTPUT_LIMIT_EXCEEDED",
  "REPORT_LIMIT_EXCEEDED",
  "RESOURCE_LIMIT_EXCEEDED",
  "INPUT_LIMIT_EXCEEDED",
  "PDF_INVALID",
  "PDF_UNSUPPORTED_FEATURE",
  "PDF_PAGE_NOT_FOUND",
]);

export function clientErrorCode(code: string): ClientErrorCode {
  // A validação runtime limita a união gerada, sem reter código desconhecido.
  const parsed = errorCodeSchema.safeParse(code);
  return parsed.success ? parsed.data : "UNKNOWN";
}

/** Não lê message, stack, parâmetros, nome de arquivo nem outra propriedade livre. */
export function classifyClientFailure(
  error: unknown,
): ClassifiedOutcome & { outcome: "technical_failure" | "rejected" } {
  if (!(error instanceof ApiError)) {
    return { outcome: "technical_failure", failure_kind: "internal", error_code: "UNKNOWN" };
  }
  switch (error.failure.kind) {
    case "problem":
      return {
        outcome: error.failure.status >= 500 ? "technical_failure" : "rejected",
        ...(error.failure.status >= 500 ? { failure_kind: "api_problem" as const } : {}),
        error_code: clientErrorCode(error.failure.problem.code),
      };
    case "network":
      return { outcome: "technical_failure", failure_kind: "network" };
    case "timeout":
      return { outcome: "technical_failure", failure_kind: "timeout" };
    case "unexpected-response":
      return { outcome: "technical_failure", failure_kind: "unexpected_response" };
  }
}

export function classifyRunResult(run: {
  readonly status: string;
  readonly error: { readonly code: string } | null;
}): ClassifiedOutcome | null {
  if (run.status === "succeeded" || run.status === "succeeded_with_warnings")
    return { outcome: "success" };
  if (run.status === "canceled") return { outcome: "canceled", error_code: "CANCELED" };
  if (run.status !== "failed") return null;
  const rawCode = run.error?.code ?? "UNKNOWN";
  const code = runCodes.has(rawCode) ? clientErrorCode(rawCode) : "UNKNOWN";
  if (domainRunCodes.has(code)) return { outcome: "rejected", error_code: code };
  return {
    outcome: "technical_failure",
    failure_kind: code === "QUEUE_EXPIRED" || code === "DEADLINE_EXCEEDED" ? "timeout" : "internal",
    error_code: code,
  };
}

/** Metadados consultáveis não tornam um artefato vencido disponível para baixar. */
export function classifyResultAvailability(result: {
  readonly published: boolean;
  readonly artifacts: readonly { readonly role: string; readonly availability: string }[];
}): ClassifiedOutcome | null {
  if (!result.published) return null;
  const downloads = result.artifacts.filter((artifact) => artifact.role !== "preview");
  return downloads.length === 0 ||
    downloads.some((artifact) => artifact.availability === "available")
    ? { outcome: "success" }
    : { outcome: "rejected", error_code: "GONE" };
}
