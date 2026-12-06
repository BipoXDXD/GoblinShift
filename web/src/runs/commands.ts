import { z } from "zod";

import type { ApiClient } from "../api/client";
import type { ApiResponse } from "../api/response";
import type { RunCommand } from "../api/types";
import { runSchema } from "./api";

const ACCEPTED = 202;
// Espelha o CHECK `octet_length(file_name) BETWEEN 1 AND 240` (src/goblinshift/files/tables.py) e o
// `has_unsafe_char` do backend (processing/names.py): controle, formato invisível ou surrogate solto.
const MAX_FILE_NAME_BYTES = 240;
const SAFE_NAME = /^[^\p{Cc}\p{Cf}\p{Cs}]*$/u;
const utf8 = new TextEncoder();

const fileNameSchema = z
  .string()
  .min(1)
  .regex(SAFE_NAME)
  .refine((name) => utf8.encode(name).length <= MAX_FILE_NAME_BYTES);

// Espelhos em runtime dos schemas da spec; commands.test.ts trava a igualdade com os tipos gerados.
const acceptedRunSchema = runSchema.extend({
  idempotency_expires_at: z.iso.datetime({ offset: true }),
});

const resultReferenceSchema = z.object({
  artifact_id: z.uuid(),
  logical_name: z.string(),
  role: z.enum(["output", "report", "manifest", "package", "preview", "source_preview"]),
  file_name: fileNameSchema,
  availability: z.enum(["available", "expired", "deleted", "missing"]),
  source_artifact_id: z.uuid().nullable(),
});

const runResultsSchema = z.object({
  published: z.boolean(),
  expires_at: z.iso.datetime({ offset: true }).nullable(),
  artifacts: z.array(resultReferenceSchema),
});

/** O 202 do DELETE chega sem corpo; só o status importa. */
const acceptedSchema = z.unknown();

// `status` é string na spec: o cancelamento devolve o estado real, e enum de saída pode crescer.
const cancelOutcomeSchema = z.object({
  id: z.uuid(),
  status: z.string(),
  error_code: z.string().nullable(),
});

export type AcceptedRun = z.infer<typeof acceptedRunSchema>;
export type CancelOutcome = z.infer<typeof cancelOutcomeSchema>;
export type RunResults = z.infer<typeof runResultsSchema>;
export type ResultReference = RunResults["artifacts"][number];

interface CreateRunRequest {
  readonly command: RunCommand;
  /** Uma por intenção (useIdempotencyKey): retentativa do mesmo comando reusa a chave. */
  readonly idempotencyKey: string;
  readonly signal?: AbortSignal;
  readonly observeAcceptance?: (response: ApiResponse<AcceptedRun>) => void;
}

/** POST /runs: a API deduplica pela chave e devolve a execução aceita (202). */
export async function createRun(
  client: ApiClient,
  { command, idempotencyKey, signal, observeAcceptance }: CreateRunRequest,
): Promise<AcceptedRun> {
  const response = await client.request({
    method: "POST",
    path: "/api/v1/runs",
    body: command,
    idempotencyKey,
    schema: acceptedRunSchema,
    ...(signal === undefined ? {} : { signal }),
  });
  try {
    observeAcceptance?.(response);
  } catch {
    /* Observação não altera aceitação. */
  }
  return response.data;
}

/**
 * POST /runs/{id}/cancel: 202 quando o pedido foi registrado e a execução ainda vai parar; 200
 * quando ela já era terminal, com o estado real. A interface não presume nada: o polling mostra.
 */
export async function cancelRun(
  client: ApiClient,
  runId: string,
): Promise<{ readonly outcome: CancelOutcome; readonly accepted: boolean }> {
  const response = await client.request({
    method: "POST",
    path: `/api/v1/runs/${encodeURIComponent(runId)}/cancel`,
    schema: cancelOutcomeSchema,
  });
  return { outcome: response.data, accepted: response.status === ACCEPTED };
}

/** GET /runs/{id}/results: os artefatos publicados de uma execução terminada. */
export async function getRunResults(
  client: ApiClient,
  runId: string,
  signal?: AbortSignal,
): Promise<RunResults> {
  return (await getRunResultsResponse(client, runId, signal)).data;
}

/** Mantém metadados fora do DTO de resultado, para o consumidor que observa a consulta. */
export function getRunResultsResponse(
  client: ApiClient,
  runId: string,
  signal?: AbortSignal,
): Promise<ApiResponse<RunResults>> {
  return client.request({
    method: "GET",
    path: `/api/v1/runs/${encodeURIComponent(runId)}/results`,
    schema: runResultsSchema,
    ...(signal === undefined ? {} : { signal }),
  });
}

/**
 * DELETE /runs/{id}/artifacts: exclui as saídas de uma execução terminal antes das 48 h (202),
 * sem tocar nos originais. Execução que ainda não terminou responde 409.
 */
export async function deleteRunArtifacts(client: ApiClient, runId: string): Promise<void> {
  await client.request({
    method: "DELETE",
    path: `/api/v1/runs/${encodeURIComponent(runId)}/artifacts`,
    schema: acceptedSchema,
  });
}

/**
 * Rota de download de um artefato. O download é sempre por navegação (`<a href>`), nunca por fetch
 * para um Blob, que traria até 512 MiB à memória (2.2). O `attachment` do servidor decide que é
 * download e o nome; sem o atributo `download` no link, a navegação que falha volta à tela da
 * execução com `?falha=<code>` (64a), em vez de o navegador gravar o problem+json com o nome.
 */
export function artifactDownloadPath(artifactId: string): string {
  return `/api/v1/artifacts/${encodeURIComponent(artifactId)}/download`;
}
