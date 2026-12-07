import { describe, expect, expectTypeOf, it } from "vitest";

import type { components } from "../api/schema";
import { fakeApi, jsonResponse, problemResponse } from "../test/fakeApi";
import {
  createWebhook,
  deleteWebhook,
  listWebhookDeliveries,
  listWebhooks,
  newWebhookChoicesFromSearch,
  newWebhookChoicesToSearch,
  parseNewWebhook,
  rotateWebhookSecret,
  testWebhook,
  updateWebhook,
  validateWebhookUrlInput,
  withoutNewWebhookChoices,
  type CreatedWebhook,
  type RotatedWebhookSecret,
  type WebhookDeliveryStatus,
  type WebhookDeliverySummary,
  type WebhookEndpointSummary,
  type WebhookEvent,
} from "./webhooksApi";

type Schemas = components["schemas"];

describe("tipos dos webhooks", () => {
  it("são os da spec", () => {
    expectTypeOf<WebhookEvent>().toEqualTypeOf<Schemas["WebhookEvent"]>();
    expectTypeOf<WebhookDeliveryStatus>().toEqualTypeOf<
      Schemas["WebhookDeliveryResponse"]["status"]
    >();
    expectTypeOf<WebhookDeliverySummary>().toEqualTypeOf<Schemas["WebhookDeliveryResponse"]>();
    expectTypeOf<WebhookEndpointSummary>().toEqualTypeOf<Schemas["WebhookEndpointResponse"]>();
    expectTypeOf<CreatedWebhook>().toEqualTypeOf<Schemas["CreatedWebhookResponse"]>();
    expectTypeOf<RotatedWebhookSecret>().toEqualTypeOf<Schemas["RotatedWebhookSecretResponse"]>();
  });
});

const WEBHOOK_ID = "019a0000-0000-7000-8000-000000000011";
const DELIVERY_ID = "019a0000-0000-7000-8000-000000000022";
const RUN_ID = "019a0000-0000-7000-8000-000000000033";

function deliveryBody(overrides: Partial<WebhookDeliverySummary> = {}): WebhookDeliverySummary {
  return {
    id: DELIVERY_ID,
    event_type: "run.succeeded",
    status: "delivered",
    attempt_count: 1,
    http_status: 200,
    error_code: null,
    latency_ms: 84,
    run_id: RUN_ID,
    created_at: "2026-10-14T12:00:00Z",
    delivered_at: "2026-10-14T12:00:01Z",
    ...overrides,
  };
}

function webhookBody(overrides: Partial<WebhookEndpointSummary> = {}): WebhookEndpointSummary {
  return {
    id: WEBHOOK_ID,
    url: "https://hooks.example.com/goblinshift",
    events: ["run.succeeded", "run.failed"],
    enabled: true,
    secret_prefix: "whsec_abc123",
    created_at: "2026-10-14T11:00:00Z",
    last_delivery: null,
    ...overrides,
  };
}

describe("webhooksApi client", () => {
  it("listWebhooks lê o envelope data", async () => {
    const endpoint = webhookBody({ last_delivery: deliveryBody() });
    const api = fakeApi({ "GET /api/v1/webhooks": () => jsonResponse({ data: [endpoint] }) });

    expect(await listWebhooks(api.client)).toEqual([endpoint]);
  });

  it("recusa resposta fora do schema", async () => {
    const api = fakeApi({
      "GET /api/v1/webhooks": () =>
        jsonResponse({ data: [{ ...webhookBody(), events: ["run.unknown"] }] }),
    });

    await expect(listWebhooks(api.client)).rejects.toMatchObject({
      failure: { kind: "unexpected-response", status: 200 },
    });
  });

  it("createWebhook envia Idempotency-Key quando informada e valida signing_secret", async () => {
    const signingSecret = `whsec_test_${crypto.randomUUID()}`;
    const created = {
      ...webhookBody(),
      signing_secret: signingSecret,
    };
    const api = fakeApi({
      "POST /api/v1/webhooks": () => jsonResponse(created, 201),
    });

    const result = await createWebhook(
      api.client,
      { url: "https://hooks.example.com/goblinshift", events: ["run.succeeded"] },
      "idem-webhook-123456",
    );

    expect(result).toEqual(created);
    const [req] = api.requests;
    expect(req?.headers.get("Idempotency-Key")).toBe("idem-webhook-123456");
    expect(await req?.json()).toEqual({
      url: "https://hooks.example.com/goblinshift",
      events: ["run.succeeded"],
    });
  });

  it("updateWebhook faz PATCH com enabled e events", async () => {
    const updated = webhookBody({ enabled: false, events: ["run.canceled"] });
    const api = fakeApi({
      [`PATCH /api/v1/webhooks/${WEBHOOK_ID}`]: () => jsonResponse(updated),
    });

    const result = await updateWebhook(api.client, WEBHOOK_ID, {
      enabled: false,
      events: ["run.canceled"],
    });

    expect(result).toEqual(updated);
    expect(await api.requests[0]?.json()).toEqual({
      enabled: false,
      events: ["run.canceled"],
    });
  });

  it("deleteWebhook aceita 204", async () => {
    const api = fakeApi({
      [`DELETE /api/v1/webhooks/${WEBHOOK_ID}`]: () => new Response(null, { status: 204 }),
    });

    await expect(deleteWebhook(api.client, WEBHOOK_ID)).resolves.toBeUndefined();
  });

  it("rotateWebhookSecret devolve novo segredo e prefixo", async () => {
    const rotated = {
      id: WEBHOOK_ID,
      secret_prefix: "whsec_novo12",
      signing_secret: `whsec_novo12_${crypto.randomUUID()}`,
    };
    const api = fakeApi({
      [`POST /api/v1/webhooks/${WEBHOOK_ID}/rotate-secret`]: () => jsonResponse(rotated),
    });

    expect(await rotateWebhookSecret(api.client, WEBHOOK_ID)).toEqual(rotated);
  });

  it("testWebhook envia POST e valida entrega retornada (202)", async () => {
    const ping = deliveryBody({
      event_type: "webhook.test",
      status: "pending",
      http_status: null,
      latency_ms: null,
      run_id: null,
      delivered_at: null,
    });
    const api = fakeApi({
      [`POST /api/v1/webhooks/${WEBHOOK_ID}/test`]: () => jsonResponse(ping, 202),
    });

    expect(await testWebhook(api.client, WEBHOOK_ID)).toEqual(ping);
  });

  it("listWebhookDeliveries lê entregas do endpoint e propaga problem+json", async () => {
    const delivery = deliveryBody({
      status: "failed",
      http_status: 502,
      error_code: "bad_gateway",
    });
    const okApi = fakeApi({
      [`GET /api/v1/webhooks/${WEBHOOK_ID}/deliveries`]: () => jsonResponse({ data: [delivery] }),
    });
    expect(await listWebhookDeliveries(okApi.client, WEBHOOK_ID)).toEqual([delivery]);

    const errApi = fakeApi({
      [`GET /api/v1/webhooks/${WEBHOOK_ID}/deliveries`]: () => problemResponse(404, "NOT_FOUND"),
    });
    await expect(listWebhookDeliveries(errApi.client, WEBHOOK_ID)).rejects.toMatchObject({
      failure: { kind: "problem", status: 404 },
    });
  });
});

describe("validação e parâmetros de URL do webhook", () => {
  it.each([
    "https://hooks.example.com/goblin",
    "https://hooks.example.com:443/v1/webhook?token=ok",
    "https://sub.domain.org/path",
  ])("aceita URL pública válida: %s", (url) => {
    expect(validateWebhookUrlInput(url)).toBeNull();
  });

  it.each([
    ["", /Informe a URL/],
    ["https://a", /entre 10 e 512/],
    ["http://hooks.example.com/hook", /https:\/\//],
    ["https://user:pass@hooks.example.com/hook", /usuário ou senha/],
    ["https://hooks.example.com/hook#sec", /fragmento/],
    ["https://hooks.example.com:8443/hook", /443/],
    ["https://127.0.0.1/hook", /endereços IP/],
    ["https://[::1]/hook", /endereços IP/],
    ["https://localhost/hook", /locais ou internos/],
    ["https://app.internal/hook", /locais ou internos/],
    ["https://service.local/hook", /locais ou internos/],
    ["https://intranet/hook", /domínio público/],
  ])("recusa URL fora da política (%s)", (url, pattern) => {
    expect(validateWebhookUrlInput(url)).toMatch(pattern);
  });

  it("parseNewWebhook exige URL válida e pelo menos um evento", () => {
    const invalid = parseNewWebhook({ url: "http://example.com", events: new Set() });
    expect(invalid.ok).toBe(false);
    if (!invalid.ok) {
      expect(invalid.errors.url).not.toBeNull();
      expect(invalid.errors.events).not.toBeNull();
    }

    const valid = parseNewWebhook({
      url: "  https://hooks.example.com/cb  ",
      events: new Set(["run.canceled", "run.succeeded"]),
    });
    expect(valid).toEqual({
      ok: true,
      command: {
        url: "https://hooks.example.com/cb",
        events: ["run.succeeded", "run.canceled"],
      },
    });
  });

  it("preserva URL e eventos na query string sem incluir segredos", () => {
    const params = newWebhookChoicesToSearch(
      { url: "https://hooks.example.com/cb", events: ["run.failed", "run.succeeded"] },
      new URLSearchParams("foo=bar"),
    );
    expect(params.get("foo")).toBe("bar");
    expect(newWebhookChoicesFromSearch(params)).toEqual({
      url: "https://hooks.example.com/cb",
      events: ["run.succeeded", "run.failed"],
    });
    expect(withoutNewWebhookChoices(params).toString()).toBe("foo=bar");
  });

  it("descarta eventos desconhecidos ou URL acima do limite ao ler da query string", () => {
    const tooLong = `https://example.com/${"a".repeat(600)}`;
    const parsed = newWebhookChoicesFromSearch(
      new URLSearchParams({
        novo_webhook: "1",
        webhook_url: tooLong,
        webhook_evento: "admin.all",
      }),
    );
    expect(parsed).toEqual({ url: "", events: [] });
  });
});
