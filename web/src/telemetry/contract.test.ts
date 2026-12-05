import { describe, expect, expectTypeOf, it } from "vitest";
import type { z } from "zod";

import {
  clientTelemetryBatchSchema,
  clientTelemetryEventSchema,
  type CLIENT_ERROR_CODES,
  type ClientTelemetryBatch,
  type ClientTelemetryEvent,
  type ClientErrorCode,
} from "./contract";

const event: ClientTelemetryEvent = {
  stage: "upload",
  outcome: "success",
  duration_ms: 12,
  observation: "complete",
};

describe("contrato fechado da telemetria", () => {
  it("espelha os tipos gerados e o catálogo de erro", () => {
    expectTypeOf<
      z.infer<typeof clientTelemetryEventSchema>
    >().toEqualTypeOf<ClientTelemetryEvent>();
    expectTypeOf<
      z.infer<typeof clientTelemetryBatchSchema>
    >().toEqualTypeOf<ClientTelemetryBatch>();
    expectTypeOf<(typeof CLIENT_ERROR_CODES)[number]>().toEqualTypeOf<ClientErrorCode>();
  });
  it("aceita lote fechado de até oito eventos", () => {
    expect(
      clientTelemetryBatchSchema.safeParse({
        version: 1,
        events: Array.from({ length: 8 }, () => event),
      }).success,
    ).toBe(true);
    expect(clientTelemetryBatchSchema.safeParse({ version: 1, events: [] }).success).toBe(false);
    expect(
      clientTelemetryBatchSchema.safeParse({
        version: 1,
        events: Array.from({ length: 9 }, () => event),
      }).success,
    ).toBe(false);
  });
  it.each([
    { ...event, duration_ms: true },
    { ...event, duration_ms: -1 },
    { ...event, duration_ms: 1.5 },
    { ...event, duration_ms: 86_400_001 },
    { ...event, duration_ms: Infinity },
    { ...event, "error.message": "CANARY" },
    { ...event, main: true },
    { ...event, error_code: "CANARY" },
    { ...event, request_id: "CANARY" },
    { ...event, outcome: "technical_failure" },
    { ...event, failure_kind: "network" },
    { ...event, outcome: "observation_ended", observation: "complete" },
    { ...event, outcome: "observation_ended", observation: "partial", error_code: "UNKNOWN" },
    {
      ...event,
      stage: "result",
      outcome: "download_started",
      observation: "partial",
      duration_ms: 1,
    },
  ])("recusa campos inválidos ou inconsistentes", (raw) => {
    expect(clientTelemetryEventSchema.safeParse(raw).success).toBe(false);
  });
  it("aceita fim parcial sem erro e download somente como início", () => {
    expect(
      clientTelemetryEventSchema.safeParse({
        ...event,
        outcome: "observation_ended",
        observation: "partial",
      }).success,
    ).toBe(true);
    expect(
      clientTelemetryEventSchema.safeParse({
        ...event,
        stage: "result",
        outcome: "download_started",
        observation: "partial",
        duration_ms: 0,
      }).success,
    ).toBe(true);
    expect(clientTelemetryBatchSchema.safeParse({ version: true, events: [event] }).success).toBe(
      false,
    );
    expect(
      clientTelemetryBatchSchema.safeParse({ version: 1, events: [event], name: "CANARY" }).success,
    ).toBe(false);
  });
});
