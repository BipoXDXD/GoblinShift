import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiKeyBody, KEY_ID, meBody, SECOND_KEY_ID } from "../test/account";
import { appRoutes, preloadRoutes } from "../test/appRoutes";
import { axeViolations } from "../test/axe";
import { consoleCalls } from "../test/consoleGuard";
import { fakeApi, jsonResponse, problemResponse, screenRequests } from "../test/fakeApi";
import { expectHeadingFocused, recordDescriptionOnFocus } from "../test/focus";
import { escapeIsBlocked, forceClose, heldResponse } from "../test/dialog";
import { fakeChannelNetwork, receivedBy } from "../test/fakeBroadcastChannel";
import { currentUrl, renderRoutes } from "../test/renderRoutes";
import { TEXT } from "../text";
import { API_KEYS_QUERY_KEY } from "./api";
import { openSessionChannel } from "./sessionSignal";

await preloadRoutes(
  "/acesso",
  "/acesso/guia-da-api",
  "/conta-excluida",
  "/historico",
  "/execucoes/id",
);

type Handler = (request: Request) => Response | Promise<Response> | null;

const CSRF = "csrf-da-sessao";
const CANARY = `CANARY-${crypto.randomUUID()}`;
const NO_CONTENT = (): Response => new Response(null, { status: 204 });

function setup(
  handlers: Readonly<Record<string, Handler>> = {},
  path = "/acesso",
  sessionChannel: BroadcastChannel | null = null,
) {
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
    sessionChannel,
  });
  return { ...view, api, user: userEvent.setup() };
}

function sent(requests: readonly Request[], route: string): Request[] {
  return screenRequests(requests).filter(
    (request) => `${request.method} ${new URL(request.url).pathname}` === route,
  );
}

async function section(name: string): Promise<HTMLElement> {
  return screen.findByRole("region", { name });
}

/**
 * Os alertas com texto: a região assertiva da falha ao copiar (LiveRegion) fica sempre montada, vazia
 * até a cópia falhar.
 */
function filledAlerts(): HTMLElement[] {
  return screen.queryAllByRole("alert").filter((alert) => alert.textContent !== "");
}

/** O JSON.stringify de um Error dá "{}": o replacer expõe nome, mensagem e stack. */
function errorAsJson(_key: string, value: unknown): unknown {
  return value instanceof Error
    ? { name: value.name, message: value.message, stack: value.stack }
    : value;
}

describe("Acesso: estados da página", () => {
  it("carregando o /me", async () => {
    setup({ "GET /api/v1/me": () => null });

    await expectHeadingFocused("Acesso");
    expect(screen.getByText("Carregando o seu acesso.")).toBeVisible();
  });

  it("sem sessão, convida a entrar e volta para o Acesso", async () => {
    setup({ "GET /api/v1/me": () => problemResponse(401, "AUTHENTICATION_REQUIRED") });

    const prompt = await section("Entre para continuar");
    expect(within(prompt).getByRole("link", { name: "Entrar com Google" })).toHaveAttribute(
      "href",
      "/auth/login/google?return_to=%2Facesso",
    );
    expect(screen.queryByRole("region", { name: "Chaves de API" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Webhooks" })).toBeNull();
  });

  it("falha do /me aparece em texto próprio", async () => {
    setup({ "GET /api/v1/me": () => problemResponse(503, "SERVICE_UNAVAILABLE") });

    expect(await screen.findByRole("alert")).toHaveTextContent(/indisponível/);
  });

  it("com chave de API, mostra o uso e explica que o resto exige a sessão", async () => {
    const { api } = setup({ "GET /api/v1/me": () => jsonResponse(meBody({ via: "api_key" })) });

    expect(await screen.findByText(/Este acesso é por chave de API/)).toBeVisible();
    expect(await section("Uso e cotas")).toBeVisible();
    expect(screen.queryByRole("region", { name: "Sessão" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Chaves de API" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Webhooks" })).toBeNull();
    expect(sent(api.requests, "GET /api/v1/api-keys")).toEqual([]);
    expect(sent(api.requests, "GET /api/v1/webhooks")).toEqual([]);
  });
});

describe("Acesso: sessão", () => {
  it("mostra com que conta entrou", async () => {
    setup();

    expect(within(await section("Sessão")).getByText("Você entrou como Ana.")).toBeVisible();
  });

  describe("identificador da conta", () => {
    const ACCOUNT = "019a0000-0000-7000-8000-0000000000aa";

    function setupAccount() {
      return setup({ "GET /api/v1/me": () => jsonResponse(meBody({ id: ACCOUNT })) });
    }

    it("mostra o identificador da conta", async () => {
      setupAccount();

      const session = await section("Sessão");
      expect(within(session).getByText(ACCOUNT)).toBeVisible();
      expect(within(session).getByRole("term")).toHaveTextContent("Identificador da conta");
      expect(
        within(session).getByText(
          "Informe este identificador ao escrever para privacidade@goblinshift.dev.",
        ),
      ).toBeVisible();
    });

    it("copia o identificador e anuncia", async () => {
      const { user } = setupAccount();
      const session = await section("Sessão");

      await user.click(within(session).getByRole("button", { name: "Copiar identificador" }));

      expect(await navigator.clipboard.readText()).toBe(ACCOUNT);
      expect(within(session).getByRole("status")).toHaveTextContent("Identificador copiado.");
    });

    it("anuncia a falha quando o clipboard recusa", async () => {
      const { user } = setupAccount();
      const session = await section("Sessão");
      vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("negado"));

      await user.click(within(session).getByRole("button", { name: "Copiar identificador" }));

      // A falha pede ação: sai na região assertiva (LiveRegion), não na de status.
      await waitFor(() => {
        expect(within(session).getByRole("alert")).toHaveTextContent(
          "Não foi possível copiar. Selecione o identificador e copie à mão.",
        );
      });
      expect(within(session).getByRole("status")).toBeEmptyDOMElement();
    });
  });

  it("Sair encerra a sessão com o CSRF e volta à Oficina sem os dados da conta", async () => {
    let signedIn = true;
    const { api, user, router } = setup({
      "GET /api/v1/me": () =>
        signedIn ? jsonResponse(meBody()) : problemResponse(401, "AUTHENTICATION_REQUIRED"),
      "POST /auth/logout": () => {
        signedIn = false;
        return NO_CONTENT();
      },
    });

    await user.click(within(await section("Sessão")).getByRole("button", { name: "Sair" }));

    await waitFor(() => {
      expect(currentUrl(router)).toBe("/");
    });
    const [logoutRequest] = sent(api.requests, "POST /auth/logout");
    expect(logoutRequest?.headers.get("X-CSRF-Token")).toBe(CSRF);
    expect(
      await within(screen.getByRole("navigation", { name: "Principal" })).findByRole("link", {
        name: "Entrar",
      }),
    ).toBeVisible();
  });

  it("Sair que falha no CSRF pede para recarregar e fica no Acesso", async () => {
    const { user, router } = setup({
      "POST /auth/logout": () => problemResponse(403, "CSRF_FAILED"),
    });

    await user.click(within(await section("Sessão")).getByRole("button", { name: "Sair" }));

    await waitFor(() => {
      expect(filledAlerts().map((alert) => alert.textContent)).toEqual([
        expect.stringMatching(/Recarregue a página/),
      ]);
    });
    expect(currentUrl(router)).toBe("/acesso");
  });

  it("Sair de todos pede confirmação e cancelar não faz nada", async () => {
    const { api, user } = setup({ "POST /auth/logout-all": NO_CONTENT });

    await user.click(
      within(await section("Sessão")).getByRole("button", {
        name: "Sair de todos os dispositivos",
      }),
    );
    const dialog = screen.getByRole("dialog", { name: "Sair de todos os dispositivos?" });
    expect(dialog).toHaveAccessibleDescription(/todas as chaves de API da conta são revogadas/);
    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(sent(api.requests, "POST /auth/logout-all")).toEqual([]);
  });

  it("Sair de todos, confirmado, chama o logout-all com o CSRF e volta à Oficina", async () => {
    const { api, user, router } = setup({ "POST /auth/logout-all": NO_CONTENT });

    await user.click(
      within(await section("Sessão")).getByRole("button", {
        name: "Sair de todos os dispositivos",
      }),
    );
    await user.click(screen.getByRole("button", { name: "Sair de todos e revogar as chaves" }));

    await waitFor(() => {
      expect(currentUrl(router)).toBe("/");
    });
    expect(sent(api.requests, "POST /auth/logout-all")[0]?.headers.get("X-CSRF-Token")).toBe(CSRF);
  });
});

describe("Acesso: uso e cotas", () => {
  it("mostra o consumo em texto, com unidade", async () => {
    setup({
      "GET /api/v1/me": () =>
        jsonResponse(
          meBody({
            limits: { input_bytes_per_24h: 2 * 1_024 ** 3, storage_bytes: 4 * 1_024 ** 3 },
          }),
        ),
    });

    const usage = await section("Uso e cotas");
    expect(usage).toHaveTextContent("Execuções nas últimas 24 horas3 de 20");
    expect(usage).toHaveTextContent("11,9 MB de 2 GB");
    expect(usage).toHaveTextContent("38,1 MB de 4 GB");
    expect(within(usage).getAllByRole("meter")).toHaveLength(3);
    expect(usage).toHaveTextContent(/A cota diária começa a liberar em 15\/10\/2026/);
    expect(within(usage).queryByText("No limite")).toBeNull();
  });

  it.each([
    [19, false],
    [20, true],
    [21, true],
  ])("com %i de 20 execuções, 'No limite' aparece: %s", async (runs, atLimit) => {
    setup({
      "GET /api/v1/me": () => jsonResponse(meBody({ usage: { runs_last_24h: runs } })),
    });

    const usage = await section("Uso e cotas");
    expect(within(usage).queryByText("No limite") !== null).toBe(atLimit);
  });

  it("mostra o teto por arquivo e o teto por vídeo", async () => {
    setup();

    const usage = await section("Uso e cotas");
    expect(usage).toHaveTextContent("Por arquivo50 MB");
    expect(usage).toHaveTextContent("Por vídeo256 MB");
  });

  it("chama os limites de por execução, como a Bancada", async () => {
    setup();

    const usage = await section("Uso e cotas");
    expect(within(usage).getByRole("heading", { name: "Limites por execução" })).toBeVisible();
    expect(usage).toHaveTextContent("Arquivos por execução");
    expect(usage).not.toHaveTextContent(/por lote/i);
  });

  it("uso zero, sem execução na janela: sem a hora de renovação", async () => {
    setup({
      "GET /api/v1/me": () =>
        jsonResponse(
          meBody({
            usage: {
              runs_last_24h: 0,
              input_bytes_last_24h: 0,
              storage_reserved_bytes: 0,
              daily_quota_resets_at: null,
              executor_ms_last_24h: 0,
            },
          }),
        ),
    });

    const usage = await section("Uso e cotas");
    expect(usage).toHaveTextContent("0 de 20");
    expect(usage).toHaveTextContent("0 bytes de 1,9 GB");
    expect(usage).not.toHaveTextContent("A cota diária");
  });

  it("execução em andamento vira link para ela", async () => {
    const runId = "0b9c3c1e-7f62-4d1c-9a49-0d6f5d0b8f3a";
    setup({
      "GET /api/v1/me": () => jsonResponse(meBody({ usage: { active_run_id: runId } })),
    });

    expect(
      within(await section("Uso e cotas")).getByRole("link", { name: "Execução em andamento" }),
    ).toHaveAttribute("href", `/execucoes/${runId}`);
  });
});

describe("Acesso: chaves de API", () => {
  it("carregando a lista", async () => {
    setup({ "GET /api/v1/api-keys": () => null });

    expect(within(await section("Chaves de API")).getByText("Carregando as chaves.")).toBeVisible();
  });

  it("sem chaves, o estado vazio tem a ação Nova chave", async () => {
    setup();

    const keys = await section("Chaves de API");
    expect(
      await within(keys).findByRole("heading", { name: "Nenhuma chave de API" }),
    ).toBeVisible();
    expect(within(keys).getByRole("button", { name: "Nova chave" })).toBeVisible();
  });

  it("falha da lista aparece na seção", async () => {
    setup({ "GET /api/v1/api-keys": () => problemResponse(500, "INTERNAL_ERROR") });

    expect(await within(await section("Chaves de API")).findByRole("alert")).toHaveTextContent(
      /Erro interno/,
    );
  });

  it("lista cada chave com estado em texto; só a ativa pode ser revogada", async () => {
    setup({
      "GET /api/v1/api-keys": () =>
        jsonResponse({
          data: [
            apiKeyBody({ public_id: "gsk_ativa" }),
            apiKeyBody({
              id: SECOND_KEY_ID,
              public_id: "gsk_vencida",
              expires_at: "2026-10-01T12:00:00Z",
            }),
            apiKeyBody({
              id: "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f",
              public_id: "gsk_revogada",
              revoked_at: "2026-10-05T12:00:00Z",
              last_used_at: "2026-10-04T12:00:00Z",
            }),
          ],
        }),
    });

    const list = await screen.findByRole("list", { name: "Chaves de API da conta" });
    const items = within(list).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      expect.stringMatching(
        /^gsk_ativaAtivaruns:read, runs:writeCriada em .*Vence em .*Nunca usada/,
      ),
      expect.stringMatching(/^gsk_vencidaExpirada.*Venceu em /),
      expect.stringMatching(/^gsk_revogadaRevogada.*Revogada em .*Último uso em /),
    ]);
    expect(within(list).getAllByRole("button", { name: /^Revogar/ })).toHaveLength(1);
    expect(within(list).getByRole("button", { name: "Revogar a chave gsk_ativa" })).toBeVisible();
  });

  it("a seção de chaves leva ao guia da API", async () => {
    setup();

    const keys = await section("Chaves de API");
    expect(
      within(keys).getByRole("link", { name: "Como usar a chave: guia da API" }),
    ).toHaveAttribute("href", "/acesso/guia-da-api");
  });

  it("revogar pede confirmação; cancelar não chama a API", async () => {
    const { api, user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: [apiKeyBody()] }),
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    const dialog = screen.getByRole("dialog", { name: "Revogar a chave gsk_7Hq2?" });
    expect(within(dialog).getByRole("button", { name: "Cancelar" })).toHaveFocus();
    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));

    expect(sent(api.requests, `DELETE /api/v1/api-keys/${KEY_ID}`)).toEqual([]);
  });

  it("não tem violações do axe com o diálogo de revogar chave aberto", async () => {
    const { user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: [apiKeyBody()] }),
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));

    expect(screen.getByRole("dialog", { name: "Revogar a chave gsk_7Hq2?" })).toBeVisible();
    expect(await axeViolations(document.body)).toEqual([]);
  });

  it("revogar confirmado chama o DELETE com o CSRF, anuncia e relê a lista", async () => {
    let revoked = false;
    const { api, user } = setup({
      "GET /api/v1/api-keys": () =>
        jsonResponse({
          data: [apiKeyBody(revoked ? { revoked_at: "2026-10-14T12:00:00Z" } : {})],
        }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        revoked = true;
        return NO_CONTENT();
      },
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));

    expect(await screen.findByText("Chave gsk_7Hq2 revogada.")).toBeInTheDocument();
    expect(
      sent(api.requests, `DELETE /api/v1/api-keys/${KEY_ID}`)[0]?.headers.get("X-CSRF-Token"),
    ).toBe(CSRF);
    expect(await screen.findByText("Revogada")).toBeVisible();
    expect(screen.queryByRole("button", { name: /^Revogar/ })).toBeNull();
  });

  it("chave que não existe mais (404) mostra 'não encontrada' e relê a lista", async () => {
    let gone = false;
    const { user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: gone ? [] : [apiKeyBody()] }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        gone = true;
        return problemResponse(404, "NOT_FOUND");
      },
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));

    expect(
      await screen.findByText(
        "Chave não encontrada. Ela pode já ter sido revogada; a lista foi atualizada.",
      ),
    ).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Nenhuma chave de API" })).toBeVisible();
    expect(filledAlerts()).toEqual([]);
  });

  // O <dialog> devolveria o foco ao Revogar, que some com a chave revogada (WCAG 2.4.3).
  it.each([
    { caso: "revogada (204)", answer: NO_CONTENT },
    { caso: "já sumida (404)", answer: () => problemResponse(404, "NOT_FOUND") },
  ])("chave $caso: o foco vai para o título da seção", async ({ answer }) => {
    let settled = false;
    const { user } = setup({
      "GET /api/v1/api-keys": () =>
        jsonResponse({
          data: [apiKeyBody(settled ? { revoked_at: "2026-10-14T12:00:00Z" } : {})],
        }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        settled = true;
        return answer();
      },
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));

    const keys = await section("Chaves de API");
    await waitFor(() => {
      expect(within(keys).getByRole("heading", { level: 2, name: "Chaves de API" })).toHaveFocus();
    });
  });

  // A lista relida ainda traz o Revogar: se o <dialog> fechasse depois dela, devolveria o foco a ele
  // por cima do título. Guarda a ordem "fecha, relê, foca".
  it("chave revogada com a lista relida ainda ativa: o foco termina no título, não no Revogar", async () => {
    const { user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: [apiKeyBody()] }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: NO_CONTENT,
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));

    expect(await screen.findByText("Chave gsk_7Hq2 revogada.")).toBeInTheDocument();
    const keys = await section("Chaves de API");
    await waitFor(() => {
      expect(within(keys).getByRole("heading", { level: 2, name: "Chaves de API" })).toHaveFocus();
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  // O destino da revogação anterior não vale para o próximo diálogo (WCAG 2.4.3).
  it("depois de revogar uma chave, cancelar a revogação de outra devolve o foco ao Revogar dela", async () => {
    let revoked = false;
    const { user } = setup({
      "GET /api/v1/api-keys": () =>
        jsonResponse({
          data: [
            apiKeyBody(revoked ? { revoked_at: "2026-10-14T12:00:00Z" } : {}),
            apiKeyBody({ id: SECOND_KEY_ID, public_id: "gsk_outra" }),
          ],
        }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        revoked = true;
        return NO_CONTENT();
      },
    });
    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));
    const keys = await section("Chaves de API");
    await waitFor(() => {
      expect(within(keys).getByRole("heading", { level: 2, name: "Chaves de API" })).toHaveFocus();
    });
    const other = within(keys).getByRole("button", { name: "Revogar a chave gsk_outra" });

    await user.click(other);
    await user.click(screen.getByRole("button", { name: "Cancelar" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(other).toHaveFocus();
  });

  // Falha genérica (5xx, timeout) com a mudança aplicada no servidor: o Revogar some na releitura e
  // o foco cairia no <body> (WCAG 2.4.3).
  it("500 com a lista já sem a chave: o foco vai para o título e a falha aparece", async () => {
    let settled = false;
    const { user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: settled ? [] : [apiKeyBody()] }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        settled = true;
        return problemResponse(500, "INTERNAL_ERROR");
      },
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));

    const keys = await section("Chaves de API");
    expect(await within(keys).findByRole("alert")).toBeVisible();
    await waitFor(() => {
      expect(within(keys).getByRole("heading", { level: 2, name: "Chaves de API" })).toHaveFocus();
    });
  });

  it("500 com a chave relida já revogada: o foco vai para o título, porque o Revogar sumiu", async () => {
    let settled = false;
    const { user } = setup({
      "GET /api/v1/api-keys": () =>
        jsonResponse({
          data: [apiKeyBody({ revoked_at: settled ? "2026-10-20T12:00:00Z" : null })],
        }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        settled = true;
        return problemResponse(500, "INTERNAL_ERROR");
      },
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));

    const keys = await section("Chaves de API");
    expect(await within(keys).findByRole("alert")).toBeVisible();
    await waitFor(() => {
      expect(within(keys).getByRole("heading", { level: 2, name: "Chaves de API" })).toHaveFocus();
    });
  });

  it("500 com a chave ainda na lista: o foco volta ao Revogar", async () => {
    const { user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: [apiKeyBody()] }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => problemResponse(500, "INTERNAL_ERROR"),
    });

    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));

    const keys = await section("Chaves de API");
    expect(await within(keys).findByRole("alert")).toBeVisible();
    expect(within(keys).getByRole("button", { name: "Revogar a chave gsk_7Hq2" })).toHaveFocus();
  });

  // WCAG 3.2: o destino do foco é decidido uma vez, na resposta. Uma releitura posterior da lista
  // (a pessoa volta de outra aba) não pode puxar o foco para o título sem ação dela.
  it("500 com a chave na lista: a releitura posterior não move o foco que a pessoa tirou", async () => {
    let lastUsedAt: string | null = null;
    const { queryClient, user } = setup({
      "GET /api/v1/api-keys": () =>
        jsonResponse({ data: [apiKeyBody({ last_used_at: lastUsedAt })] }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => problemResponse(500, "INTERNAL_ERROR"),
    });
    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    await user.click(screen.getByRole("button", { name: "Revogar chave" }));
    const keys = await section("Chaves de API");
    expect(await within(keys).findByRole("alert")).toBeVisible();
    const revoke = within(keys).getByRole("button", { name: "Revogar a chave gsk_7Hq2" });
    await waitFor(() => {
      expect(revoke).toHaveFocus();
    });

    revoke.blur();
    lastUsedAt = "2026-10-20T12:00:00Z";
    await queryClient.invalidateQueries({ queryKey: API_KEYS_QUERY_KEY });

    expect(await within(keys).findByText(/Último uso em/)).toBeVisible();
    expect(document.body).toHaveFocus();
  });

  // O navegador fechou o diálogo e devolveu o foco ao Revogar; o 204 tira o Revogar da lista, e o
  // destino que chega depois leva o foco ao título em vez do <body> (WCAG 2.4.3).
  it("fechado pelo navegador com a revogação em voo, sem reabrir: o 204 leva o foco ao título", async () => {
    const held = heldResponse();
    let settled = false;
    const { user } = setup({
      "GET /api/v1/api-keys": () =>
        jsonResponse({
          data: [apiKeyBody(settled ? { revoked_at: "2026-10-14T12:00:00Z" } : {})],
        }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        settled = true;
        return held.handler();
      },
    });
    const revoke = await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" });
    await user.click(revoke);
    const dialog = screen.getByRole("dialog", { name: "Revogar a chave gsk_7Hq2?" });
    await user.click(within(dialog).getByRole("button", { name: "Revogar chave" }));
    await waitFor(() => {
      expect(settled).toBe(true);
    });
    forceClose(dialog);
    expect(revoke).toHaveFocus();

    held.answer(NO_CONTENT());

    const keys = await section("Chaves de API");
    await waitFor(() => {
      expect(within(keys).getByRole("heading", { level: 2, name: "Chaves de API" })).toHaveFocus();
    });
  });

  // O diálogo só fecha com a lista relida, que decide o destino do foco; até lá, o botão diz que
  // a revogação segue em curso, para o diálogo não parecer travado.
  it("revogada (204) com a lista ainda sendo relida: o diálogo diz que está revogando", async () => {
    const relist = heldResponse();
    let revoked = false;
    const { user } = setup({
      "GET /api/v1/api-keys": () =>
        revoked ? relist.handler() : jsonResponse({ data: [apiKeyBody()] }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: () => {
        revoked = true;
        return NO_CONTENT();
      },
    });
    await user.click(await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" }));
    const dialog = screen.getByRole("dialog", { name: "Revogar a chave gsk_7Hq2?" });
    await user.click(within(dialog).getByRole("button", { name: "Revogar chave" }));

    expect(await within(dialog).findByRole("button", { name: "Revogando chave…" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    relist.answer(jsonResponse({ data: [apiKeyBody({ revoked_at: "2026-10-14T12:00:00Z" })] }));

    const keys = await section("Chaves de API");
    await waitFor(() => {
      expect(within(keys).getByRole("heading", { level: 2, name: "Chaves de API" })).toHaveFocus();
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("com a revogação em voo, o Esc não fecha; fechado pelo navegador, reabre e a falha aparece", async () => {
    const held = heldResponse();
    const { api, user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: [apiKeyBody()] }),
      [`DELETE /api/v1/api-keys/${KEY_ID}`]: held.handler,
    });
    const revoke = await screen.findByRole("button", { name: "Revogar a chave gsk_7Hq2" });
    await user.click(revoke);
    const dialog = screen.getByRole("dialog", { name: "Revogar a chave gsk_7Hq2?" });
    await user.click(within(dialog).getByRole("button", { name: "Revogar chave" }));
    await waitFor(() => {
      expect(sent(api.requests, `DELETE /api/v1/api-keys/${KEY_ID}`)).toHaveLength(1);
    });

    expect(escapeIsBlocked(dialog)).toBe(true);
    forceClose(dialog);
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(revoke);
    expect(screen.getByRole("dialog", { name: "Revogar a chave gsk_7Hq2?" })).toBeVisible();
    held.answer(problemResponse(503, "SERVICE_UNAVAILABLE"));

    expect(await within(await section("Chaves de API")).findByRole("alert")).toHaveTextContent(
      "O serviço está indisponível no momento. Tente de novo mais tarde.",
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(sent(api.requests, `DELETE /api/v1/api-keys/${KEY_ID}`)).toHaveLength(1);
  });
});

describe("Acesso: chave nova", () => {
  const created = {
    id: KEY_ID,
    public_id: "gsk_nova",
    token: `gsk_nova.${CANARY}`,
    scopes: ["runs:read"],
    expires_at: "2026-11-13T12:00:00Z",
  };

  async function openForm(user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> {
    await user.click(await screen.findByRole("button", { name: "Nova chave" }));
    return screen.getByRole("form", { name: "Nova chave de API" });
  }

  // "Nova chave" some quando o formulário abre, e o formulário some ao cancelar ou ao criar: sem
  // destino explícito, o foco cairia no <body> (WCAG 2.4.3).
  it("Nova chave leva o foco ao título do formulário", async () => {
    const { user } = setup();

    await openForm(user);

    expect(screen.getByRole("heading", { name: "Nova chave de API" })).toHaveFocus();
  });

  it("Cancelar fecha o formulário e devolve o foco a Nova chave", async () => {
    const { user } = setup();
    const form = await openForm(user);

    await user.click(within(form).getByRole("button", { name: "Cancelar" }));

    expect(screen.queryByRole("form", { name: "Nova chave de API" })).toBeNull();
    expect(screen.getByRole("button", { name: "Nova chave" })).toHaveFocus();
  });

  it("Já copiei devolve o foco a Nova chave", async () => {
    const { user } = setup({ "POST /api/v1/api-keys": () => jsonResponse(created, 201) });
    const form = await openForm(user);
    await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));
    const reveal = await section("Chave criada: gsk_nova");

    await user.click(within(reveal).getByRole("button", { name: "Já copiei" }));

    expect(screen.getByRole("button", { name: "Nova chave" })).toHaveFocus();
  });

  it("sem escopo e com validade fora da faixa, nada é enviado e o resumo aponta os dois", async () => {
    const { api, user } = setup({ "POST /api/v1/api-keys": () => jsonResponse(created, 201) });
    const form = await openForm(user);

    await user.clear(within(form).getByLabelText("Validade, em dias"));
    await user.type(within(form).getByLabelText("Validade, em dias"), "91");
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));

    const summary = await within(form).findByRole("alert");
    expect(summary).toHaveFocus();
    expect(
      within(summary).getByRole("link", { name: "Escopos: escolha pelo menos um escopo." }),
    ).toBeVisible();
    expect(
      within(summary).getByRole("link", {
        name: "Validade, em dias: informe um número inteiro de 1 a 90.",
      }),
    ).toBeVisible();
    expect(sent(api.requests, "POST /api/v1/api-keys")).toEqual([]);
  });

  it("cria com os escopos e a validade, mostra a chave uma vez e copia", async () => {
    const { api, user } = setup({ "POST /api/v1/api-keys": () => jsonResponse(created, 201) });
    const form = await openForm(user);

    await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));

    const reveal = await section("Chave criada: gsk_nova");
    expect(within(reveal).getByLabelText("Chave de API")).toHaveValue(created.token);
    expect(within(reveal).getByRole("heading", { name: "Chave criada: gsk_nova" })).toHaveFocus();
    const [post] = sent(api.requests, "POST /api/v1/api-keys");
    expect(await post?.json()).toEqual({ scopes: ["runs:read"], days: 30 });
    expect(post?.headers.get("X-CSRF-Token")).toBe(CSRF);

    await user.click(within(reveal).getByRole("button", { name: "Copiar chave" }));
    expect(await navigator.clipboard.readText()).toBe(created.token);
    expect(within(reveal).getByRole("status")).toHaveTextContent("Chave copiada.");
  });

  it("a falha ao copiar a chave sai na região assertiva", async () => {
    const { user } = setup({ "POST /api/v1/api-keys": () => jsonResponse(created, 201) });
    const form = await openForm(user);
    await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));
    const reveal = await section("Chave criada: gsk_nova");
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("negado"));

    await user.click(within(reveal).getByRole("button", { name: "Copiar chave" }));

    await waitFor(() => {
      expect(within(reveal).getByRole("alert")).toHaveTextContent(
        "Não foi possível copiar. Selecione o campo e copie à mão.",
      );
    });
    expect(within(reveal).getByRole("status")).toBeEmptyDOMElement();
  });

  it("o segredo não vai para o storage nem para o console e some com Já copiei", async () => {
    const { user, queryClient } = setup({
      "POST /api/v1/api-keys": () => jsonResponse(created, 201),
    });
    const form = await openForm(user);
    await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));
    const reveal = await section("Chave criada: gsk_nova");
    // O cache do TanStack não guarda a resposta do POST: o segredo vive só no estado da seção.
    await waitFor(() => {
      const cached = queryClient
        .getMutationCache()
        .getAll()
        .map((mutation) => mutation.state.data);
      expect(JSON.stringify(cached)).not.toContain(CANARY);
    });

    expect(JSON.stringify(Object.entries(localStorage))).not.toContain(CANARY);
    expect(JSON.stringify(Object.entries(sessionStorage))).not.toContain(CANARY);
    const consoleText = JSON.stringify(
      consoleCalls().map((call) => call.args),
      errorAsJson,
    );
    expect(consoleText).not.toContain(CANARY);

    await user.click(within(reveal).getByRole("button", { name: "Já copiei" }));
    expect(screen.queryByDisplayValue(created.token)).toBeNull();
  });

  it("o segredo some ao sair do Acesso e voltar", async () => {
    const { user, router } = setup({ "POST /api/v1/api-keys": () => jsonResponse(created, 201) });
    const form = await openForm(user);
    await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));
    await section("Chave criada: gsk_nova");

    await router.navigate("/historico");
    await screen.findByRole("heading", { level: 1, name: "Histórico" });
    await router.navigate("/acesso");
    await section("Chaves de API");

    expect(screen.queryByDisplayValue(created.token)).toBeNull();
    expect(document.body.innerHTML).not.toContain(CANARY);
  });

  it("sem login recente, pede para entrar de novo pelo provedor da sessão e voltar ao Acesso", async () => {
    const { user } = setup({
      "GET /api/v1/me": () => jsonResponse(meBody({ provider: "github" })),
      "POST /api/v1/api-keys": () => problemResponse(401, "REAUTH_REQUIRED"),
    });
    const form = await openForm(user);
    await user.click(within(form).getByLabelText("Ler arquivos (files:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));

    const prompt = await section("Entre de novo para confirmar");
    // A URL com as escolhas chega numa transição do roteador, logo depois do convite.
    await waitFor(() => {
      expect(within(prompt).getByRole("link", { name: "Entrar com GitHub" })).toHaveAttribute(
        "href",
        "/auth/login/github?return_to=%2Facesso%3Fnova_chave%3D1%26escopo%3Dfiles%253Aread%26dias%3D30&reauth=1",
      );
    });
    expect(within(prompt).queryByRole("link", { name: "Entrar com Google" })).toBeNull();
  });

  describe("volta do login com a chave nova", () => {
    const RESTORE_PATH = "/acesso?nova_chave=1&escopo=runs%3Aread&dias=7";

    it("o REAUTH ao criar leva escopos e dias no link de entrar", async () => {
      const { user } = setup({
        "GET /api/v1/me": () => jsonResponse(meBody({ provider: "github" })),
        "POST /api/v1/api-keys": () => problemResponse(401, "REAUTH_REQUIRED"),
      });
      const form = await openForm(user);
      await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
      await user.click(within(form).getByLabelText("Enviar arquivos (files:write)"));
      await user.clear(within(form).getByLabelText("Validade, em dias"));
      await user.type(within(form).getByLabelText("Validade, em dias"), "7");
      await user.click(within(form).getByRole("button", { name: "Criar chave" }));

      const prompt = await section("Entre de novo para confirmar");
      await waitFor(() => {
        expect(within(prompt).getByRole("link", { name: "Entrar com GitHub" })).toHaveAttribute(
          "href",
          "/auth/login/github?return_to=%2Facesso%3Fnova_chave%3D1%26escopo%3Dfiles%253Awrite%26escopo%3Druns%253Aread%26dias%3D7&reauth=1",
        );
      });
    });

    it("criar depois do REAUTH, sem sair da tela, tira as escolhas da URL", async () => {
      let reauth = true;
      const { user, router } = setup({
        "POST /api/v1/api-keys": () =>
          reauth ? problemResponse(401, "REAUTH_REQUIRED") : jsonResponse(created, 201),
      });
      const form = await openForm(user);
      await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
      await user.click(within(form).getByRole("button", { name: "Criar chave" }));
      await section("Entre de novo para confirmar");
      await waitFor(() => {
        expect(currentUrl(router)).toContain("nova_chave=1");
      });
      reauth = false;

      await user.click(within(form).getByRole("button", { name: "Criar chave" }));

      await section("Chave criada: gsk_nova");
      await waitFor(() => {
        expect(currentUrl(router)).toBe("/acesso");
      });
    });

    it("cancelar depois do REAUTH tira as escolhas da URL", async () => {
      const { user, router } = setup({
        "POST /api/v1/api-keys": () => problemResponse(401, "REAUTH_REQUIRED"),
      });
      const form = await openForm(user);
      await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
      await user.click(within(form).getByRole("button", { name: "Criar chave" }));
      await section("Entre de novo para confirmar");
      await waitFor(() => {
        expect(currentUrl(router)).toContain("nova_chave=1");
      });

      await user.click(within(form).getByRole("button", { name: "Cancelar" }));

      await waitFor(() => {
        expect(currentUrl(router)).toBe("/acesso");
      });
    });

    it("outro erro ao criar não grava as escolhas na URL", async () => {
      const { user, router } = setup({
        "POST /api/v1/api-keys": () => problemResponse(409, "STATE_CONFLICT"),
      });
      const form = await openForm(user);
      await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
      await user.click(within(form).getByRole("button", { name: "Criar chave" }));

      await within(form).findByRole("alert");
      expect(currentUrl(router)).toBe("/acesso");
    });

    it("na volta do login o formulário abre preenchido e a URL fica limpa", async () => {
      const { router } = setup({}, RESTORE_PATH);

      const form = await screen.findByRole("form", { name: "Nova chave de API" });
      expect(within(form).getByLabelText("Ver execuções (runs:read)")).toBeChecked();
      for (const checkbox of within(form).getAllByRole("checkbox")) {
        if (checkbox !== within(form).getByLabelText("Ver execuções (runs:read)")) {
          expect(checkbox).not.toBeChecked();
        }
      }
      expect(within(form).getByLabelText("Validade, em dias")).toHaveValue("7");
      expect(within(form).getByText(TEXT.account.keys.choicesKept)).toBeVisible();
      expect(form).toHaveAccessibleDescription(TEXT.account.keys.choicesKept);
      expect(screen.getByRole("heading", { name: "Nova chave de API" })).toHaveFocus();
      await waitFor(() => {
        expect(currentUrl(router)).toBe("/acesso");
      });
    });

    it("criar depois da volta não põe o segredo na URL", async () => {
      const { user, router } = setup(
        { "POST /api/v1/api-keys": () => jsonResponse(created, 201) },
        RESTORE_PATH,
      );
      const form = await screen.findByRole("form", { name: "Nova chave de API" });

      await user.click(within(form).getByRole("button", { name: "Criar chave" }));

      await section("Chave criada: gsk_nova");
      await waitFor(() => {
        expect(currentUrl(router)).not.toContain("nova_chave");
      });
      expect(currentUrl(router)).not.toContain(CANARY);
    });

    it("cancelar e abrir de novo traz o formulário vazio", async () => {
      const { user } = setup({}, RESTORE_PATH);
      const restored = await screen.findByRole("form", { name: "Nova chave de API" });
      await user.click(within(restored).getByRole("button", { name: "Cancelar" }));

      const form = await openForm(user);

      expect(within(form).getByLabelText("Ver execuções (runs:read)")).not.toBeChecked();
      expect(within(form).getByLabelText("Validade, em dias")).toHaveValue("30");
      expect(within(form).queryByText(TEXT.account.keys.choicesKept)).toBeNull();
      expect(form).not.toHaveAttribute("aria-describedby");
    });

    it("escopo desconhecido na URL não marca nada", async () => {
      setup({}, "/acesso?nova_chave=1&escopo=admin%3Aall&dias=999");

      const form = await screen.findByRole("form", { name: "Nova chave de API" });
      for (const checkbox of within(form).getAllByRole("checkbox")) {
        expect(checkbox).not.toBeChecked();
      }
      expect(within(form).getByLabelText("Validade, em dias")).toHaveValue("30");
    });

    it("não tem violações do axe com o formulário restaurado", async () => {
      const { container } = setup({}, RESTORE_PATH);

      await screen.findByRole("form", { name: "Nova chave de API" });

      expect(await axeViolations(container)).toEqual([]);
    });
  });

  it("no teto de chaves (409), cita os dois limites", async () => {
    const { user } = setup({
      "POST /api/v1/api-keys": () => problemResponse(409, "STATE_CONFLICT"),
    });
    const form = await openForm(user);
    await user.click(within(form).getByLabelText("Ler arquivos (files:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "A conta chegou ao limite de chaves: 5 ativas, ou 100 guardadas contando as revogadas e vencidas, que saem 30 dias depois do fim.",
    );
  });

  it("429 com Retry-After diz quanto esperar", async () => {
    const { user } = setup({
      "POST /api/v1/api-keys": () =>
        problemResponse(429, "RATE_LIMITED", { headers: { "Retry-After": "30" } }),
    });
    const form = await openForm(user);
    await user.click(within(form).getByLabelText("Ler arquivos (files:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "Muitos pedidos em pouco tempo. Aguarde um pouco e tente de novo. Tente de novo em 30 s.",
    );
  });

  it("o resumo de erros fica um nível abaixo do título do formulário (h3 → h4)", async () => {
    const { user } = setup();
    const form = await openForm(user);

    await user.click(within(form).getByRole("button", { name: "Criar chave" }));

    const summary = await within(form).findByRole("alert");
    expect(
      within(summary).getByRole("heading", {
        level: 4,
        name: "Corrija os itens abaixo antes de continuar.",
      }),
    ).toBeVisible();
  });

  it.each([
    ["REAUTH_REQUIRED", 401, "Entre de novo para confirmar"],
    ["TERMS_NOT_ACCEPTED", 403, "Aceite os termos para continuar"],
  ] as const)(
    "o aviso de %s fica um nível abaixo do título do formulário (h3 → h4)",
    async (code, status, title) => {
      const { user } = setup({ "POST /api/v1/api-keys": () => problemResponse(status, code) });
      const form = await openForm(user);
      await user.click(within(form).getByLabelText("Ler arquivos (files:read)"));
      await user.click(within(form).getByRole("button", { name: "Criar chave" }));

      const notice = await section(title);
      expect(within(notice).getByRole("heading", { level: 4, name: title })).toBeVisible();
    },
  );

  it("não tem violações do axe com a lista, o formulário e a chave criada", async () => {
    const { container, user } = setup({
      "GET /api/v1/api-keys": () => jsonResponse({ data: [apiKeyBody()] }),
      "POST /api/v1/api-keys": () => jsonResponse(created, 201),
    });
    const form = await openForm(user);
    expect(await axeViolations(container)).toEqual([]);

    await user.click(within(form).getByLabelText("Ver execuções (runs:read)"));
    await user.click(within(form).getByRole("button", { name: "Criar chave" }));
    await section("Chave criada: gsk_nova");
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("Acesso: excluir conta", () => {
  async function openDialog(user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> {
    await user.click(
      within(await section("Excluir conta")).getByRole("button", { name: "Excluir conta…" }),
    );
    return screen.getByRole("dialog", { name: "Excluir a conta?" });
  }

  it("sem a frase, a confirmação fica ativa; confirmar não envia e leva o foco ao campo com o erro", async () => {
    const { api, user } = setup({ "DELETE /api/v1/me": () => new Response(null, { status: 202 }) });
    const dialog = await openDialog(user);
    const phrase = within(dialog).getByLabelText("Digite “excluir minha conta”");
    expect(phrase).toHaveFocus();

    // Padrão GOV.UK: o botão não se diz indisponível; a validação acontece ao confirmar.
    const confirm = within(dialog).getByRole("button", { name: "Excluir conta" });
    expect(confirm).not.toHaveAttribute("aria-disabled", "true");
    await user.click(confirm);

    expect(phrase).toHaveFocus();
    expect(phrase).toHaveAttribute("aria-invalid", "true");
    expect(phrase).toHaveAccessibleDescription(
      "Erro: A frase não confere. Digite “excluir minha conta” para confirmar.",
    );
    expect(confirm).not.toHaveAttribute("aria-disabled", "true");
    expect(sent(api.requests, "DELETE /api/v1/me")).toEqual([]);
  });

  it("o erro da frase some quando a frase passa a conferir", async () => {
    const { user } = setup({ "DELETE /api/v1/me": () => new Response(null, { status: 202 }) });
    const dialog = await openDialog(user);
    const phrase = within(dialog).getByLabelText("Digite “excluir minha conta”");
    await user.type(phrase, "excluir");
    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));
    expect(phrase).toHaveAttribute("aria-invalid", "true");

    await user.type(phrase, " minha cont");
    expect(phrase).toHaveAttribute("aria-invalid", "true");
    await user.type(phrase, "a");

    expect(phrase).not.toHaveAttribute("aria-invalid");
    expect(within(dialog).queryByText(/A frase não confere\./)).toBeNull();
  });

  it("frase errada: confirmar mostra o erro no campo, com o foco nele, e nada é enviado", async () => {
    const { api, user } = setup({ "DELETE /api/v1/me": () => new Response(null, { status: 202 }) });
    const dialog = await openDialog(user);
    const phrase = within(dialog).getByLabelText("Digite “excluir minha conta”");
    await user.type(phrase, "excluir minha conta.");
    const atFocus = recordDescriptionOnFocus(phrase);

    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));

    expect(phrase).toHaveFocus();
    // O erro já está no DOM e ligado ao campo quando o foco chega, e não só depois do render.
    expect(atFocus.descriptions).toEqual([
      expect.stringContaining("A frase não confere.") as unknown,
    ]);
    expect(phrase).toHaveAttribute("aria-invalid", "true");
    expect(phrase).toHaveAccessibleDescription(
      "Erro: A frase não confere. Digite “excluir minha conta” para confirmar.",
    );
    expect(sent(api.requests, "DELETE /api/v1/me")).toEqual([]);
  });

  it("Cancelar devolve o foco a Excluir conta…", async () => {
    const { user } = setup();
    const dialog = await openDialog(user);

    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(
      within(await section("Excluir conta")).getByRole("button", { name: "Excluir conta…" }),
    ).toHaveFocus();
  });

  it("o erro da frase some ao cancelar e reabrir o diálogo", async () => {
    const { user } = setup({ "DELETE /api/v1/me": () => new Response(null, { status: 202 }) });
    const dialog = await openDialog(user);
    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));
    expect(within(dialog).getByText(/A frase não confere\./)).toBeVisible();

    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));
    const reopened = await openDialog(user);

    expect(within(reopened).queryByText(/A frase não confere\./)).toBeNull();
    expect(within(reopened).getByLabelText("Digite “excluir minha conta”")).not.toHaveAttribute(
      "aria-invalid",
    );
  });

  it("com a frase, exclui (202), encerra a sessão local e mostra a exclusão pedida", async () => {
    const { api, user, router } = setup({
      "DELETE /api/v1/me": () => new Response(null, { status: 202 }),
    });
    const dialog = await openDialog(user);

    await user.type(
      within(dialog).getByLabelText("Digite “excluir minha conta”"),
      " Excluir Minha Conta ",
    );
    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));

    await expectHeadingFocused("Exclusão pedida");
    expect(currentUrl(router)).toBe("/conta-excluida");
    expect(sent(api.requests, "DELETE /api/v1/me")[0]?.headers.get("X-CSRF-Token")).toBe(CSRF);
    expect(screen.getByText(/apagados em até 24 horas/)).toBeVisible();
  });

  it("sem login recente, fecha o diálogo e pede para entrar de novo", async () => {
    const { user } = setup({ "DELETE /api/v1/me": () => problemResponse(401, "REAUTH_REQUIRED") });
    const dialog = await openDialog(user);
    await user.type(
      within(dialog).getByLabelText("Digite “excluir minha conta”"),
      "excluir minha conta",
    );
    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));

    const prompt = await section("Entre de novo para confirmar");
    expect(within(prompt).getByRole("link", { name: "Entrar com Google" })).toHaveAttribute(
      "href",
      "/auth/login/google?return_to=%2Facesso&reauth=1",
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("outra falha aparece em texto literal", async () => {
    const { user } = setup({
      "DELETE /api/v1/me": () => problemResponse(503, "SERVICE_UNAVAILABLE"),
    });
    const dialog = await openDialog(user);
    await user.type(
      within(dialog).getByLabelText("Digite “excluir minha conta”"),
      "excluir minha conta",
    );
    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));

    expect(await within(await section("Excluir conta")).findByRole("alert")).toHaveTextContent(
      "O serviço está indisponível no momento. Tente de novo mais tarde.",
    );
  });

  it("com a exclusão em voo, o Esc não fecha; fechado pelo navegador, reabre e a falha aparece", async () => {
    const held = heldResponse();
    const { api, user } = setup({ "DELETE /api/v1/me": held.handler });
    const dialog = await openDialog(user);
    await user.type(
      within(dialog).getByLabelText("Digite “excluir minha conta”"),
      "excluir minha conta",
    );
    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));
    await waitFor(() => {
      expect(sent(api.requests, "DELETE /api/v1/me")).toHaveLength(1);
    });

    // Só o pedido em curso bloqueia a confirmação.
    expect(within(dialog).getByRole("button", { name: "Excluindo…" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    expect(escapeIsBlocked(dialog)).toBe(true);
    forceClose(dialog);
    expect(screen.queryByRole("dialog")).toBeNull();
    const reopened = await openDialog(user);
    expect(reopened).toBeVisible();
    held.answer(problemResponse(503, "SERVICE_UNAVAILABLE"));

    expect(await within(await section("Excluir conta")).findByRole("alert")).toHaveTextContent(
      "O serviço está indisponível no momento. Tente de novo mais tarde.",
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(sent(api.requests, "DELETE /api/v1/me")).toHaveLength(1);
  });

  it("não tem violações do axe com o diálogo aberto", async () => {
    const { container, user } = setup();
    await openDialog(user);

    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("Acesso: seus dados", () => {
  const EXPORTED = {
    generated_at: "2026-11-28T12:00:00Z",
    account: { id: "5f0c7c1a-2b3d-4e5f-8a9b-0c1d2e3f4a5b", display_name: "Ana" },
    runs: [],
  };
  const saved: { name: string; blob: Blob }[] = [];
  const createObjectURL = vi.fn((blob: Blob) => {
    saved.push({ name: "", blob });
    return `blob:fake-${String(saved.length)}`;
  });
  const revokeObjectURL = vi.fn();

  beforeEach(() => {
    saved.length = 0;
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL, revokeObjectURL }));
    // O jsdom não baixa arquivos: o clique no link só registra o nome pedido.
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      const last = saved.at(-1);
      if (last !== undefined) {
        last.name = this.download;
      }
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    createObjectURL.mockClear();
    revokeObjectURL.mockClear();
  });

  it("baixa o JSON da conta", async () => {
    const { api, user } = setup({ "GET /api/v1/me/export": () => jsonResponse(EXPORTED) });

    await user.click(
      within(await section("Seus dados")).getByRole("button", {
        name: "Baixar meus dados (JSON)",
      }),
    );

    await waitFor(() => {
      expect(revokeObjectURL).toHaveBeenCalledWith("blob:fake-1");
    });
    const [file] = saved;
    expect(file?.name).toBe("goblinshift-conta.json");
    expect(file?.blob.type).toBe("application/json");
    expect(JSON.parse((await file?.blob.text()) ?? "")).toEqual(EXPORTED);
    expect(sent(api.requests, "GET /api/v1/me/export")).toHaveLength(1);
  });

  it("enquanto prepara, o botão fica ocupado e não repete o pedido", async () => {
    const held = heldResponse();
    const { api, user } = setup({ "GET /api/v1/me/export": held.handler });
    const region = await section("Seus dados");

    await user.click(within(region).getByRole("button", { name: "Baixar meus dados (JSON)" }));

    const busy = await within(region).findByRole("button", { name: "Preparando…" });
    expect(busy).toHaveAttribute("aria-busy", "true");
    expect(busy).toHaveAttribute("aria-disabled", "true");
    await user.click(busy);
    held.answer(jsonResponse(EXPORTED));
    const ready = await within(region).findByRole("button", { name: "Baixar meus dados (JSON)" });
    expect(ready).not.toHaveAttribute("aria-busy", "true");
    expect(sent(api.requests, "GET /api/v1/me/export")).toHaveLength(1);
  });

  it("pede login recente no REAUTH_REQUIRED", async () => {
    const { user } = setup({
      "GET /api/v1/me/export": () => problemResponse(401, "REAUTH_REQUIRED"),
    });

    await user.click(
      within(await section("Seus dados")).getByRole("button", {
        name: "Baixar meus dados (JSON)",
      }),
    );

    const prompt = await section("Entre de novo para confirmar");
    expect(within(prompt).getByRole("link", { name: "Entrar com Google" })).toHaveAttribute(
      "href",
      "/auth/login/google?return_to=%2Facesso&reauth=1",
    );
    expect(createObjectURL).not.toHaveBeenCalled();
  });
});

describe("Acesso: avisa as outras abas ao encerrar a sessão", () => {
  /** O Acesso numa aba com o canal da sessão, e as mensagens que chegam a outra aba da origem. */
  function setupTabs(handlers: Readonly<Record<string, Handler>>) {
    const create = fakeChannelNetwork();
    const tab = openSessionChannel(create);
    const other = openSessionChannel(create);
    if (tab === null || other === null) {
      throw new Error("canal falso não abriu");
    }
    return { ...setup(handlers, "/acesso", tab), messages: receivedBy(other) };
  }

  it("sair avisa as outras abas", async () => {
    const { user, router, messages } = setupTabs({ "POST /auth/logout": NO_CONTENT });

    await user.click(within(await section("Sessão")).getByRole("button", { name: "Sair" }));

    await waitFor(() => {
      expect(messages).toEqual([{ type: "signed-out" }]);
    });
    await waitFor(() => {
      expect(currentUrl(router)).toBe("/");
    });
  });

  it("sair de todos avisa as outras abas", async () => {
    const { user, messages } = setupTabs({ "POST /auth/logout-all": NO_CONTENT });

    await user.click(
      within(await section("Sessão")).getByRole("button", {
        name: "Sair de todos os dispositivos",
      }),
    );
    await user.click(screen.getByRole("button", { name: "Sair de todos e revogar as chaves" }));

    await waitFor(() => {
      expect(messages).toEqual([{ type: "signed-out" }]);
    });
  });

  it("excluir a conta avisa as outras abas", async () => {
    const { user, messages } = setupTabs({
      "DELETE /api/v1/me": () => new Response(null, { status: 202 }),
    });
    await user.click(
      within(await section("Excluir conta")).getByRole("button", { name: "Excluir conta…" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Excluir a conta?" });

    await user.type(
      within(dialog).getByLabelText("Digite “excluir minha conta”"),
      "excluir minha conta",
    );
    await user.click(within(dialog).getByRole("button", { name: "Excluir conta" }));

    await expectHeadingFocused("Exclusão pedida");
    await waitFor(() => {
      expect(messages).toEqual([{ type: "signed-out" }]);
    });
  });

  it("sair que falha não avisa as outras abas", async () => {
    const { user, messages } = setupTabs({
      "POST /auth/logout": () => problemResponse(403, "CSRF_FAILED"),
    });

    await user.click(within(await section("Sessão")).getByRole("button", { name: "Sair" }));

    await waitFor(() => {
      expect(filledAlerts()).toHaveLength(1);
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(messages).toEqual([]);
  });
});
