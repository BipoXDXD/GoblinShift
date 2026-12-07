import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { meBody } from "../test/account";
import { appRoutes, preloadRoutes } from "../test/appRoutes";
import { axeViolations } from "../test/axe";
import { consoleCalls } from "../test/consoleGuard";
import { escapeIsBlocked, forceClose, heldResponse } from "../test/dialog";
import { fakeApi, jsonResponse, problemResponse, screenRequests } from "../test/fakeApi";
import { currentUrl, renderRoutes } from "../test/renderRoutes";
import { TEXT } from "../text";
import type { WebhookDeliverySummary, WebhookEndpointSummary } from "./webhooksApi";

await preloadRoutes("/acesso", "/historico", "/execucoes/id");

type Handler = (request: Request) => Response | Promise<Response> | null;

const CSRF = "csrf-webhooks";
const WEBHOOK_ID = "019a0000-0000-7000-8000-000000000101";
const SECOND_WEBHOOK_ID = "019a0000-0000-7000-8000-000000000102";
const DELIVERY_ID = "019a0000-0000-7000-8000-000000000201";
const RUN_ID = "019a0000-0000-7000-8000-000000000301";
const CANARY_SECRET = `whsec_CANARY_${crypto.randomUUID()}`;
const ROTATED_SECRET = `whsec_ROTATED_${crypto.randomUUID()}`;

function deliveryBody(overrides: Partial<WebhookDeliverySummary> = {}): WebhookDeliverySummary {
  return {
    id: DELIVERY_ID,
    event_type: "run.succeeded",
    status: "delivered",
    attempt_count: 1,
    http_status: 200,
    error_code: null,
    latency_ms: 42,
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
    secret_prefix: "whsec_CANARY",
    created_at: "2026-10-14T11:00:00Z",
    last_delivery: null,
    ...overrides,
  };
}

function setup(handlers: Readonly<Record<string, Handler>> = {}, path = "/acesso") {
  const api = fakeApi(
    {
      "GET /api/v1/me": () => jsonResponse(meBody()),
      "GET /api/v1/api-keys": () => jsonResponse({ data: [] }),
      "GET /api/v1/webhooks": () => jsonResponse({ data: [] }),
      "GET /api/v1/runs": () => jsonResponse({ data: [], next_cursor: null }),
      ...handlers,
    },
    { csrfToken: CSRF },
  );
  const view = renderRoutes({
    routes: appRoutes(api.client),
    path,
    client: api.client,
  });
  return { ...view, api, user: userEvent.setup() };
}

function sent(requests: readonly Request[], route: string): Request[] {
  return screenRequests(requests).filter(
    (request) => `${request.method} ${new URL(request.url).pathname}` === route,
  );
}

async function webhooksSection(): Promise<HTMLElement> {
  return screen.findByRole("region", { name: "Webhooks" });
}

function errorAsJson(_key: string, value: unknown): unknown {
  return value instanceof Error
    ? { name: value.name, message: value.message, stack: value.stack }
    : value;
}

describe("Acesso: Webhooks", () => {
  it("exibe estado de carregamento", async () => {
    setup({ "GET /api/v1/webhooks": () => null });
    expect(within(await webhooksSection()).getByText("Carregando os webhooks.")).toBeVisible();
  });

  it("exibe estado vazio com CTA e passa no axe", async () => {
    const emptyView = setup();
    const section = await webhooksSection();
    expect(
      await within(section).findByRole("heading", { name: "Nenhum webhook configurado" }),
    ).toBeVisible();
    expect(within(section).getByRole("button", { name: "Novo webhook" })).toBeVisible();
    expect(await axeViolations(emptyView.container)).toEqual([]);
  });

  it("exibe erro quando listagem falha", async () => {
    setup({ "GET /api/v1/webhooks": () => problemResponse(500, "INTERNAL_ERROR") });
    expect(await within(await webhooksSection()).findByRole("alert")).toHaveTextContent(
      /Erro interno/,
    );
  });

  it("abre formulário, valida URL anti-SSRF e eventos e restaura foco ao cancelar", async () => {
    const { api, user } = setup();
    const section = await webhooksSection();
    const newBtn = await within(section).findByRole("button", { name: "Novo webhook" });

    await user.click(newBtn);
    expect(within(section).getByRole("heading", { name: "Novo webhook" })).toHaveFocus();

    const form = within(section).getByRole("form", { name: "Novo webhook" });
    await user.type(within(form).getByLabelText("URL de destino (HTTPS)"), "http://127.0.0.1/hook");
    await user.click(within(form).getByLabelText("Execução concluída (run.succeeded)"));
    await user.click(within(form).getByLabelText("Execução falhou (run.failed)"));
    await user.click(within(form).getByRole("button", { name: "Criar webhook" }));

    const summary = await within(form).findByRole("alert");
    expect(summary).toHaveFocus();
    expect(within(summary).getByRole("link", { name: /URL de destino/ })).toBeVisible();
    expect(within(summary).getByRole("link", { name: /Eventos/ })).toBeVisible();
    expect(sent(api.requests, "POST /api/v1/webhooks")).toEqual([]);

    await user.click(within(form).getByRole("button", { name: "Cancelar" }));
    expect(within(section).queryByRole("form")).toBeNull();
    expect(within(section).getByRole("button", { name: "Novo webhook" })).toHaveFocus();
  });

  it("cria webhook, exibe segredo uma vez sem vazar em cache/storage/console, copia e limpa ao sair", async () => {
    const created = { ...webhookBody(), signing_secret: CANARY_SECRET };
    const { api, user, queryClient, router, container } = setup({
      "POST /api/v1/webhooks": () => jsonResponse(created, 201),
    });
    const section = await webhooksSection();
    await user.click(await within(section).findByRole("button", { name: "Novo webhook" }));

    const form = within(section).getByRole("form", { name: "Novo webhook" });
    await user.type(
      within(form).getByLabelText("URL de destino (HTTPS)"),
      "https://hooks.example.com/goblinshift",
    );
    await user.click(within(form).getByRole("button", { name: "Criar webhook" }));

    const reveal = await screen.findByRole("region", {
      name: "Webhook criado: https://hooks.example.com/goblinshift",
    });
    expect(
      within(reveal).getByRole("heading", {
        name: "Webhook criado: https://hooks.example.com/goblinshift",
      }),
    ).toHaveFocus();
    expect(within(reveal).getByLabelText("Segredo de assinatura (HMAC)")).toHaveValue(
      CANARY_SECRET,
    );

    const [post] = sent(api.requests, "POST /api/v1/webhooks");
    expect(post?.headers.get("X-CSRF-Token")).toBe(CSRF);
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(await post?.json()).toEqual({
      url: "https://hooks.example.com/goblinshift",
      events: ["run.succeeded", "run.failed"],
    });

    await user.click(within(reveal).getByRole("button", { name: "Copiar segredo" }));
    expect(await navigator.clipboard.readText()).toBe(CANARY_SECRET);
    expect(within(reveal).getByRole("status")).toHaveTextContent("Segredo copiado.");

    await waitFor(() => {
      const cached = queryClient
        .getMutationCache()
        .getAll()
        .map((mutation) => mutation.state.data);
      expect(JSON.stringify(cached)).not.toContain(CANARY_SECRET);
    });
    expect(JSON.stringify(Object.entries(localStorage))).not.toContain(CANARY_SECRET);
    expect(JSON.stringify(Object.entries(sessionStorage))).not.toContain(CANARY_SECRET);
    expect(
      JSON.stringify(
        consoleCalls().map((call) => call.args),
        errorAsJson,
      ),
    ).not.toContain(CANARY_SECRET);

    expect(await axeViolations(container)).toEqual([]);

    await user.click(within(reveal).getByRole("button", { name: "Já copiei" }));
    expect(screen.queryByDisplayValue(CANARY_SECRET)).toBeNull();
    expect(within(section).getByRole("button", { name: "Novo webhook" })).toHaveFocus();

    // Se sair e voltar mesmo sem clicar em Já copiei, segredo não persiste.
    await user.click(within(section).getByRole("button", { name: "Novo webhook" }));
    const form2 = within(section).getByRole("form", { name: "Novo webhook" });
    await user.type(
      within(form2).getByLabelText("URL de destino (HTTPS)"),
      "https://hooks.example.com/goblinshift",
    );
    await user.click(within(form2).getByRole("button", { name: "Criar webhook" }));
    await screen.findByRole("region", {
      name: "Webhook criado: https://hooks.example.com/goblinshift",
    });

    await router.navigate("/historico");
    await screen.findByRole("heading", { level: 1, name: "Histórico" });
    await router.navigate("/acesso");
    await webhooksSection();
    expect(document.body.innerHTML).not.toContain(CANARY_SECRET);
  });

  it("trata 409 ao atingir limite de webhooks", async () => {
    const conflictView = setup({
      "POST /api/v1/webhooks": () => problemResponse(409, "STATE_CONFLICT"),
    });
    const section = await webhooksSection();
    await conflictView.user.click(
      await within(section).findByRole("button", { name: "Novo webhook" }),
    );
    const form = within(section).getByRole("form", { name: "Novo webhook" });
    await conflictView.user.type(
      within(form).getByLabelText("URL de destino (HTTPS)"),
      "https://hooks.example.com/goblinshift",
    );
    await conflictView.user.click(within(form).getByRole("button", { name: "Criar webhook" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent(TEXT.account.webhooks.tooMany);
  });

  it("anuncia falha ao copiar o segredo na região assertiva", async () => {
    const created = { ...webhookBody(), signing_secret: CANARY_SECRET };
    const { user } = setup({ "POST /api/v1/webhooks": () => jsonResponse(created, 201) });
    const section = await webhooksSection();
    await user.click(await within(section).findByRole("button", { name: "Novo webhook" }));
    const form = within(section).getByRole("form", { name: "Novo webhook" });
    await user.type(
      within(form).getByLabelText("URL de destino (HTTPS)"),
      "https://hooks.example.com/goblinshift",
    );
    await user.click(within(form).getByRole("button", { name: "Criar webhook" }));
    const reveal = await screen.findByRole("region", {
      name: "Webhook criado: https://hooks.example.com/goblinshift",
    });
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("negado"));

    await user.click(within(reveal).getByRole("button", { name: "Copiar segredo" }));
    await waitFor(() => {
      expect(within(reveal).getByRole("alert")).toHaveTextContent(
        "Não foi possível copiar. Selecione o campo e copie à mão.",
      );
    });
  });

  it("preserva URL e eventos na URL quando exige REAUTH_REQUIRED", async () => {
    const { user } = setup({
      "GET /api/v1/me": () => jsonResponse(meBody({ provider: "github" })),
      "POST /api/v1/webhooks": () => problemResponse(401, "REAUTH_REQUIRED"),
    });
    const section = await webhooksSection();
    await user.click(await within(section).findByRole("button", { name: "Novo webhook" }));
    const form = within(section).getByRole("form", { name: "Novo webhook" });
    await user.type(
      within(form).getByLabelText("URL de destino (HTTPS)"),
      "https://hooks.example.com/reauth",
    );
    await user.click(within(form).getByLabelText("Execução cancelada (run.canceled)"));
    await user.click(within(form).getByRole("button", { name: "Criar webhook" }));

    const prompt = await screen.findByRole("region", { name: "Entre de novo para confirmar" });
    await waitFor(() => {
      const href = within(prompt)
        .getByRole("link", { name: "Entrar com GitHub" })
        .getAttribute("href");
      expect(href).toContain("novo_webhook%3D1");
      expect(href).toContain("webhook_url%3Dhttps%253A%252F%252Fhooks.example.com%252Freauth");
      expect(href).toContain("webhook_evento%3Drun.canceled");
    });
  });

  it("restaura URL e eventos na volta do REAUTH_REQUIRED e limpa a URL", async () => {
    const restored = setup(
      {},
      "/acesso?novo_webhook=1&webhook_url=https%3A%2F%2Fhooks.example.com%2Freauth&webhook_evento=run.canceled",
    );
    const restoredForm = await screen.findByRole("form", { name: "Novo webhook" });
    expect(within(restoredForm).getByLabelText("URL de destino (HTTPS)")).toHaveValue(
      "https://hooks.example.com/reauth",
    );
    expect(within(restoredForm).getByLabelText("Execução cancelada (run.canceled)")).toBeChecked();
    expect(
      within(restoredForm).getByLabelText("Execução concluída (run.succeeded)"),
    ).not.toBeChecked();
    expect(within(restoredForm).getByText(TEXT.account.webhooks.choicesKept)).toBeVisible();
    await waitFor(() => {
      expect(currentUrl(restored.router)).toBe("/acesso");
    });
  });

  it("lista endpoints, pausa/reativa, edita eventos, envia teste e carrega entregas", async () => {
    let endpoint = webhookBody({
      last_delivery: deliveryBody({ http_status: 200, latency_ms: 55 }),
    });
    const deliveries: WebhookDeliverySummary[] = [
      deliveryBody({
        id: DELIVERY_ID,
        status: "failed",
        attempt_count: 3,
        http_status: 502,
        error_code: "bad_gateway",
        latency_ms: 1230,
      }),
    ];

    const { api, user, container } = setup({
      "GET /api/v1/webhooks": () => jsonResponse({ data: [endpoint] }),
      [`PATCH /api/v1/webhooks/${WEBHOOK_ID}`]: async (req) => {
        const body = (await req.json()) as {
          enabled?: boolean;
          events?: WebhookEndpointSummary["events"];
        };
        endpoint = {
          ...endpoint,
          ...(body.enabled === undefined ? {} : { enabled: body.enabled }),
          ...(body.events === undefined ? {} : { events: body.events }),
        };
        return jsonResponse(endpoint);
      },
      [`POST /api/v1/webhooks/${WEBHOOK_ID}/test`]: () => {
        const ping = deliveryBody({
          id: "019a0000-0000-7000-8000-000000000299",
          event_type: "webhook.test",
          status: "pending",
          attempt_count: 0,
          http_status: null,
          latency_ms: null,
          run_id: null,
          delivered_at: null,
        });
        deliveries.unshift(ping);
        endpoint = { ...endpoint, last_delivery: ping };
        return jsonResponse(ping, 202);
      },
      [`GET /api/v1/webhooks/${WEBHOOK_ID}/deliveries`]: () => jsonResponse({ data: deliveries }),
    });

    const section = await webhooksSection();
    const list = await within(section).findByRole("list", { name: "Webhooks da conta" });
    expect(within(list).getByText("Ativo")).toBeVisible();
    expect(within(list).getByText("https://hooks.example.com/goblinshift")).toBeVisible();
    expect(within(list).getByText("HTTP 200")).toBeVisible();
    expect(within(list).getByText("55 ms")).toBeVisible();

    // Pausar
    await user.click(
      within(list).getByRole("button", {
        name: "Pausar o webhook https://hooks.example.com/goblinshift",
      }),
    );
    expect(await within(list).findByText("Pausado")).toBeVisible();
    expect(within(section).getByRole("status")).toHaveTextContent(
      "Webhook https://hooks.example.com/goblinshift pausado.",
    );

    // Pausado: Enviar teste fica aria-disabled e não dispara requisição
    const testBtn = within(list).getByRole("button", {
      name: "Enviar teste para o webhook https://hooks.example.com/goblinshift",
    });
    expect(testBtn).toHaveAttribute("aria-disabled", "true");
    await user.click(testBtn);
    expect(sent(api.requests, `POST /api/v1/webhooks/${WEBHOOK_ID}/test`)).toEqual([]);

    // Reativar antes de enviar teste
    await user.click(
      within(list).getByRole("button", {
        name: "Reativar o webhook https://hooks.example.com/goblinshift",
      }),
    );
    expect(await within(list).findByText("Ativo")).toBeVisible();

    // Editar eventos
    await user.click(
      within(list).getByRole("button", {
        name: "Editar eventos do webhook https://hooks.example.com/goblinshift",
      }),
    );
    await user.click(within(list).getByLabelText("Execução cancelada (run.canceled)"));
    await user.click(within(list).getByRole("button", { name: "Salvar eventos" }));
    expect(await within(list).findByText("run.canceled")).toBeVisible();
    expect(
      within(list).getByRole("button", {
        name: "Editar eventos do webhook https://hooks.example.com/goblinshift",
      }),
    ).toHaveFocus();

    // Enviar teste
    await user.click(
      within(list).getByRole("button", {
        name: "Enviar teste para o webhook https://hooks.example.com/goblinshift",
      }),
    );
    expect(within(section).getByRole("status")).toHaveTextContent(
      "Entrega de teste enviada para https://hooks.example.com/goblinshift.",
    );

    // Expandir entregas e atualizar
    await user.click(
      within(list).getByRole("button", {
        name: "Entregas do webhook https://hooks.example.com/goblinshift",
      }),
    );
    const deliveriesList = await within(list).findByRole("list", {
      name: "Entregas de https://hooks.example.com/goblinshift",
    });
    expect(within(deliveriesList).getByText("HTTP 502")).toBeVisible();
    expect(within(deliveriesList).getByText("bad_gateway")).toBeVisible();
    expect(within(deliveriesList).getByText("Tentativa 3/5")).toBeVisible();
    expect(within(deliveriesList).getByText("1.230 ms")).toBeVisible();
    expect(within(deliveriesList).getByRole("link", { name: "Ver execução" })).toHaveAttribute(
      "href",
      `/execucoes/${RUN_ID}`,
    );

    await user.click(
      within(list).getByRole("button", {
        name: "Atualizar entregas do webhook https://hooks.example.com/goblinshift",
      }),
    );
    expect(
      sent(api.requests, `GET /api/v1/webhooks/${WEBHOOK_ID}/deliveries`).length,
    ).toBeGreaterThanOrEqual(2);
    expect(await axeViolations(container)).toEqual([]);
  });

  it("mostra orientação específica em STATE_CONFLICT ao enviar teste", async () => {
    const conflictTestView = setup({
      "GET /api/v1/webhooks": () => jsonResponse({ data: [webhookBody()] }),
      [`POST /api/v1/webhooks/${WEBHOOK_ID}/test`]: () => problemResponse(409, "STATE_CONFLICT"),
    });
    const section = await webhooksSection();
    await conflictTestView.user.click(
      await within(section).findByRole("button", {
        name: "Enviar teste para o webhook https://hooks.example.com/goblinshift",
      }),
    );
    expect(await within(section).findByRole("alert")).toHaveTextContent(
      TEXT.account.webhooks.testRequiresActive,
    );
  });

  it("rotaciona segredo com ConfirmDialog, revela novo segredo com foco no título e sem cache", async () => {
    const held = heldResponse();
    let rotated = false;
    const { user, queryClient } = setup({
      "GET /api/v1/webhooks": () =>
        jsonResponse({
          data: [webhookBody(rotated ? { secret_prefix: "whsec_ROTATE" } : {})],
        }),
      [`POST /api/v1/webhooks/${WEBHOOK_ID}/rotate-secret`]: held.handler,
    });

    const section = await webhooksSection();
    await user.click(
      await within(section).findByRole("button", {
        name: "Rotacionar segredo do webhook https://hooks.example.com/goblinshift",
      }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Rotacionar o segredo de https://hooks.example.com/goblinshift?",
    });
    expect(within(dialog).getByRole("button", { name: "Cancelar" })).toHaveFocus();

    await user.click(within(dialog).getByRole("button", { name: "Rotacionar segredo" }));
    expect(escapeIsBlocked(dialog)).toBe(true);

    rotated = true;
    held.answer(
      jsonResponse({
        id: WEBHOOK_ID,
        secret_prefix: "whsec_ROTATE",
        signing_secret: ROTATED_SECRET,
      }),
    );

    const reveal = await screen.findByRole("region", {
      name: "Segredo rotacionado: https://hooks.example.com/goblinshift",
    });
    expect(
      within(reveal).getByRole("heading", {
        name: "Segredo rotacionado: https://hooks.example.com/goblinshift",
      }),
    ).toHaveFocus();
    expect(within(reveal).getByLabelText("Segredo de assinatura (HMAC)")).toHaveValue(
      ROTATED_SECRET,
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => {
      const cached = queryClient
        .getMutationCache()
        .getAll()
        .map((mutation) => mutation.state.data);
      expect(JSON.stringify(cached)).not.toContain(ROTATED_SECRET);
    });
  });

  it("exclui webhook com ConfirmDialog e restaura foco deterministicamente", async () => {
    let deleted = false;
    const { api, user } = setup({
      "GET /api/v1/webhooks": () =>
        jsonResponse({
          data: deleted
            ? [webhookBody({ id: SECOND_WEBHOOK_ID, url: "https://other.example.com/wh" })]
            : [
                webhookBody(),
                webhookBody({ id: SECOND_WEBHOOK_ID, url: "https://other.example.com/wh" }),
              ],
        }),
      [`DELETE /api/v1/webhooks/${WEBHOOK_ID}`]: () => {
        deleted = true;
        return new Response(null, { status: 204 });
      },
    });

    const section = await webhooksSection();
    const deleteBtn = await within(section).findByRole("button", {
      name: "Excluir o webhook https://hooks.example.com/goblinshift",
    });

    // Cancelar mantém o item e devolve o foco ao botão Excluir.
    await user.click(deleteBtn);
    const dialog = screen.getByRole("dialog", {
      name: "Excluir o webhook https://hooks.example.com/goblinshift?",
    });
    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));
    expect(sent(api.requests, `DELETE /api/v1/webhooks/${WEBHOOK_ID}`)).toEqual([]);
    expect(deleteBtn).toHaveFocus();

    // Confirmar remove o item e leva foco ao h2 da seção.
    await user.click(deleteBtn);
    await user.click(screen.getByRole("button", { name: "Excluir webhook" }));
    expect(await within(section).findByRole("status")).toHaveTextContent(
      "Webhook https://hooks.example.com/goblinshift excluído.",
    );
    await waitFor(() => {
      expect(within(section).getByRole("heading", { level: 2, name: "Webhooks" })).toHaveFocus();
    });
  });

  it("500 ao excluir com item ainda na lista devolve o foco ao botão Excluir", async () => {
    const errView = setup({
      "GET /api/v1/webhooks": () => jsonResponse({ data: [webhookBody()] }),
      [`DELETE /api/v1/webhooks/${WEBHOOK_ID}`]: () => problemResponse(500, "INTERNAL_ERROR"),
    });
    const section = await webhooksSection();
    const btn = await within(section).findByRole("button", {
      name: "Excluir o webhook https://hooks.example.com/goblinshift",
    });
    await errView.user.click(btn);
    await errView.user.click(screen.getByRole("button", { name: "Excluir webhook" }));
    expect(await within(section).findByRole("alert")).toBeVisible();
    await waitFor(() => {
      expect(btn).toHaveFocus();
    });
  });

  it("excluir fechado à força pelo navegador com sucesso em voo foca o título da seção", async () => {
    const held = heldResponse();
    let gone = false;
    const forceView = setup({
      "GET /api/v1/webhooks": () => jsonResponse({ data: gone ? [] : [webhookBody()] }),
      [`DELETE /api/v1/webhooks/${WEBHOOK_ID}`]: () => {
        gone = true;
        return held.handler();
      },
    });
    const section = await webhooksSection();
    const btn = await within(section).findByRole("button", {
      name: "Excluir o webhook https://hooks.example.com/goblinshift",
    });
    await forceView.user.click(btn);
    const dialog = screen.getByRole("dialog", {
      name: "Excluir o webhook https://hooks.example.com/goblinshift?",
    });
    await forceView.user.click(within(dialog).getByRole("button", { name: "Excluir webhook" }));
    forceClose(dialog);
    held.answer(new Response(null, { status: 204 }));
    await waitFor(() => {
      expect(within(section).getByRole("heading", { level: 2, name: "Webhooks" })).toHaveFocus();
    });
  });
});
