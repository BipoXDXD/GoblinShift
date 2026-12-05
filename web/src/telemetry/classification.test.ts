import { describe, expect, it } from "vitest";

import { ApiError } from "../api/response";
import {
  classifyClientFailure,
  classifyRunResult,
  classifyResultAvailability,
} from "./classification";

describe("desfechos observados são fechados", () => {
  it.each(["network", "timeout"] as const)("distingue %s sem copiar a exceção", (kind) => {
    expect(classifyClientFailure(new ApiError({ kind }))).toEqual({
      outcome: "technical_failure",
      failure_kind: kind,
    });
  });
  it("HTTP 200 inválido é falha técnica e erro desconhecido perde mensagem/código", () => {
    expect(
      classifyClientFailure(
        new ApiError({ kind: "unexpected-response", status: 200, retryAfterMs: null }),
      ),
    ).toEqual({ outcome: "technical_failure", failure_kind: "unexpected_response" });
    const result = classifyClientFailure(new Error("CANARY filename actor parameters"));
    expect(result).toEqual({
      outcome: "technical_failure",
      failure_kind: "internal",
      error_code: "UNKNOWN",
    });
    expect(JSON.stringify(result)).not.toContain("CANARY");
  });
  it.each([401, 403, 409, 429, 503])("HTTP %i distingue recusa de infraestrutura", (status) => {
    const failure = new ApiError({
      kind: "problem",
      status,
      retryAfterMs: null,
      problem: {
        type: "CANARY",
        title: "CANARY",
        status,
        detail: "CANARY",
        instance: "/CANARY",
        request_id: "CANARY",
        code: status >= 500 ? "SERVICE_UNAVAILABLE" : "RATE_LIMITED",
      },
    });
    const result = classifyClientFailure(failure);
    expect(result.outcome).toBe(status >= 500 ? "technical_failure" : "rejected");
    expect(JSON.stringify(result)).not.toContain("CANARY");
  });
  it.each([
    ["succeeded", null, "success", undefined],
    ["succeeded_with_warnings", null, "success", undefined],
    ["canceled", "CANCELED", "canceled", undefined],
    ["failed", "NO_VALID_OUTPUTS", "rejected", undefined],
    ["failed", "PDF_PAGE_NOT_FOUND", "rejected", undefined],
    ["failed", "RESOURCE_LIMIT_EXCEEDED", "rejected", undefined],
    ["failed", "DEADLINE_EXCEEDED", "technical_failure", "timeout"],
    ["failed", "QUEUE_EXPIRED", "technical_failure", "timeout"],
    ["failed", "INFRA_POISON", "technical_failure", "internal"],
    ["failed", "EXECUTOR_UNAVAILABLE", "technical_failure", "internal"],
    ["failed", "INPUT_TAMPERED", "technical_failure", "internal"],
    ["failed", "CANARY", "technical_failure", "internal"],
  ])("estado %s/código %s preserva o desfecho", (status, code, outcome, kind) => {
    const result = classifyRunResult({ status, error: code === null ? null : { code } });
    expect(result?.outcome).toBe(outcome);
    expect(result?.failure_kind).toBe(kind);
    expect(JSON.stringify(result)).not.toContain("CANARY");
  });
  it("estado não terminal não inventa conclusão", () => {
    expect(classifyRunResult({ status: "running", error: null })).toBeNull();
    expect(
      classifyRunResult({ status: "failed", error: { code: "SERVICE_UNAVAILABLE" } })?.error_code,
    ).toBe("UNKNOWN");
  });
  it("distingue ainda não publicado de disponível, vazio ou vencido", () => {
    expect(classifyResultAvailability({ published: false, artifacts: [] })).toBeNull();
    expect(classifyResultAvailability({ published: true, artifacts: [] })).toEqual({
      outcome: "success",
    });
    expect(
      classifyResultAvailability({
        published: true,
        artifacts: [{ role: "output", availability: "available" }],
      }),
    ).toEqual({ outcome: "success" });
    for (const availability of ["expired", "deleted", "missing"]) {
      expect(
        classifyResultAvailability({
          published: true,
          artifacts: [
            { role: "output", availability },
            { role: "preview", availability: "available" },
          ],
        }),
      ).toEqual({ outcome: "rejected", error_code: "GONE" });
    }
  });
});
