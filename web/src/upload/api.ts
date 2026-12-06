import { z } from "zod";

import type { ApiClient } from "../api/client";
import { ApiError } from "../api/response";

// Espelhos em runtime dos schemas da spec; api.test.ts trava a igualdade com os tipos gerados.
const UPLOAD_STATES = ["created", "receiving", "ready", "failed"] as const;

const contentInstructionsSchema = z.object({
  method: z.literal("PUT"),
  url: z.string(),
  headers: z.record(z.string(), z.string()),
});

const createdUploadSchema = z.object({
  id: z.uuid(),
  name: z.string(),
  size: z.number().int(),
  state: z.enum(UPLOAD_STATES),
  expires_at: z.iso.datetime({ offset: true }),
  content: contentInstructionsSchema,
});

const createdUploadsSchema = z.object({ items: z.array(createdUploadSchema) });

export const receivedContentSchema = z.object({
  id: z.uuid(),
  state: z.enum(UPLOAD_STATES),
  size: z.number().int(),
  sha256: z.string(),
});

const AVAILABILITY_STATES = ["available", "expired", "deleted", "missing"] as const;

export const uploadDetailsSchema = z.object({
  id: z.uuid(),
  name: z.string().nullable(),
  size: z.number().int(),
  state: z.enum(UPLOAD_STATES),
  availability: z.enum(AVAILABILITY_STATES),
  sha256: z.string().nullable(),
  created_at: z.iso.datetime({ offset: true }),
  ready_at: z.iso.datetime({ offset: true }).nullable(),
  expires_at: z.iso.datetime({ offset: true }),
});

export type ContentInstructions = z.infer<typeof contentInstructionsSchema>;
export type CreatedUpload = z.infer<typeof createdUploadSchema>;
export type ReceivedContent = z.infer<typeof receivedContentSchema>;
export type UploadDetails = z.infer<typeof uploadDetailsSchema>;

export interface UploadItem {
  readonly name: string;
  readonly size: number;
}

/** Cria as intenções de upload, uma por arquivo, na mesma ordem (POST /uploads). */
export async function createUploads(
  client: ApiClient,
  items: readonly UploadItem[],
  signal?: AbortSignal,
): Promise<readonly CreatedUpload[]> {
  const response = await client.request({
    method: "POST",
    path: "/api/v1/uploads",
    body: { items: items.map(({ name, size }) => ({ name, size })) },
    schema: createdUploadsSchema,
    ...(signal === undefined ? {} : { signal }),
  });
  return response.data.items;
}

/** O 202 do DELETE chega sem corpo; só o status importa. */
const acceptedSchema = z.unknown();
/** Inexistente, de outra conta (404) ou já removido (410): o estado final pedido já vale. */
const ALREADY_GONE: ReadonlySet<number> = new Set([404, 410]);

/**
 * DELETE /uploads/{id}: a API bloqueia novos usos na hora e apaga quando nada mais o usa. Upload que
 * já não existe conta como excluído; outras falhas chegam a quem chamou.
 */
export async function deleteUpload(
  client: ApiClient,
  uploadId: string,
  signal?: AbortSignal,
): Promise<void> {
  try {
    await client.request({
      method: "DELETE",
      path: `/api/v1/uploads/${encodeURIComponent(uploadId)}`,
      schema: acceptedSchema,
      ...(signal === undefined ? {} : { signal }),
    });
  } catch (error: unknown) {
    if (!isAlreadyGone(error)) {
      throw error;
    }
  }
}

/** Reutiliza um artefato OUTPUT como novo upload pronto, sem copiar bytes (POST /artifacts/{id}/reuse). */
export async function reuseArtifact(
  client: ApiClient,
  artifactId: string,
  options?: {
    readonly filename?: string;
    readonly idempotencyKey?: string;
    readonly signal?: AbortSignal;
  },
): Promise<UploadDetails> {
  const response = await client.request({
    method: "POST",
    path: `/api/v1/artifacts/${encodeURIComponent(artifactId)}/reuse`,
    body: options?.filename === undefined ? {} : { filename: options.filename },
    ...(options?.idempotencyKey === undefined ? {} : { idempotencyKey: options.idempotencyKey }),
    schema: uploadDetailsSchema,
    ...(options?.signal === undefined ? {} : { signal: options.signal }),
  });
  return response.data;
}

/** Consulta metadados de um upload já existente (GET /uploads/{id}). */
export async function getUpload(
  client: ApiClient,
  uploadId: string,
  signal?: AbortSignal,
): Promise<UploadDetails> {
  const response = await client.request({
    method: "GET",
    path: `/api/v1/uploads/${encodeURIComponent(uploadId)}`,
    schema: uploadDetailsSchema,
    ...(signal === undefined ? {} : { signal }),
  });
  return response.data;
}

function isAlreadyGone(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.failure.kind === "problem" &&
    ALREADY_GONE.has(error.failure.status)
  );
}
