import { z } from "zod";

import type { ApiClient } from "../api/client";
import { TEXT } from "../text";

export const WEBHOOK_EVENTS = ["run.succeeded", "run.failed", "run.canceled"] as const;
export type WebhookEvent = (typeof WEBHOOK_EVENTS)[number];

export const WEBHOOK_DELIVERY_STATUSES = ["pending", "delivered", "failed", "canceled"] as const;
export type WebhookDeliveryStatus = (typeof WEBHOOK_DELIVERY_STATUSES)[number];

export const WEBHOOK_URL_LIMITS = { min: 10, max: 512 } as const;
export const WEBHOOK_MAX_ATTEMPTS = 5;

const instant = z.iso.datetime({ offset: true });

const webhookDeliverySummarySchema = z.object({
  id: z.uuid(),
  event_type: z.string(),
  status: z.enum(WEBHOOK_DELIVERY_STATUSES),
  attempt_count: z.number().int(),
  http_status: z.number().int().nullable(),
  error_code: z.string().nullable(),
  latency_ms: z.number().int().nullable(),
  run_id: z.uuid().nullable(),
  created_at: instant,
  delivered_at: instant.nullable(),
});

const webhookEndpointSummarySchema = z.object({
  id: z.uuid(),
  url: z.string(),
  events: z.array(z.enum(WEBHOOK_EVENTS)),
  enabled: z.boolean(),
  secret_prefix: z.string(),
  created_at: instant,
  last_delivery: webhookDeliverySummarySchema.nullable(),
});

const createdWebhookSchema = webhookEndpointSummarySchema.extend({
  signing_secret: z.string(),
});

const rotatedWebhookSecretSchema = z.object({
  id: z.uuid(),
  secret_prefix: z.string(),
  signing_secret: z.string(),
});

const webhookListSchema = z.object({
  data: z.array(webhookEndpointSummarySchema),
});

const webhookDeliveryListSchema = z.object({
  data: z.array(webhookDeliverySummarySchema),
});

const noContentSchema = z.unknown();

export type WebhookDeliverySummary = z.infer<typeof webhookDeliverySummarySchema>;
export type WebhookEndpointSummary = z.infer<typeof webhookEndpointSummarySchema>;
export type CreatedWebhook = z.infer<typeof createdWebhookSchema>;
export type RotatedWebhookSecret = z.infer<typeof rotatedWebhookSecretSchema>;

export interface CreateWebhookCommand {
  readonly url: string;
  readonly events: readonly WebhookEvent[];
}

export interface UpdateWebhookCommand {
  readonly enabled?: boolean;
  readonly events?: readonly WebhookEvent[];
}

export const WEBHOOKS_QUERY_KEY = ["webhooks"] as const;

export function webhookDeliveriesQueryKey(
  webhookId: string,
): readonly ["webhooks", string, "deliveries"] {
  return ["webhooks", webhookId, "deliveries"] as const;
}

function withSignal(signal: AbortSignal | undefined): { signal?: AbortSignal } {
  return signal === undefined ? {} : { signal };
}

/** GET /api/v1/webhooks: endpoints de webhook da conta. */
export async function listWebhooks(
  client: ApiClient,
  signal?: AbortSignal,
): Promise<WebhookEndpointSummary[]> {
  const response = await client.request({
    method: "GET",
    path: "/api/v1/webhooks",
    schema: webhookListSchema,
    ...withSignal(signal),
  });
  return response.data.data;
}

/** POST /api/v1/webhooks: cria o endpoint e devolve `signing_secret` uma única vez. */
export async function createWebhook(
  client: ApiClient,
  command: CreateWebhookCommand,
  idempotencyKey?: string,
): Promise<CreatedWebhook> {
  const response = await client.request({
    method: "POST",
    path: "/api/v1/webhooks",
    body: command,
    ...(idempotencyKey === undefined ? {} : { idempotencyKey }),
    schema: createdWebhookSchema,
  });
  return response.data;
}

/** PATCH /api/v1/webhooks/{webhook_id}: pausa/reativa ou atualiza eventos. */
export async function updateWebhook(
  client: ApiClient,
  webhookId: string,
  command: UpdateWebhookCommand,
): Promise<WebhookEndpointSummary> {
  const response = await client.request({
    method: "PATCH",
    path: `/api/v1/webhooks/${encodeURIComponent(webhookId)}`,
    body: command,
    schema: webhookEndpointSummarySchema,
  });
  return response.data;
}

/** DELETE /api/v1/webhooks/{webhook_id}: exclui o endpoint (204). */
export async function deleteWebhook(client: ApiClient, webhookId: string): Promise<void> {
  await client.request({
    method: "DELETE",
    path: `/api/v1/webhooks/${encodeURIComponent(webhookId)}`,
    schema: noContentSchema,
  });
}

/** POST /api/v1/webhooks/{webhook_id}/rotate-secret: gera novo `signing_secret` uma única vez. */
export async function rotateWebhookSecret(
  client: ApiClient,
  webhookId: string,
): Promise<RotatedWebhookSecret> {
  const response = await client.request({
    method: "POST",
    path: `/api/v1/webhooks/${encodeURIComponent(webhookId)}/rotate-secret`,
    schema: rotatedWebhookSecretSchema,
  });
  return response.data;
}

/** POST /api/v1/webhooks/{webhook_id}/test: agenda entrega de teste (202). */
export async function testWebhook(
  client: ApiClient,
  webhookId: string,
): Promise<WebhookDeliverySummary> {
  const response = await client.request({
    method: "POST",
    path: `/api/v1/webhooks/${encodeURIComponent(webhookId)}/test`,
    schema: webhookDeliverySummarySchema,
  });
  return response.data;
}

/** GET /api/v1/webhooks/{webhook_id}/deliveries: últimas entregas do endpoint. */
export async function listWebhookDeliveries(
  client: ApiClient,
  webhookId: string,
  signal?: AbortSignal,
): Promise<WebhookDeliverySummary[]> {
  const response = await client.request({
    method: "GET",
    path: `/api/v1/webhooks/${encodeURIComponent(webhookId)}/deliveries`,
    schema: webhookDeliveryListSchema,
    ...withSignal(signal),
  });
  return response.data.data;
}

export interface NewWebhookDraft {
  readonly url: string;
  readonly events: ReadonlySet<WebhookEvent>;
}

export interface NewWebhookErrors {
  readonly url: string | null;
  readonly events: string | null;
}

export type ParsedNewWebhook =
  | { readonly ok: true; readonly command: CreateWebhookCommand }
  | { readonly ok: false; readonly errors: NewWebhookErrors };

const BLOCKED_HOST_SUFFIXES = [".localhost", ".local", ".internal", ".arpa", ".localdomain"];
const IPV4_OR_LEGACY_LITERAL = /^(?:\d+(?:\.\d+){0,3}|0x[0-9a-f]+(?:\.[0-9a-fx]+)*)$/i;

function hasDisallowedUrlChar(value: string): boolean {
  for (const ch of value) {
    const code = ch.charCodeAt(0);
    if (code < 32 || code === 127 || /\s/.test(ch)) {
      return true;
    }
  }
  return false;
}

/** Validação client-side espelhando a política anti-SSRF da ADR 076 (o servidor valida de novo). */
export function validateWebhookUrlInput(rawUrl: string): string | null {
  const T = TEXT.account.webhooks.errors;
  const trimmed = rawUrl.trim();
  if (trimmed === "") {
    return T.urlRequired;
  }
  if (trimmed.length < WEBHOOK_URL_LIMITS.min || trimmed.length > WEBHOOK_URL_LIMITS.max) {
    return T.urlLength(WEBHOOK_URL_LIMITS.min, WEBHOOK_URL_LIMITS.max);
  }
  if (hasDisallowedUrlChar(trimmed)) {
    return T.urlInvalid;
  }
  if (trimmed.includes("#")) {
    return T.urlNoFragment;
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return T.urlInvalid;
  }
  if (parsed.protocol !== "https:") {
    return T.urlHttpsRequired;
  }
  if (parsed.username !== "" || parsed.password !== "") {
    return T.urlNoUserinfo;
  }
  if (parsed.port !== "" && parsed.port !== "443") {
    return T.urlPort443;
  }
  const host = parsed.hostname.replace(/\.+$/, "").toLowerCase();
  if (host === "" || host.startsWith("[") || IPV4_OR_LEGACY_LITERAL.test(host)) {
    return T.urlNoIpLiteral;
  }
  if (host === "localhost" || BLOCKED_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix))) {
    return T.urlNoInternalHost;
  }
  if (!host.includes(".") || host.split(".").some((label) => label === "")) {
    return T.urlPublicDomain;
  }
  return null;
}

/** Rascunho → comando de criação do webhook, ou erros por campo. */
export function parseNewWebhook(
  draft: NewWebhookDraft,
  eventOrder: readonly WebhookEvent[] = WEBHOOK_EVENTS,
): ParsedNewWebhook {
  const events = eventOrder.filter((event) => draft.events.has(event));
  const errors: NewWebhookErrors = {
    url: validateWebhookUrlInput(draft.url),
    events: events.length === 0 ? TEXT.account.webhooks.errors.eventsRequired : null,
  };
  if (errors.url !== null || errors.events !== null) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    command: {
      url: draft.url.trim(),
      events,
    },
  };
}

const NEW_WEBHOOK_PARAM = "novo_webhook";
const WEBHOOK_URL_PARAM = "webhook_url";
const WEBHOOK_EVENT_PARAM = "webhook_evento";

export interface NewWebhookChoices {
  readonly url: string;
  readonly events: readonly WebhookEvent[];
}

/**
 * Preserva escolhas não secretas (URL + eventos) na URL ao atravessar `REAUTH_REQUIRED`.
 * Segredos nunca entram em URL ou storage.
 */
export function newWebhookChoicesToSearch(
  choices: NewWebhookChoices,
  current: URLSearchParams,
): URLSearchParams {
  const next = withoutNewWebhookChoices(current);
  next.set(NEW_WEBHOOK_PARAM, "1");
  next.set(WEBHOOK_URL_PARAM, choices.url.slice(0, WEBHOOK_URL_LIMITS.max));
  const wanted = new Set(choices.events);
  for (const event of WEBHOOK_EVENTS.filter((candidate) => wanted.has(candidate))) {
    next.append(WEBHOOK_EVENT_PARAM, event);
  }
  return next;
}

export function newWebhookChoicesFromSearch(search: URLSearchParams): NewWebhookChoices | null {
  if (search.get(NEW_WEBHOOK_PARAM) !== "1") {
    return null;
  }
  const rawUrl = search.get(WEBHOOK_URL_PARAM) ?? "";
  const url = rawUrl.length <= WEBHOOK_URL_LIMITS.max ? rawUrl : "";
  const wanted = new Set(search.getAll(WEBHOOK_EVENT_PARAM));
  return {
    url,
    events: WEBHOOK_EVENTS.filter((event) => wanted.has(event)),
  };
}

export function withoutNewWebhookChoices(search: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(search);
  next.delete(NEW_WEBHOOK_PARAM);
  next.delete(WEBHOOK_URL_PARAM);
  next.delete(WEBHOOK_EVENT_PARAM);
  return next;
}

/** Devolve um novo conjunto de eventos com `webhookEvent` incluído ou removido. */
export function toggleWebhookEvent(
  current: ReadonlySet<WebhookEvent>,
  webhookEvent: WebhookEvent,
  checked: boolean,
): ReadonlySet<WebhookEvent> {
  const next = new Set(current);
  if (checked) {
    next.add(webhookEvent);
  } else {
    next.delete(webhookEvent);
  }
  return next;
}
