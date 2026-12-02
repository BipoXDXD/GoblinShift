import { defaultScheduler, InfiniteQueryObserver, notifyManager } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, onTestFinished, vi } from "vitest";

import { createAppQueryClient } from "../app/queryClient";
import { ANNOUNCE_DELAY_MS } from "../components/a11y/LiveRegion";
import { untilFakeClock, installAnnounceClock } from "../test/announceClock";
import { appRoutes, preloadRoutes } from "../test/appRoutes";
import { axeViolations } from "../test/axe";
import { fakeApi, jsonResponse, problemResponse, runBody } from "../test/fakeApi";
import { expectHeadingFocused } from "../test/focus";
import { renderRoutes } from "../test/renderRoutes";
import { meBody } from "../test/account";

await preloadRoutes("/historico", "/execucoes/id");

const RUN_A = "0b9c3c1e-7f62-4d1c-9a49-0d6f5d0b8f3a";
const RUN_B = "1c8d4e2f-0000-4000-8000-0000000000bb";
const RUN_C = "2d9e5f30-0000-4000-8000-0000000000cc";

type Handler = (request: Request) => Response | Promise<Response> | null;

function page(runs: readonly Record<string, unknown>[], nextCursor: string | null = null) {
  return jsonResponse({ data: runs, next_cursor: nextCursor });
}

function setup(runs: Handler, path = "/historico") {
  const api = fakeApi({ "GET /api/v1/runs": runs });
  const view = renderRoutes({ routes: appRoutes(api.client), path, client: api.client });
  return { ...view, api, user: userEvent.setup() };
}

/** Caminho e query de cada GET /runs, na ordem. */
function listCalls(requests: readonly Request[]): string[] {
  return requests
    .map((request) => new URL(request.url))
    .filter((url) => url.pathname === "/api/v1/runs")
    .map((url) => `${url.pathname}${url.search}`);
}

/** Quantos GET /me a tela fez. */
function meCalls(requests: readonly Request[]): number {
  return requests.filter((request) => new URL(request.url).pathname === "/api/v1/me").length;
}

describe("Histórico", () => {
  it("abre com o foco no título e lista as execuções com estado e link", async () => {
    const { api } = setup(() =>
      page([
        runBody({ id: RUN_A, status: "succeeded" }),
        runBody({ id: RUN_B, recipe_id: "image-forge", status: "failed" }),
      ]),
    );

    await expectHeadingFocused("Histórico");
    const list = await screen.findByRole("list", { name: "Execuções" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(
      within(rows[0] ?? list).getByRole("link", { name: /^CSV Janitor, criada em / }),
    ).toHaveAttribute("href", `/execucoes/${RUN_A}`);
    expect(rows[0]).toHaveTextContent("Concluída");
    expect(
      within(rows[1] ?? list).getByRole("link", { name: /^Image Forge, criada em / }),
    ).toHaveAttribute("href", `/execucoes/${RUN_B}`);
    expect(rows[1]).toHaveTextContent("Falhou");
    expect(listCalls(api.requests)).toEqual(["/api/v1/runs?limit=25"]);
  });

  it("sem execuções e sem filtros, mostra o estado vazio sem os filtros", async () => {
    setup(() => page([]));

    expect(await screen.findByRole("heading", { name: "Nenhuma execução ainda" })).toBeVisible();
    // Rotação estável: o Histórico vazio cai sempre na Jade.
    expect(screen.getByRole("img", { name: /^Jade, / })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Escolher uma receita na Oficina" })).toHaveAttribute(
      "href",
      "/",
    );
    expect(screen.queryByText("Filtros")).toBeNull();
  });

  it("com filtros e nenhum resultado, oferece limpar os filtros", async () => {
    setup(() => page([]), "/historico?estado=failed");

    expect(
      await screen.findByRole("heading", { name: "Nenhuma execução com esses filtros" }),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Limpar filtros" })).toHaveAttribute(
      "href",
      "/historico",
    );
  });

  it("filtros válidos da URL vão para a API e aparecem no formulário aberto", async () => {
    const { api } = setup(
      () => page([runBody({ id: RUN_A, recipe_id: "image-forge", status: "failed" })]),
      "/historico?receita=image-forge&estado=failed&periodo=7d",
    );

    await screen.findByRole("list", { name: "Execuções" });
    expect(listCalls(api.requests)).toEqual([
      "/api/v1/runs?limit=25&recipe_id=image-forge&status=failed&created_from=2026-10-07T12%3A00%3A00.000Z",
    ]);
    expect(screen.getByText("Filtros").closest("details")).toHaveAttribute("open");
    expect(screen.getByLabelText("Receita")).toHaveValue("image-forge");
    expect(screen.getByLabelText("Estado")).toHaveValue("failed");
    expect(screen.getByLabelText("Período")).toHaveValue("7d");
  });

  it("parâmetro forjado na URL não chega à API", async () => {
    const { api } = setup(
      () => page([runBody()]),
      "/historico?estado=hacked&receita=..%2Fadmin&periodo=1y&limit=1000&cursor=x",
    );

    await screen.findByRole("list", { name: "Execuções" });
    expect(listCalls(api.requests)).toEqual(["/api/v1/runs?limit=25"]);
  });

  it("aplicar os filtros grava a URL e pede a lista filtrada", async () => {
    const { api, user } = setup(() => page([runBody()]));
    await screen.findByRole("list", { name: "Execuções" });

    await user.click(screen.getByText("Filtros"));
    await user.selectOptions(screen.getByLabelText("Estado"), "Falhou");
    await user.selectOptions(screen.getByLabelText("Receita"), "Downloads Detox");
    await user.click(screen.getByRole("button", { name: "Aplicar filtros" }));

    await waitFor(() => {
      expect(listCalls(api.requests)).toEqual([
        "/api/v1/runs?limit=25",
        "/api/v1/runs?limit=25&recipe_id=downloads-detox&status=failed",
      ]);
    });
    // A lista filtrada vem da URL (fonte da verdade); o formulário recriado mostra os filtros.
    expect(await screen.findByRole("link", { name: "Limpar filtros" })).toHaveAttribute(
      "href",
      "/historico",
    );
    expect(screen.getByLabelText("Estado")).toHaveValue("failed");
  });

  // Aplicar ou limpar recria o formulário com o foco dentro (WCAG 2.4.3), e a lista nova chega
  // sem aviso (4.1.3): o foco volta ao título e a região de status diz o que veio.
  describe("depois de aplicar ou limpar os filtros", () => {
    async function applyFailedFilter(user: ReturnType<typeof userEvent.setup>): Promise<void> {
      await screen.findByRole("list", { name: "Execuções" });
      await user.click(screen.getByText("Filtros"));
      await user.selectOptions(screen.getByLabelText("Estado"), "Falhou");
      await user.click(screen.getByRole("button", { name: "Aplicar filtros" }));
    }

    async function announced(message: string): Promise<void> {
      await waitFor(() => {
        expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(message);
      });
    }

    it("aplicar leva o foco ao título", async () => {
      const { user } = setup(() => page([runBody()]));

      await applyFailedFilter(user);

      await expectHeadingFocused("Histórico");
    });

    it("aplicar anuncia quantas execuções vieram com os filtros", async () => {
      const { user } = setup(() => page([runBody({ status: "failed" })]));

      await applyFailedFilter(user);

      await announced("1 execução com esses filtros.");
    });

    it("aplicar sem resultado anuncia que nada veio", async () => {
      const { user } = setup((request) =>
        new URL(request.url).searchParams.has("status") ? page([]) : page([runBody()]),
      );

      await applyFailedFilter(user);

      await announced("Nenhuma execução com esses filtros.");
    });

    it("com mais páginas, o anúncio diz que há mais para carregar", async () => {
      const { user } = setup(() =>
        page([runBody({ id: RUN_A }), runBody({ id: RUN_B })], "pagina-2"),
      );

      await applyFailedFilter(user);

      await announced("As 2 execuções mais recentes com esses filtros; há mais para carregar.");
    });

    it("com uma só execução e mais páginas, o anúncio fica no singular", async () => {
      const { user } = setup(() => page([runBody({ id: RUN_A })], "pagina-2"));

      await applyFailedFilter(user);

      await announced("A execução mais recente com esses filtros; há mais para carregar.");
    });

    it("limpar leva o foco ao título", async () => {
      const { user } = setup(() => page([runBody()]), "/historico?estado=failed");

      await user.click(await screen.findByRole("link", { name: "Limpar filtros" }));

      await expectHeadingFocused("Histórico");
    });

    it("limpar anuncia quantas execuções a lista tem", async () => {
      const { user } = setup(
        () => page([runBody({ id: RUN_A }), runBody({ id: RUN_B })]),
        "/historico?estado=failed",
      );

      await user.click(await screen.findByRole("link", { name: "Limpar filtros" }));

      await announced("2 execuções.");
    });
  });

  describe("Carregar mais (cursor)", () => {
    it("segue o cursor com os mesmos filtros e acrescenta as linhas", async () => {
      const { api, user } = setup(
        (request) =>
          new URL(request.url).searchParams.get("cursor") === "pagina-2"
            ? page([runBody({ id: RUN_B, status: "canceled" })])
            : page([runBody({ id: RUN_A })], "pagina-2"),
        "/historico?estado=queued",
      );

      await user.click(await screen.findByRole("button", { name: "Carregar mais" }));

      await waitFor(() => {
        expect(screen.getAllByRole("listitem")).toHaveLength(2);
      });
      expect(listCalls(api.requests)).toEqual([
        "/api/v1/runs?limit=25&status=queued",
        "/api/v1/runs?limit=25&status=queued&cursor=pagina-2",
      ]);
      await waitFor(() => {
        expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(
          "Mais 1 execução na lista.",
        );
      });
      expect(screen.queryByRole("button", { name: "Carregar mais" })).toBeNull();
    });

    it("cursor vencido (400) recomeça a lista do início e avisa", async () => {
      const { api, user } = setup((request) =>
        new URL(request.url).searchParams.has("cursor")
          ? problemResponse(400, "BAD_REQUEST")
          : page([runBody({ id: RUN_A })], "vencido"),
      );

      await user.click(await screen.findByRole("button", { name: "Carregar mais" }));

      await waitFor(() => {
        expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(
          "A lista voltou ao início, porque a página seguinte expirou.",
        );
      });
      expect(listCalls(api.requests)).toEqual([
        "/api/v1/runs?limit=25",
        "/api/v1/runs?limit=25&cursor=vencido",
        "/api/v1/runs?limit=25",
      ]);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.getAllByRole("listitem")).toHaveLength(1);
    });

    it("outra falha na página seguinte mantém a lista e mostra o erro", async () => {
      const { user } = setup((request) =>
        new URL(request.url).searchParams.has("cursor")
          ? problemResponse(503, "SERVICE_UNAVAILABLE")
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );

      await user.click(await screen.findByRole("button", { name: "Carregar mais" }));

      expect(await screen.findByRole("alert")).toHaveTextContent(/indisponível/);
      expect(screen.getAllByRole("listitem")).toHaveLength(1);
      expect(screen.getByRole("button", { name: "Carregar mais" })).toBeVisible();
    });

    it("sessão que termina na página seguinte vira o convite e mantém a lista", async () => {
      const { user } = setup((request) =>
        new URL(request.url).searchParams.has("cursor")
          ? problemResponse(401, "AUTHENTICATION_REQUIRED")
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );

      await user.click(await screen.findByRole("button", { name: "Carregar mais" }));

      const notice = await screen.findByRole("region", { name: "Entre para continuar" });
      expect(notice).toBeVisible();
      expect(screen.queryByRole("alert")).toBeNull();
      // O convite traz a própria lista de provedores; a lista de execuções segue com a linha.
      const rows = screen.getAllByRole("listitem").filter((item) => !notice.contains(item));
      expect(rows).toHaveLength(1);
    });

    it("na última página, o foco vai para a primeira linha nova e o fim da lista é anunciado", async () => {
      const { user } = setup((request) =>
        new URL(request.url).searchParams.get("cursor") === "pagina-2"
          ? page([
              runBody({ id: RUN_B, recipe_id: "image-forge" }),
              runBody({ id: RUN_C, recipe_id: "downloads-detox" }),
            ])
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );

      await user.click(await screen.findByRole("button", { name: "Carregar mais" }));

      await waitFor(() => {
        expect(screen.getByRole("link", { name: /^Image Forge, criada em / })).toHaveFocus();
      });
      await waitFor(() => {
        expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(
          "Mais 2 execuções na lista. Fim da lista.",
        );
      });
    });

    it("numa página do meio, o foco vai para a primeira linha nova, sem anunciar o fim", async () => {
      const { user } = setup((request) =>
        new URL(request.url).searchParams.get("cursor") === "pagina-2"
          ? page([runBody({ id: RUN_B, recipe_id: "image-forge" })], "pagina-3")
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );

      await user.click(await screen.findByRole("button", { name: "Carregar mais" }));

      await waitFor(() => {
        expect(screen.getByRole("link", { name: /^Image Forge, criada em / })).toHaveFocus();
      });
      await waitFor(() => {
        expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(
          /^Mais 1 execução na lista\.$/,
        );
      });
      expect(screen.getByRole("button", { name: "Carregar mais" })).toBeVisible();
    });

    it("anuncia só depois de o foco chegar à linha, com a região vazia no meio", async () => {
      setup((request) =>
        new URL(request.url).searchParams.get("cursor") === "pagina-2"
          ? page([runBody({ id: RUN_B, recipe_id: "image-forge" })])
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );
      const loadMore = await screen.findByRole("button", { name: "Carregar mais" });
      installAnnounceClock();

      fireEvent.click(loadMore);
      await untilFakeClock(() => {
        expect(screen.getByRole("link", { name: /^Image Forge, criada em / })).toHaveFocus();
      });

      // O foco interrompe a fala pendente em alguns leitores: o fim da lista vem depois dele.
      expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(/^$/);
      act(() => {
        vi.advanceTimersByTime(ANNOUNCE_DELAY_MS - 1);
      });
      expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(/^$/);
      act(() => {
        vi.advanceTimersByTime(1);
      });
      expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(
        "Mais 1 execução na lista. Fim da lista.",
      );
    });

    it("dois Carregar mais dentro do atraso anunciam só a última carga", async () => {
      setup((request) => {
        const cursor = new URL(request.url).searchParams.get("cursor");
        if (cursor === "pagina-2") {
          return page([runBody({ id: RUN_B, recipe_id: "image-forge" })], "pagina-3");
        }
        if (cursor === "pagina-3") {
          return page([runBody({ id: RUN_C, recipe_id: "downloads-detox" })]);
        }
        return page([runBody({ id: RUN_A })], "pagina-2");
      });
      const loadMore = await screen.findByRole("button", { name: "Carregar mais" });
      installAnnounceClock();

      fireEvent.click(loadMore);
      await untilFakeClock(() => {
        expect(screen.getByRole("link", { name: /^Image Forge, criada em / })).toHaveFocus();
      });
      act(() => {
        vi.advanceTimersByTime(ANNOUNCE_DELAY_MS / 2);
      });
      fireEvent.click(screen.getByRole("button", { name: "Carregar mais" }));
      await untilFakeClock(() => {
        expect(screen.getByRole("link", { name: /^Downloads Detox, criada em / })).toHaveFocus();
      });

      // O prazo da primeira carga vence aqui: a contagem velha não pode entrar na região.
      act(() => {
        vi.advanceTimersByTime(ANNOUNCE_DELAY_MS / 2);
      });
      expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(/^$/);
      act(() => {
        vi.advanceTimersByTime(ANNOUNCE_DELAY_MS / 2);
      });
      expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(
        /^Mais 1 execução na lista\. Fim da lista\.$/,
      );
    });

    it("sair da tela antes do atraso descarta o anúncio pendente", async () => {
      const { queryClient, unmount } = setup((request) =>
        new URL(request.url).searchParams.get("cursor") === "pagina-2"
          ? page([runBody({ id: RUN_B, recipe_id: "image-forge" })])
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );
      const loadMore = await screen.findByRole("button", { name: "Carregar mais" });
      installAnnounceClock();
      fireEvent.click(loadMore);
      await untilFakeClock(() => {
        expect(screen.getByRole("link", { name: /^Image Forge, criada em / })).toHaveFocus();
      });

      unmount();
      // Sem as consultas, o único relógio que poderia sobrar é o do anúncio.
      queryClient.clear();

      expect(vi.getTimerCount()).toBe(0);
      expect(() => {
        vi.advanceTimersByTime(ANNOUNCE_DELAY_MS);
      }).not.toThrow();
    });

    it("resposta da paginação após sair da tela não agenda outro anúncio", async () => {
      const observerClass: { prototype: Pick<InfiniteQueryObserver, "fetchNextPage"> } =
        InfiniteQueryObserver;
      const fetchNextPage = vi.spyOn(observerClass.prototype, "fetchNextPage");
      onTestFinished(() => {
        fetchNextPage.mockRestore();
      });
      let resolvePage: (response: Response) => void = () => undefined;
      const secondPage = new Promise<Response>((resolve) => {
        resolvePage = resolve;
      });
      const { api, queryClient, unmount } = setup((request) =>
        new URL(request.url).searchParams.get("cursor") === "pagina-2"
          ? secondPage
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );
      const loadMore = await screen.findByRole("button", { name: "Carregar mais" });
      installAnnounceClock();
      fireEvent.click(loadMore);
      await untilFakeClock(() => {
        expect(listCalls(api.requests)).toEqual([
          "/api/v1/runs?limit=25",
          "/api/v1/runs?limit=25&cursor=pagina-2",
        ]);
      });
      const fetch = fetchNextPage.mock.results[0];
      if (fetch?.type !== "return") {
        throw new Error("O clique deveria iniciar a segunda página.");
      }

      unmount();
      await act(async () => {
        resolvePage(page([runBody({ id: RUN_B })]));
        await fetch.value;
      });
      queryClient.clear();
      expect(vi.getTimerCount()).toBe(0);
    });

    it("última página vazia leva o foco à última linha da lista", async () => {
      const { user } = setup((request) =>
        new URL(request.url).searchParams.get("cursor") === "pagina-2"
          ? page([])
          : page([runBody({ id: RUN_A })], "pagina-2"),
      );

      await user.click(await screen.findByRole("button", { name: "Carregar mais" }));

      await waitFor(() => {
        expect(screen.getByRole("link", { name: /^CSV Janitor, criada em / })).toHaveFocus();
      });
      await waitFor(() => {
        expect(within(screen.getByRole("main")).getByRole("status")).toHaveTextContent(
          "Não há mais execuções. Fim da lista.",
        );
      });
    });
  });

  it("falha da primeira página aparece com texto próprio", async () => {
    setup(() => problemResponse(503, "SERVICE_UNAVAILABLE"));

    expect(await screen.findByRole("alert")).toHaveTextContent(/indisponível/);
  });

  it("sem login, convida a entrar e volta para o Histórico com os filtros", async () => {
    setup(() => problemResponse(401, "AUTHENTICATION_REQUIRED"), "/historico?estado=failed");

    const prompt = await screen.findByRole("region", { name: "Entre para continuar" });
    expect(within(prompt).getByRole("link", { name: "Entrar com Google" })).toHaveAttribute(
      "href",
      "/auth/login/google?return_to=%2Fhistorico%3Festado%3Dfailed",
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });

  // O QueryClient do app (useMe.ts, accountCache.ts): a sessão que acaba no meio da tela leva junto
  // as execuções da conta anterior.
  describe("401 numa leitura com a lista na tela", () => {
    /** Com `meToo`, o /me também passa a dar 401 (a sessão acabou de verdade). */
    function expireSession({ meToo = false } = {}) {
      let expired = false;
      const api = fakeApi({
        "GET /api/v1/runs": () =>
          expired
            ? problemResponse(401, "AUTHENTICATION_REQUIRED")
            : page([runBody({ id: RUN_A })]),
        ...(meToo
          ? {
              "GET /api/v1/me": () =>
                expired ? problemResponse(401, "AUTHENTICATION_REQUIRED") : jsonResponse(meBody()),
            }
          : {}),
      });
      const queryClient = createAppQueryClient();
      renderRoutes({
        routes: appRoutes(api.client),
        path: "/historico",
        client: api.client,
        queryClient,
      });
      return {
        api,
        expire: async () => {
          expired = true;
          await act(() => queryClient.invalidateQueries({ queryKey: ["runs"] }));
        },
      };
    }

    it("401 numa leitura tira do DOM as execuções da conta anterior", async () => {
      const { expire } = expireSession();
      await screen.findByRole("link", { name: /^CSV Janitor, criada em / });

      await expire();

      await waitFor(() => {
        expect(screen.queryByRole("link", { name: /^CSV Janitor, criada em / })).toBeNull();
      });
      expect(await screen.findByRole("region", { name: "Entre para continuar" })).toBeVisible();
    });

    it("não refaz a leitura em laço depois do 401", async () => {
      const { api, expire } = expireSession();
      await screen.findByRole("link", { name: /^CSV Janitor, criada em / });

      await expire();
      await screen.findByRole("region", { name: "Entre para continuar" });
      // Dá tempo a um refetch em laço aparecer: o /me relido e o cache limpo não pedem a lista.
      await act(() => new Promise((resolve) => setTimeout(resolve, 100)));

      expect(listCalls(api.requests)).toEqual(["/api/v1/runs?limit=25", "/api/v1/runs?limit=25"]);
    });

    it("com o /me também em 401, o ciclo para e não cresce com o tempo", async () => {
      const { api, expire } = expireSession({ meToo: true });
      await screen.findByRole("link", { name: /^CSV Janitor, criada em / });
      const before = { list: listCalls(api.requests).length, me: meCalls(api.requests) };
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "Date"] });
      notifyManager.setScheduler(queueMicrotask);
      onTestFinished(() => {
        notifyManager.setScheduler(defaultScheduler);
        vi.useRealTimers();
      });

      await expire();
      await untilFakeClock(() => {
        expect(screen.getByRole("region", { name: "Entre para continuar" })).toBeVisible();
      });
      const counts: { list: number; me: number }[] = [];
      // Bem além do staleTime do /me (30 s): nenhum pedido novo aparece só com o tempo.
      for (let round = 0; round < 4; round += 1) {
        await act(() => vi.advanceTimersByTimeAsync(31_000));
        counts.push({
          list: listCalls(api.requests).length - before.list,
          me: meCalls(api.requests) - before.me,
        });
      }

      // Depois do 401: a lista uma vez, o /me relido uma vez (dá `null`) e mais nada.
      expect(counts).toEqual(Array.from({ length: 4 }, () => ({ list: 1, me: 1 })));
      expect(screen.queryByRole("link", { name: /^CSV Janitor, criada em / })).toBeNull();
    });
  });

  it("não tem violações do axe com lista e filtros", async () => {
    const { container } = setup(() => page([runBody()], "pagina-2"), "/historico?estado=queued");
    await screen.findByRole("button", { name: "Carregar mais" });

    expect(await axeViolations(container)).toEqual([]);
  });
});
