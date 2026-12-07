import { onlineManager } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { z } from "zod";

import { appRoutes, preloadRoutes } from "../test/appRoutes";
import { axeViolations } from "../test/axe";
import { catalogHandler, catalogVersion, withVersion } from "../test/catalog";
import {
  fakeApi,
  jsonResponse,
  problemResponse,
  runBody,
  RUN_ID,
  uploadIdFor,
  uploadIntentsHandler,
} from "../test/fakeApi";
import {
  fakeDir,
  fakeFile,
  fakeHeldDir,
  fakeItem,
  fakeSpecial,
  type FakeEntry,
} from "../test/fakeEntries";
import { fakeSampleFetch } from "../test/fakeSample";
import { fakeUploader } from "../test/fakeUploader";
import { expectHeadingFocused } from "../test/focus";
import { currentUrl, renderRoutes } from "../test/renderRoutes";
import { TEXT } from "../text";

await preloadRoutes("/bancada/csv-janitor");

const csv = (name: string) => new File(["a,b\n1,2\n"], name, { type: "text/csv" });

function descriptionContaining(text: string): RegExp {
  return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
}

type RunsHandler = (request: Request) => Response | Promise<Response> | null;

const acceptedRun = () =>
  jsonResponse({ ...runBody(), idempotency_expires_at: "2026-10-15T12:00:00Z" }, 202);

interface SetupOptions {
  readonly runs?: RunsHandler;
  readonly autoResolve?: boolean;
  readonly recipe?: string;
  readonly catalog?: () => Response | null;
  /** DELETE /uploads/{id} de qualquer upload; por padrão, 202. */
  readonly deleteUpload?: () => Response;
  /** Quem baixa a amostra do "Testar com arquivo de exemplo"; por padrão, o do appRoutes. */
  readonly fetchSample?: typeof fetch;
  /** Query da URL de entrada, com o `?`. */
  readonly search?: string;
}

function renderWorkbench({
  runs = acceptedRun,
  autoResolve = true,
  recipe = "csv-janitor",
  catalog = catalogHandler(),
  deleteUpload = () => new Response(null, { status: 202 }),
  fetchSample,
  search = "",
}: SetupOptions = {}) {
  const deletions = Object.fromEntries(
    [1, 2, 3].map((sequence) => [`DELETE /api/v1/uploads/${uploadIdFor(sequence)}`, deleteUpload]),
  );
  const api = fakeApi({
    ...deletions,
    "GET /api/v1/catalog": catalog,
    "POST /api/v1/uploads": uploadIntentsHandler(),
    "POST /api/v1/runs": runs,
    [`GET /api/v1/runs/${RUN_ID}`]: () => jsonResponse(runBody()),
  });
  const { uploader, pending } = fakeUploader({ autoResolve });
  const routes = appRoutes(api.client, {
    uploader,
    ...(fetchSample === undefined ? {} : { fetchSample }),
  });
  const view = renderRoutes({ routes, path: `/bancada/${recipe}${search}`, client: api.client });
  return { ...view, api, pending, user: userEvent.setup() };
}

/** Bancada já com o catálogo carregado e o formulário na tela. */
async function setup(options: SetupOptions = {}) {
  const view = renderWorkbench(options);
  await screen.findByLabelText("Escolher arquivos");
  return view;
}

async function chooseFiles(user: ReturnType<typeof userEvent.setup>, names: readonly string[]) {
  await user.upload(screen.getByLabelText("Escolher arquivos"), names.map(csv));
}

async function waitUntilSent(count: number) {
  await waitFor(() => {
    expect(screen.getAllByText("Enviado")).toHaveLength(count);
  });
}

function deleteRequests(requests: readonly Request[]): string[] {
  return requests
    .filter((request) => request.method === "DELETE")
    .map((request) => new URL(request.url).pathname);
}

function runRequests(requests: readonly Request[]): Request[] {
  return requests.filter((request) => new URL(request.url).pathname === "/api/v1/runs");
}

const sentCommand = z.object({
  recipe_id: z.string(),
  recipe_version: z.number(),
  input_upload_ids: z.array(z.string()),
  parameters: z.record(z.string(), z.unknown()),
});

async function bodyOf(request: Request | undefined) {
  if (request === undefined) {
    throw new Error("POST /runs não foi feito");
  }
  return sentCommand.parse(await request.json());
}

describe("Bancada", () => {
  it("abre com o foco no título e o estado vazio da lista", async () => {
    await setup();

    await expectHeadingFocused("Bancada: CSV Janitor");
    expect(screen.getByRole("heading", { name: "A bancada está vazia" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "Os arquivos aparecem aqui, na ordem em que serão processados. Escolha os arquivos e use Executar para começar.",
      ),
    ).toBeInTheDocument();
    // Rotação estável pela receita: a CSV Janitor cai sempre na Jade.
    expect(screen.getByRole("img", { name: /^Jade, / })).toBeInTheDocument();
    expect(screen.getByLabelText("Escolher arquivos")).toHaveAttribute("accept", ".csv,text/csv");
  });

  it("outra receita pode cair na outra goblin do vazio", async () => {
    await setup({ recipe: "image-forge" });

    expect(screen.getByRole("img", { name: /^Lua, / })).toBeInTheDocument();
  });

  it("a ordem do Tab segue a leitura nas duas colunas: arquivos, parâmetros, Executar", async () => {
    const { user } = await setup();
    const files = screen.getByLabelText("Escolher arquivos");
    const firstParameter = screen.getByLabelText("Delimitador dos arquivos de entrada");
    const run = screen.getByRole("button", { name: "Executar" });

    files.focus();
    // Com a lista vazia, o "Testar com arquivo de exemplo" fica no poço, logo depois da escolha.
    await user.tab();
    expect(screen.getByRole("button", { name: "Testar com arquivo de exemplo" })).toHaveFocus();
    await user.tab();

    expect(firstParameter).toHaveFocus();
    expect(files.compareDocumentPosition(run) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(firstParameter.compareDocumentPosition(run) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it.each(["csv-janitor", "image-forge", "downloads-detox"])(
    "o nome Parâmetros aparece uma vez só na Bancada de %s",
    async (recipe) => {
      await setup({ recipe });

      const named = [
        ...screen.queryAllByRole("heading", { name: /Parâmetros/ }),
        ...screen.queryAllByRole("group", { name: /Parâmetros/ }),
      ];
      expect(named.map((element) => element.textContent)).toEqual(["Parâmetros"]);
    },
  );

  it("diz quantos arquivos estão escolhidos, em pt-BR", async () => {
    const { user } = await setup();
    expect(screen.getByText("Nenhum arquivo escolhido")).toBeVisible();

    await chooseFiles(user, ["a.csv", "b.csv"]);

    expect(await screen.findByText("2 arquivos escolhidos")).toBeVisible();
  });

  it("diz quantos arquivos e quantos bytes a receita aceita", async () => {
    await setup();

    expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
      /Até \d+ arquivos por execução/,
    );
  });

  it("receita desconhecida mostra a página não encontrada", async () => {
    const api = fakeApi({});
    renderRoutes({
      routes: appRoutes(api.client),
      path: "/bancada/receita-que-nao-existe",
      client: api.client,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: "Página não encontrada" }),
    ).toBeVisible();
  });

  // Cada receita tem a sua rota, mas o React Router não dá key às rotas: sem o id da receita na
  // key, a página seria reaproveitada e levaria arquivos e rascunho para a outra receita.
  it("ir direto para outra receita abre a Bancada vazia, com o foco no título", async () => {
    const { user, router } = await setup();
    await chooseFiles(user, ["vazou-a.csv", "vazou-b.csv"]);
    await waitUntilSent(2);

    await act(() => router.navigate("/bancada/downloads-detox"));

    await expectHeadingFocused("Bancada: Downloads Detox");
    expect(screen.getByRole("heading", { name: "A bancada está vazia" })).toBeInTheDocument();
    expect(screen.queryAllByText(/vazou-/)).toHaveLength(0);
  });

  it("envia os arquivos escolhidos e anuncia quando ficam prontos", async () => {
    const { user } = await setup();

    await chooseFiles(user, ["clientes.csv"]);

    await waitUntilSent(1);
    expect(screen.getByRole("list", { name: "Ordem de processamento" })).toHaveTextContent(
      "clientes.csv",
    );
    expect(
      screen
        .getAllByRole("status")
        .some((region) => region.textContent === "clientes.csv enviado."),
    ).toBe(true);
  });

  it("mostra o progresso real do envio", async () => {
    const { user, pending } = await setup({ autoResolve: false });
    await chooseFiles(user, ["clientes.csv"]);
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });

    act(() => {
      pending[0]?.options.onProgress({ phase: "sending", loadedBytes: 4, totalBytes: 8 });
    });

    const progress = screen.getByRole("progressbar", { name: "Envio de clientes.csv" });
    expect(progress).toHaveAttribute("value", "4");
    expect(progress).toHaveAttribute("max", "8");
    expect(screen.getByText("Enviando: 50%")).toBeInTheDocument();
  });

  it("Executar sem arquivos foca o resumo de erros e não chama a API", async () => {
    const { user, api } = await setup();

    await user.click(screen.getByRole("button", { name: "Executar" }));

    const summary = screen.getByRole("alert");
    expect(summary).toHaveFocus();
    await user.click(
      within(summary).getByRole("link", {
        name: "Arquivos de entrada: escolha pelo menos um arquivo.",
      }),
    );
    expect(screen.getByLabelText("Escolher arquivos")).toHaveFocus();
    expect(runRequests(api.requests)).toHaveLength(0);
  });

  it("Executar com envio em curso pede para esperar", async () => {
    const { user, pending } = await setup({ autoResolve: false });
    await chooseFiles(user, ["a.csv"]);
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });

    await user.click(screen.getByRole("button", { name: "Executar" }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Arquivos de entrada: espere o envio dos arquivos terminar.",
    );
  });

  it("cria a execução na ordem escolhida e abre a tela dela", async () => {
    const { user, api } = await setup();
    await chooseFiles(user, ["a.csv", "b.csv"]);
    await waitUntilSent(2);

    await user.click(screen.getByRole("button", { name: "Mover para cima b.csv" }));
    await user.click(screen.getByRole("button", { name: "Executar" }));

    await expectHeadingFocused("Execução");
    const [request] = runRequests(api.requests);
    expect(request?.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    const body = await bodyOf(request);
    expect(body.input_upload_ids).toEqual([uploadIdFor(2), uploadIdFor(1)]);
    expect(body.recipe_id).toBe("csv-janitor");
    expect(body.parameters).toMatchObject({ input_delimiter: ",", output_columns: null });
  });

  it("depois de criar a execução, sair da Bancada não exclui os uploads, que são da Run", async () => {
    const { user, api } = await setup();
    await chooseFiles(user, ["a.csv", "b.csv"]);
    await waitUntilSent(2);

    await user.click(screen.getByRole("button", { name: "Executar" }));
    await expectHeadingFocused("Execução");

    // Dá vez à fila assíncrona do DELETE antes de afirmar que nada saiu.
    await act(() => Promise.resolve());
    expect(deleteRequests(api.requests)).toEqual([]);
  });

  it("repetir o mesmo comando reusa a Idempotency-Key; mudar o comando gera outra", async () => {
    let calls = 0;
    const { user, api } = await setup({
      runs: () => {
        calls += 1;
        return calls < 3 ? problemResponse(503, "SERVICE_UNAVAILABLE") : acceptedRun();
      },
    });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));
    await screen.findByText(/O serviço está indisponível/);
    await user.click(screen.getByRole("button", { name: "Executar" }));
    await waitFor(() => {
      expect(runRequests(api.requests)).toHaveLength(2);
    });
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" }),
      ";",
    );
    await user.click(screen.getByRole("button", { name: "Executar" }));
    await screen.findByRole("heading", { level: 1, name: "Execução" });

    const keys = runRequests(api.requests).map((request) => request.headers.get("Idempotency-Key"));
    expect(keys[0]).toBe(keys[1]);
    expect(keys[2]).not.toBe(keys[0]);
  });

  it("voltar a um comando já enviado reusa a Idempotency-Key dele", async () => {
    let calls = 0;
    const { user, api } = await setup({
      runs: () => {
        calls += 1;
        return calls < 2 ? problemResponse(503, "SERVICE_UNAVAILABLE") : acceptedRun();
      },
    });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);
    const delimiter = screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" });

    await user.click(screen.getByRole("button", { name: "Executar" }));
    await screen.findByText(/O serviço está indisponível/);
    await user.selectOptions(delimiter, ";");
    await user.selectOptions(delimiter, ",");
    await user.click(screen.getByRole("button", { name: "Executar" }));
    await screen.findByRole("heading", { level: 1, name: "Execução" });

    const keys = runRequests(api.requests).map((request) => request.headers.get("Idempotency-Key"));
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  it("sessão que termina ao Executar vira o convite para entrar, sem alerta", async () => {
    const { user } = await setup({ runs: () => problemResponse(401, "AUTHENTICATION_REQUIRED") });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    const notice = await screen.findByRole("region", { name: "Entre para continuar" });
    expect(within(notice).getByRole("link", { name: "Entrar com GitHub" })).toHaveAttribute(
      "href",
      "/auth/login/github?return_to=%2Fbancada%2Fcsv-janitor",
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });

  describe("espera a conexão (offline)", () => {
    afterEach(() => {
      onlineManager.setOnline(true);
    });

    it("offline, Processar diz que espera a conexão e não pede nada", async () => {
      const { user, api } = await setup();
      await chooseFiles(user, ["a.csv"]);
      await waitUntilSent(1);

      act(() => {
        onlineManager.setOnline(false);
      });
      await user.click(screen.getByRole("button", { name: "Executar" }));

      expect(screen.getByRole("button", { name: "Executar" })).toHaveAttribute(
        "aria-disabled",
        "true",
      );
      expect(
        screen
          .getAllByRole("status")
          .some((region) => region.textContent === TEXT.workbench.waitingConnection),
      ).toBe(true);
      expect(runRequests(api.requests)).toHaveLength(0);
    });

    it("ao voltar, o mesmo pedido sai com a mesma Idempotency-Key", async () => {
      let calls = 0;
      const { user, api } = await setup({
        runs: () => {
          calls += 1;
          return calls === 1 ? problemResponse(503, "SERVICE_UNAVAILABLE") : acceptedRun();
        },
      });
      await chooseFiles(user, ["a.csv"]);
      await waitUntilSent(1);

      await user.click(screen.getByRole("button", { name: "Executar" }));
      await screen.findByText(/O serviço está indisponível/);
      const firstKey = runRequests(api.requests)[0]?.headers.get("Idempotency-Key");
      expect(firstKey).toMatch(/^[0-9a-f-]{36}$/);

      act(() => {
        onlineManager.setOnline(false);
      });
      await user.click(screen.getByRole("button", { name: "Executar" }));
      expect(
        screen
          .getAllByRole("status")
          .some((region) => region.textContent === TEXT.workbench.waitingConnection),
      ).toBe(true);
      expect(runRequests(api.requests)).toHaveLength(1);

      act(() => {
        onlineManager.setOnline(true);
      });

      await expectHeadingFocused("Execução");
      const requests = runRequests(api.requests);
      expect(requests).toHaveLength(2);
      expect(requests[1]?.headers.get("Idempotency-Key")).toBe(firstKey);
    });
  });

  it("erros por campo do servidor aparecem no campo, com o texto do servidor", async () => {
    const { user } = await setup({
      runs: () =>
        problemResponse(422, "VALIDATION_FAILED", {
          errors: [
            {
              field: "body.parameters.output_columns",
              code: "value_error",
              message: "a coluna 'x' não existe",
            },
            { field: "body.recipe_version", code: "value_error", message: "versão recusada" },
          ],
        }),
    });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    const summary = await screen.findByRole("alert");
    await waitFor(() => {
      expect(summary).toHaveFocus();
    });
    expect(
      within(summary).getByRole("link", {
        name: "Colunas finais, na ordem: a coluna 'x' não existe",
      }),
    ).toBeVisible();
    expect(summary).toHaveTextContent("versão recusada");
    expect(
      screen.getByRole("textbox", { name: "Colunas finais, na ordem" }),
    ).toHaveAccessibleDescription(/Erro: a coluna 'x' não existe/);
  });

  it("erro por campo fora das regras da receita ganha texto próprio pelo código", async () => {
    const { user } = await setup({
      runs: () =>
        problemResponse(422, "VALIDATION_FAILED", {
          errors: [
            {
              field: "body.parameters.formula_guard",
              code: "enum",
              message: "Input should be 'none' or 'tab_prefix'",
            },
            {
              field: "body.parameters.output_columns",
              code: "value_error",
              message: "output_columns repete colunas",
            },
          ],
        }),
    });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    const summary = await screen.findByRole("alert");
    expect(summary).toHaveTextContent(
      "Células que parecem fórmulas de planilha: escolha uma das opções.",
    );
    expect(summary).toHaveTextContent("Colunas finais, na ordem: output_columns repete colunas");
    expect(summary).not.toHaveTextContent("Input should");
  });

  it("erro por campo com código sem texto próprio mostra a frase padrão, no resumo e no campo", async () => {
    const { user } = await setup({
      runs: () =>
        problemResponse(422, "VALIDATION_FAILED", {
          errors: [
            {
              field: "body.parameters.output_columns",
              code: "codigo_que_a_interface_nao_conhece",
              message: "raw message from server",
            },
          ],
        }),
    });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    const summary = await screen.findByRole("alert");
    expect(summary).toHaveTextContent(
      /O servidor recusou este valor\. Confira o formato pedido na descrição do campo\./i,
    );
    expect(summary).not.toHaveTextContent("raw message from server");
    expect(
      screen.getByRole("textbox", { name: "Colunas finais, na ordem" }),
    ).toHaveAccessibleDescription(
      /Erro: O servidor recusou este valor\. Confira o formato pedido na descrição do campo\.$/,
    );
  });

  it("recusa do servidor aparece com texto próprio, nunca o problem+json", async () => {
    const { user } = await setup({ runs: () => problemResponse(409, "ACTIVE_RUN_LIMIT") });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Você já tem uma execução em andamento.");
    expect(alert).not.toHaveTextContent("Detail from server");
    expect(alert).not.toHaveTextContent("{");
  });

  it("arquivo que falhou pode ser enviado de novo ou removido", async () => {
    const { user, pending } = await setup({ autoResolve: false });
    await chooseFiles(user, ["a.csv", "b.csv"]);
    await waitFor(() => {
      expect(pending).toHaveLength(2);
    });

    act(() => {
      pending[1]?.reject(new Error("falhou"));
    });

    expect(await screen.findByRole("button", { name: "Enviar de novo b.csv" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remover b.csv" }));
    const dialog = screen.getByRole("dialog", { name: "Remover b.csv?" });
    expect(within(dialog).getByRole("button", { name: "Cancelar" })).toHaveFocus();
    await user.click(within(dialog).getByRole("button", { name: "Remover" }));

    const list = screen.getByRole("list", { name: "Ordem de processamento" });
    expect(list).not.toHaveTextContent("b.csv");
    expect(list).toHaveTextContent("a.csv");
    expect(screen.getByLabelText("Escolher arquivos")).toHaveFocus();
  });

  it("Enviar de novo leva o foco ao Remover do item", async () => {
    const { user, pending } = await setup({ autoResolve: false });
    await chooseFiles(user, ["a.csv"]);
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });

    act(() => {
      pending[0]?.reject(new Error("falhou"));
    });
    await user.click(await screen.findByRole("button", { name: "Enviar de novo a.csv" }));

    // O botão clicado some com o novo envio; sem levar o foco adiante, ele cairia no <body>.
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Remover a.csv" })).toHaveFocus();
    });
  });

  it("não tem violações do axe com o diálogo de remover arquivo aberto", async () => {
    const { user } = await setup();
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Remover a.csv" }));

    expect(screen.getByRole("dialog", { name: "Remover a.csv?" })).toBeVisible();
    expect(await axeViolations(document.body)).toEqual([]);
  });

  it("remover exclui o upload no servidor, com o CSRF de qualquer mutação", async () => {
    const { user, api } = await setup();
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Remover a.csv" }));
    await user.click(screen.getByRole("button", { name: "Remover" }));

    await waitFor(() => {
      expect(deleteRequests(api.requests)).toEqual([`/api/v1/uploads/${uploadIdFor(1)}`]);
    });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("exclusão que falha avisa com o nome e deixa tentar de novo", async () => {
    let deleteStatus = 500;
    const { user, api } = await setup({
      deleteUpload: () =>
        deleteStatus === 202
          ? new Response(null, { status: 202 })
          : problemResponse(deleteStatus, "INTERNAL_ERROR"),
    });
    await chooseFiles(user, ["a.csv", "b.csv"]);
    await waitUntilSent(2);

    await user.click(screen.getByRole("button", { name: "Remover b.csv" }));
    await user.click(screen.getByRole("button", { name: "Remover" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Não foi possível excluir b.csv do servidor.");
    expect(alert).toHaveTextContent("O arquivo já saiu do lote e não entra na execução.");
    expect(screen.getByRole("list", { name: "Ordem de processamento" })).not.toHaveTextContent(
      "b.csv",
    );
    expect(await axeViolations(document.body)).toEqual([]);

    deleteStatus = 202;
    await user.click(within(alert).getByRole("button", { name: "Tentar excluir de novo" }));

    await waitFor(() => {
      expect(screen.queryByRole("alert")).toBeNull();
    });
    expect(deleteRequests(api.requests)).toEqual([
      `/api/v1/uploads/${uploadIdFor(2)}`,
      `/api/v1/uploads/${uploadIdFor(2)}`,
    ]);
  });

  it("Remover todos que falha conta os arquivos no aviso", async () => {
    const { user } = await setup({
      deleteUpload: () => problemResponse(503, "SERVICE_UNAVAILABLE"),
    });
    await chooseFiles(user, ["a.csv", "b.csv"]);
    await waitUntilSent(2);

    await user.click(screen.getByRole("button", { name: "Remover todos" }));
    await user.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Remover todos" }),
    );

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Não foi possível excluir 2 arquivos do servidor.",
      );
    });
    expect(screen.getByRole("alert")).toHaveTextContent("a.csv");
    expect(screen.getByRole("alert")).toHaveTextContent("b.csv");
    expect(screen.getByRole("alert")).toHaveTextContent("Os arquivos já saíram do lote");
  });

  it("cancelar a remoção mantém o arquivo", async () => {
    const { user } = await setup();
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Remover a.csv" }));
    await user.click(screen.getByRole("button", { name: "Cancelar" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("list", { name: "Ordem de processamento" })).toHaveTextContent("a.csv");
    expect(screen.getByRole("button", { name: "Remover a.csv" })).toHaveFocus();
  });

  it("remover durante o envio aborta o envio sem deixar erro", async () => {
    const { user, pending } = await setup({ autoResolve: false });
    await chooseFiles(user, ["a.csv"]);
    await waitFor(() => {
      expect(pending).toHaveLength(1);
    });

    await user.click(screen.getByRole("button", { name: "Remover a.csv" }));
    await user.click(screen.getByRole("button", { name: "Remover" }));

    expect(screen.queryByText("a.csv")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("o segundo clique em Remover, com o diálogo já fechado, não tira outro arquivo", async () => {
    const { user } = await setup();
    await chooseFiles(user, ["a.csv", "b.csv", "c.csv"]);
    await waitUntilSent(3);

    await user.click(screen.getByRole("button", { name: "Remover b.csv" }));
    const confirm = screen.getByRole("button", { name: "Remover" });
    await user.dblClick(confirm);

    const list = screen.getByRole("list", { name: "Ordem de processamento" });
    expect(list).not.toHaveTextContent("b.csv");
    expect(list).toHaveTextContent("a.csv");
    expect(list).toHaveTextContent("c.csv");
  });

  it("com 2 arquivos ou mais, Remover todos pede confirmação com a contagem", async () => {
    const { user } = await setup();
    await chooseFiles(user, ["a.csv", "b.csv"]);
    await waitUntilSent(2);

    await user.click(screen.getByRole("button", { name: "Remover todos" }));
    const dialog = screen.getByRole("dialog", { name: "Remover os 2 arquivos?" });
    await user.click(within(dialog).getByRole("button", { name: "Remover todos" }));

    expect(screen.queryByRole("list", { name: "Ordem de processamento" })).toBeNull();
    expect(screen.getByLabelText("Escolher arquivos")).toHaveFocus();
  });

  it("a contagem do Remover todos não muda com o diálogo aberto", async () => {
    const { user } = await setup();
    await chooseFiles(user, ["a.csv", "b.csv", "c.csv"]);
    await waitUntilSent(3);

    await user.click(screen.getByRole("button", { name: "Remover todos" }));

    expect(screen.getByRole("dialog", { name: "Remover os 3 arquivos?" })).toBeVisible();
    // A lista muda por baixo do diálogo (o dublê do jsdom não deixa a página inerte): o título
    // promete o que foi visto ao abrir, não o estado de agora.
    await chooseFiles(user, ["d.csv"]);
    await waitUntilSent(4);

    expect(screen.getByRole("dialog", { name: "Remover os 3 arquivos?" })).toBeVisible();
  });

  it("com 1 arquivo, não há Remover todos", async () => {
    const { user } = await setup();
    await chooseFiles(user, ["a.csv", "b.csv"]);
    await waitUntilSent(2);
    await user.click(screen.getByRole("button", { name: "Remover a.csv" }));
    await user.click(screen.getByRole("button", { name: "Remover" }));

    expect(screen.queryByRole("button", { name: "Remover todos" })).toBeNull();
  });

  it("não tem violações do axe com arquivos e erros na tela", async () => {
    const { user, container } = await setup();
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);
    await user.click(screen.getByRole("button", { name: "Adicionar regra de caixa" }));
    await user.click(screen.getByRole("button", { name: "Executar" }));

    expect(await axeViolations(container)).toEqual([]);
  });
  it("mostra que está carregando a receita enquanto o catálogo não chega", async () => {
    renderWorkbench({ catalog: () => null });

    await expectHeadingFocused("Bancada: CSV Janitor");
    expect(screen.getByText("Carregando a receita.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Escolher arquivos")).toBeNull();
  });

  it("sem login, o 401 do catálogo vira o convite para entrar, sem erro nem formulário", async () => {
    renderWorkbench({ catalog: () => problemResponse(401, "AUTHENTICATION_REQUIRED") });

    const notice = await screen.findByRole("region", { name: "Entre para continuar" });
    expect(within(notice).getByRole("link", { name: "Entrar com GitHub" })).toHaveAttribute(
      "href",
      "/auth/login/github?return_to=%2Fbancada%2Fcsv-janitor",
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByLabelText("Escolher arquivos")).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Bancada: CSV Janitor" })).toBeVisible();
  });

  it("login antigo demais pede para entrar de novo, com reauth", async () => {
    renderWorkbench({ catalog: () => problemResponse(401, "REAUTH_REQUIRED") });

    const notice = await screen.findByRole("region", { name: "Entre de novo para confirmar" });
    expect(within(notice).getByRole("link", { name: "Entrar com Google" })).toHaveAttribute(
      "href",
      "/auth/login/google?return_to=%2Fbancada%2Fcsv-janitor&reauth=1",
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("sem o aceite dos termos, leva ao aceite e volta para a Bancada", async () => {
    renderWorkbench({ catalog: () => problemResponse(403, "TERMS_NOT_ACCEPTED") });

    const notice = await screen.findByRole("region", { name: "Aceite os termos para continuar" });
    expect(within(notice).getByRole("link", { name: "Ler e aceitar os termos" })).toHaveAttribute(
      "href",
      "/termos/aceitar?volta=%2Fbancada%2Fcsv-janitor",
    );
    expect(screen.queryByLabelText("Escolher arquivos")).toBeNull();
  });

  it("falha do catálogo aparece com texto próprio e sem formulário", async () => {
    renderWorkbench({ catalog: () => problemResponse(503, "SERVICE_UNAVAILABLE") });

    expect(await screen.findByRole("alert")).toHaveTextContent(/O serviço está indisponível/);
    expect(screen.queryByLabelText("Escolher arquivos")).toBeNull();
  });

  it.each([
    ["sem a versão do formulário", withVersion("csv-janitor", null)],
    [
      "com a versão num formato desconhecido",
      withVersion("csv-janitor", { ...catalogVersion("csv-janitor"), defaults: {} }),
    ],
  ])("catálogo %s: receita indisponível, sem formulário", async (_, body) => {
    renderWorkbench({ catalog: catalogHandler(body) });

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Esta receita não está disponível no momento.",
    );
    expect(screen.queryByLabelText("Escolher arquivos")).toBeNull();
  });

  it("o máximo de arquivos vem do catálogo", async () => {
    const { user, api } = await setup();
    await chooseFiles(user, ["1.csv", "2.csv", "3.csv", "4.csv", "5.csv", "6.csv"]);
    await waitUntilSent(6);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Arquivos de entrada: use no máximo 5 arquivos.",
    );
    expect(runRequests(api.requests)).toHaveLength(0);
  });

  it("os defaults do formulário vêm do catálogo", async () => {
    const version = catalogVersion("csv-janitor");
    const { user, api } = await setup({
      catalog: catalogHandler(
        withVersion("csv-janitor", {
          ...version,
          defaults: { ...version.defaults, output_delimiter: ";" },
        }),
      ),
    });
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("heading", { level: 1, name: "Execução" });
    expect((await bodyOf(runRequests(api.requests)[0])).parameters).toMatchObject({
      output_delimiter: ";",
    });
  });

  it("Image Forge: aceita imagens e cria a execução com os parâmetros do formulário", async () => {
    const { user, api } = await setup({ recipe: "image-forge" });
    expect(screen.getByRole("heading", { level: 1, name: "Bancada: Image Forge" })).toHaveFocus();
    expect(screen.getByLabelText("Escolher arquivos")).toHaveAttribute(
      "accept",
      ".jpg,.jpeg,.png,.mpo,.webp,.gif,image/jpeg,image/png,image/webp,image/gif",
    );
    await user.upload(screen.getByLabelText("Escolher arquivos"), [
      new File(["png"], "foto.png", { type: "image/png" }),
    ]);
    await waitUntilSent(1);
    await user.click(screen.getByRole("checkbox", { name: "Gerar miniaturas" }));

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("heading", { level: 1, name: "Execução" });
    const body = await bodyOf(runRequests(api.requests)[0]);
    expect(body).toMatchObject({ recipe_id: "image-forge", recipe_version: 3 });
    expect(body.parameters).toEqual({
      max_width: 1600,
      max_height: 1600,
      output_format: "preserve",
      jpeg_quality: 85,
      jpeg_background: "#FFFFFF",
      make_thumbnails: true,
      fit: "contain",
      scale_percent: 100,
      webp_quality: 80,
      webp_lossless: false,
      avif_quality: 65,
      png_optimize: false,
      png_quantize_colors: null,
      target_max_bytes: null,
    });
  });

  it("mostra os quatro ajustes da versão e nenhum na receita sem ajustes", async () => {
    const { unmount } = await setup({ recipe: "image-forge" });

    const group = screen.getByRole("group", { name: "Ajustes prontos" });
    expect(
      within(group)
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Web 1600", "E-mail 1024", "Redes 1080", "AVIF 1600"]);
    unmount();

    await setup({ recipe: "csv-janitor" });
    expect(screen.queryByRole("group", { name: "Ajustes prontos" })).toBeNull();
  });

  it("aplicar um ajuste pronto mantém os arquivos e anuncia", async () => {
    const { user } = await setup({ recipe: "image-forge" });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [
      new File(["png"], "a.png", { type: "image/png" }),
      new File(["png"], "b.png", { type: "image/png" }),
    ]);
    await waitUntilSent(2);

    await user.click(screen.getByRole("button", { name: "Redes 1080" }));

    const list = screen.getByRole("list", { name: "Ordem de processamento" });
    expect(list).toHaveTextContent("a.png");
    expect(list).toHaveTextContent("b.png");
    expect(screen.getByRole("radio", { name: "Preencher e cortar o centro" })).toBeChecked();
    expect(screen.getByRole("textbox", { name: "Largura máxima, em pixels" })).toHaveValue("1080");
    expect(
      screen
        .getAllByRole("status")
        .some((region) => region.textContent === "Ajuste pronto Redes 1080 aplicado."),
    ).toBe(true);
  });

  it("executar depois de aplicar envia os parâmetros do ajuste com recipe_version 3", async () => {
    const { user, api } = await setup({ recipe: "image-forge" });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [
      new File(["png"], "foto.png", { type: "image/png" }),
    ]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "E-mail 1024" }));
    await user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("heading", { level: 1, name: "Execução" });
    const body = await bodyOf(runRequests(api.requests)[0]);
    expect(body).toMatchObject({ recipe_id: "image-forge", recipe_version: 3 });
    expect(body.parameters).toEqual(catalogVersion("image-forge").system_presets[1]?.parameters);
  });

  it("enviar depois de aplicar um ajuste pronto apaga o anúncio do ajuste", async () => {
    const { user } = await setup({
      recipe: "image-forge",
      runs: () => problemResponse(503, "SERVICE_UNAVAILABLE"),
    });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [new File(["x"], "a.png")]);
    await waitUntilSent(1);
    await user.click(screen.getByRole("button", { name: "Redes 1080" }));

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Executar" })).toHaveAttribute(
        "aria-disabled",
        "false",
      );
    });
    expect(
      screen.getAllByRole("status").some((region) => region.textContent.includes("Ajuste pronto")),
    ).toBe(false);
    expect(screen.getByRole("radio", { name: "Preencher e cortar o centro" })).toBeChecked();
  });

  it("Image Forge: erro do servidor no campo aparece no campo", async () => {
    const { user } = await setup({
      recipe: "image-forge",
      runs: () =>
        problemResponse(422, "VALIDATION_FAILED", {
          errors: [
            {
              field: "body.parameters.max_width",
              code: "less_than_equal",
              message: "Input should be less than or equal to 4096",
            },
          ],
        }),
    });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [new File(["x"], "a.png")]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("link", {
      name: "Largura máxima, em pixels: o valor passa do máximo permitido.",
    });
    expect(
      screen.getByRole("textbox", { name: "Largura máxima, em pixels" }),
    ).toHaveAccessibleDescription(/Erro: O valor passa do máximo permitido\./);
  });

  it("Image Forge: largura e altura com o mesmo erro viram links com o nome de cada campo", async () => {
    const { user } = await setup({ recipe: "image-forge" });
    await user.clear(screen.getByRole("textbox", { name: "Largura máxima, em pixels" }));
    await user.clear(screen.getByRole("textbox", { name: "Altura máxima, em pixels" }));

    await user.click(screen.getByRole("button", { name: "Executar" }));

    const summary = await screen.findByRole("alert");
    expect(
      within(summary).getByRole("link", {
        name: "Largura máxima, em pixels: informe um número inteiro de 16 a 4096.",
      }),
    ).toHaveAttribute("href", "#image-forge-max_width");
    expect(
      within(summary).getByRole("link", {
        name: "Altura máxima, em pixels: informe um número inteiro de 16 a 4096.",
      }),
    ).toHaveAttribute("href", "#image-forge-max_height");
  });

  it("Downloads Detox: aceita qualquer tipo e respeita o teto de bytes do catálogo", async () => {
    const version = catalogVersion("downloads-detox");
    const { user, api } = await setup({
      recipe: "downloads-detox",
      catalog: catalogHandler(
        withVersion("downloads-detox", {
          ...version,
          limits: { ...version.limits, max_total_input_bytes: 4 },
        }),
      ),
    });
    expect(screen.getByLabelText("Escolher arquivos")).not.toHaveAttribute("accept");
    await user.upload(screen.getByLabelText("Escolher arquivos"), [new File(["12345"], "a.zip")]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Arquivos de entrada: os arquivos somam 5 bytes; o máximo por execução é 4 bytes.",
    );
    expect(runRequests(api.requests)).toHaveLength(0);
  });

  it("Downloads Detox: cria a execução sem prefixo quando os nomes são preservados", async () => {
    const { user, api } = await setup({ recipe: "downloads-detox" });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [new File(["x"], "a.txt")]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("heading", { level: 1, name: "Execução" });
    expect(await bodyOf(runRequests(api.requests)[0])).toMatchObject({
      recipe_id: "downloads-detox",
      parameters: { deduplicate: true, group_by: "kind", name_mode: "preserve" },
    });
  });

  it("Media Mill: aceita só vídeos da allowlist e diz o teto por arquivo", async () => {
    await setup({ recipe: "media-mill" });

    const input = screen.getByLabelText("Escolher arquivos");
    expect(input).toHaveAttribute("accept", ".mp4,.mov,.webm,video/mp4,video/quicktime,video/webm");
    expect(input).toHaveAccessibleDescription(
      /Até 5 arquivos por execução, somando no máximo 512 MB\. Cada arquivo com até 256 MB\./,
    );
  });

  it("Media Mill: recusa no cliente o vídeo acima do teto por arquivo", async () => {
    const version = catalogVersion("media-mill");
    const { user, api } = await setup({
      recipe: "media-mill",
      catalog: catalogHandler(
        withVersion("media-mill", {
          ...version,
          limits: { ...version.limits, max_input_bytes: 4 },
        }),
      ),
    });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [
      new File(["12345"], "ferias.mp4", { type: "video/mp4" }),
    ]);
    await waitUntilSent(1);

    await user.click(screen.getByRole("button", { name: "Executar" }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "ferias.mp4 tem 5 bytes; o máximo por arquivo nesta receita é 4 bytes.",
    );
    expect(runRequests(api.requests)).toHaveLength(0);
  });

  it("Media Mill: cria a execução com os parâmetros explícitos e nenhum vídeo na tela", async () => {
    const { user, api, container } = await setup({ recipe: "media-mill" });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [
      new File(["x"], "ferias.mp4", { type: "video/mp4" }),
    ]);
    await waitUntilSent(1);
    await user.click(screen.getByRole("radio", { name: "FLAC (compressão sem perdas)" }));
    await user.click(screen.getByRole("radio", { name: "Três, em 10%, 50% e 90% da duração" }));
    expect(container.querySelector("video, audio, img[src^='blob:']")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await screen.findByRole("heading", { level: 1, name: "Execução" });
    expect(await bodyOf(runRequests(api.requests)[0])).toMatchObject({
      recipe_id: "media-mill",
      recipe_version: 3,
      parameters: {
        extract_audio: true,
        audio_format: "flac",
        audio_stream_index: null,
        thumbnail_count: 3,
      },
    });
  });

  it("Media Mill: sem nenhuma saída, o resumo aponta a extração e nada é enviado", async () => {
    const { user, api } = await setup({ recipe: "media-mill" });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [
      new File(["x"], "ferias.mp4", { type: "video/mp4" }),
    ]);
    await waitUntilSent(1);
    await user.click(screen.getByRole("checkbox", { name: "Extrair o áudio" }));
    await user.click(screen.getByRole("radio", { name: "Nenhuma" }));

    await user.click(screen.getByRole("button", { name: "Executar" }));

    expect(
      await screen.findByRole("link", {
        name: /^Extrair o áudio: peça ao menos uma saída/,
      }),
    ).toHaveAttribute("href", "#media-mill-extract_audio");
    expect(runRequests(api.requests)).toHaveLength(0);
  });
});

describe("Bancada: testar com arquivo de exemplo", () => {
  it("testar com exemplo põe a amostra na lista e envia", async () => {
    const { fetchSample, requested } = fakeSampleFetch({
      body: "nome,email\n Ana ,a@example.com\n",
    });
    const { user, api } = await setup({ fetchSample });

    await user.click(screen.getByRole("button", { name: "Testar com arquivo de exemplo" }));

    await waitUntilSent(1);
    expect(requested).toEqual([expect.stringMatching(/exemplo-clientes\.csv/)]);
    expect(screen.getByText("exemplo-clientes.csv")).toBeInTheDocument();
    // Com a lista cheia, o botão sai do poço: o exemplo é só para a primeira vez.
    expect(
      screen.queryByRole("button", { name: "Testar com arquivo de exemplo" }),
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await expectHeadingFocused("Execução");
    const body = await bodyOf(runRequests(api.requests)[0]);
    expect(body.input_upload_ids).toEqual([uploadIdFor(1)]);
  });

  it("o botão de exemplo some com a amostra na lista e o foco vai para a escolha de arquivos", async () => {
    const { fetchSample } = fakeSampleFetch({ body: "nome\nAna\n" });
    const { user } = await setup({ fetchSample });

    await user.click(screen.getByRole("button", { name: "Testar com arquivo de exemplo" }));

    await waitUntilSent(1);
    expect(screen.getByLabelText("Escolher arquivos")).toHaveFocus();
  });

  it("a Bancada com ?exemplo=1 carrega a amostra uma vez e limpa a URL", async () => {
    const { fetchSample, requested } = fakeSampleFetch({ body: "imagem" });
    const { router } = await setup({ recipe: "image-forge", search: "?exemplo=1", fetchSample });

    await waitUntilSent(1);
    expect(screen.getByText("exemplo-oficina.jpg")).toBeInTheDocument();
    expect(requested).toEqual([expect.stringMatching(/exemplo-oficina\.jpg/)]);
    expect(currentUrl(router)).toBe("/bancada/image-forge");
    // Voltar não reabre o pedido: o `replace` tirou a URL com `?exemplo=1` do histórico.
    expect(router.state.historyAction).toBe("REPLACE");
  });

  it("a Bancada com ?exemplo=1 anuncia o download e a amostra na lista", async () => {
    let release: (response: Response) => void = () => undefined;
    const fetchSample: typeof fetch = () =>
      new Promise<Response>((resolve) => {
        release = resolve;
      });
    await setup({ recipe: "image-forge", search: "?exemplo=1", fetchSample });

    await waitFor(() => {
      expect(liveRegionTexts()).toContain("Baixando o exemplo…");
    });
    release(new Response("imagem"));

    await waitFor(() => {
      expect(liveRegionTexts()).toContain("Exemplo na lista: exemplo-oficina.jpg.");
    });
  });

  it("falha ao baixar a amostra mostra o motivo e mantém o poço", async () => {
    const { fetchSample } = fakeSampleFetch({ status: 404 });
    const { user } = await setup({ fetchSample });

    await user.click(screen.getByRole("button", { name: "Testar com arquivo de exemplo" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Não deu para baixar o arquivo de exemplo. Tente de novo ou escolha os seus arquivos.",
    );
    expect(screen.getByLabelText("Escolher arquivos")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "A bancada está vazia" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Testar com arquivo de exemplo" })).toBeEnabled();
  });

  it("a falha do exemplo não volta depois de escolher e remover um arquivo", async () => {
    const { fetchSample } = fakeSampleFetch({ status: 404 });
    const { user } = await setup({ fetchSample });
    await user.click(screen.getByRole("button", { name: "Testar com arquivo de exemplo" }));
    await screen.findByRole("alert");

    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);
    await user.click(screen.getByRole("button", { name: "Remover a.csv" }));
    await user.click(screen.getByRole("button", { name: "Remover" }));

    expect(
      await screen.findByRole("heading", { name: "A bancada está vazia" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ao carregar amostra com ?exemplo=1 em receita com presets, exibe aviso contextual e oculta ao clicar em Ocultar aviso", async () => {
    const { fetchSample } = fakeSampleFetch({ body: "imagem" });
    const { user } = await setup({ recipe: "image-forge", search: "?exemplo=1", fetchSample });

    await waitUntilSent(1);

    const notice = screen
      .getAllByRole("status")
      .find((region) => region.textContent.includes("Arquivo de exemplo carregado."));
    expect(notice).toBeDefined();
    if (notice === undefined) return;
    expect(notice).toBeVisible();
    expect(notice).toHaveTextContent(/ajuste pronto/i);
    expect(notice).toHaveTextContent(/Executar/);

    const dismissButton = within(notice).getByRole("button", { name: "Ocultar aviso" });
    const hidden = Array.from(dismissButton.querySelectorAll(".sr-only"));
    expect(hidden.map((node) => node.textContent)).toEqual(["aviso"]);
    const visible = Array.from(dismissButton.childNodes)
      .filter((node) => !(node instanceof Element && node.classList.contains("sr-only")))
      .map((node) => node.textContent)
      .join("")
      .trim();
    expect(visible).toBe("Ocultar");

    await user.click(dismissButton);
    expect(screen.queryByText(/Arquivo de exemplo carregado\./)).toBeNull();
    expect(screen.getByRole("heading", { level: 2, name: "Parâmetros" })).toHaveFocus();
    expect(document.body).not.toHaveFocus();
  });

  it("ao clicar em Testar com arquivo de exemplo em receita sem presets, exibe aviso contextual e fecha ao remover todos os arquivos", async () => {
    const { fetchSample } = fakeSampleFetch({ body: "nome\nAna\n" });
    const { user } = await setup({ recipe: "csv-janitor", fetchSample });

    await user.click(screen.getByRole("button", { name: "Testar com arquivo de exemplo" }));
    await waitUntilSent(1);

    const notice = screen
      .getAllByRole("status")
      .find((region) => region.textContent.includes("Arquivo de exemplo carregado."));
    expect(notice).toBeDefined();
    if (notice === undefined) return;
    expect(notice).toBeVisible();
    expect(notice).toHaveTextContent(/Revise os parâmetros/i);

    await user.click(screen.getByRole("button", { name: "Remover exemplo-clientes.csv" }));
    await user.click(screen.getByRole("button", { name: "Remover" }));

    expect(
      await screen.findByRole("heading", { name: "A bancada está vazia" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Arquivo de exemplo carregado\./)).toBeNull();
  });

  it("fecha o aviso contextual da amostra ao submeter a execução e não o exibe em upload manual", async () => {
    const { user } = await setup({ recipe: "csv-janitor" });

    await chooseFiles(user, ["manual.csv"]);
    await waitUntilSent(1);
    expect(screen.queryByText(/Arquivo de exemplo carregado\./)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Remover manual.csv" }));
    await user.click(screen.getByRole("button", { name: "Remover" }));
    await screen.findByRole("heading", { name: "A bancada está vazia" });

    const { fetchSample } = fakeSampleFetch({ body: "nome\nAna\n" });
    const withSample = await setup({ recipe: "image-forge", search: "?exemplo=1", fetchSample });
    await waitUntilSent(1);
    expect(withSample.container.textContent).toContain("Arquivo de exemplo carregado.");

    await withSample.user.click(
      within(withSample.container).getByRole("button", { name: "Executar" }),
    );
    await waitFor(() => {
      expect(within(withSample.container).queryByText(/Arquivo de exemplo carregado\./)).toBeNull();
    });
  });
});

function liveRegionTexts(): readonly (string | null)[] {
  return screen.getAllByRole("status").map((region) => region.textContent);
}

describe("Bancada do PDF Press", () => {
  const pdf = (name: string) => new File(["%PDF-1.4\n"], name, { type: "application/pdf" });

  it("numera os PDFs na ordem do merge e aceita só .pdf na escolha", async () => {
    const { user } = await setup({ recipe: "pdf-press" });

    await user.upload(screen.getByLabelText("Escolher arquivos"), [pdf("a.pdf"), pdf("b.pdf")]);
    await waitUntilSent(2);

    expect(screen.getByLabelText("Escolher arquivos")).toHaveAttribute(
      "accept",
      ".pdf,application/pdf",
    );
    expect(screen.getAllByTestId("posicao").map((badge) => badge.textContent)).toEqual(["1", "2"]);
  });

  it("a seleção cita os uploads enviados, na ordem dos cartões", async () => {
    const { user, api } = await setup({ recipe: "pdf-press" });
    await user.upload(screen.getByLabelText("Escolher arquivos"), [pdf("a.pdf"), pdf("b.pdf")]);
    await waitUntilSent(2);
    await user.selectOptions(
      screen.getByRole("combobox", { name: "O que fazer com os PDFs" }),
      "select",
    );
    await user.click(screen.getByRole("button", { name: "Adicionar item" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "PDF do item 1" }), "b.pdf");
    await user.type(screen.getByRole("textbox", { name: "Páginas do item 1" }), "-");

    await user.click(screen.getByRole("button", { name: "Executar" }));

    await waitFor(() => {
      expect(runRequests(api.requests)).toHaveLength(1);
    });
    const command = await bodyOf(runRequests(api.requests)[0]);
    expect(command.recipe_version).toBe(3);
    expect(command.parameters).toEqual({
      operation: "select",
      select: [{ upload_id: uploadIdFor(2), first_page: 1, last_page: null, rotation: 0 }],
      compression: "none",
      strip_metadata: true,
    });
  });
});

/** Área de transferência falsa: o jsdom não tem `DataTransfer`. */
function clipboard(files: readonly File[], text: string | null = null) {
  const types = [...(files.length > 0 ? ["Files"] : []), ...(text === null ? [] : ["text/plain"])];
  return {
    files,
    types,
    items: [],
    getData: (type: string) => (type === "text/plain" ? (text ?? "") : ""),
  };
}

function uploadIntents(requests: readonly Request[]): Request[] {
  return requests.filter(
    (request) => request.method === "POST" && new URL(request.url).pathname === "/api/v1/uploads",
  );
}

describe("Bancada: colar arquivos", () => {
  it("diz que dá para colar com Ctrl+V", async () => {
    await setup();

    expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
      /colar com Ctrl\+V \(⌘V no Mac\)/,
    );
  });

  it("colar arquivos adiciona à lista e anuncia", async () => {
    await setup();

    const notPrevented = fireEvent.paste(document, {
      clipboardData: clipboard([csv("a.csv"), csv("b.csv")]),
    });

    expect(notPrevented).toBe(false);
    await waitUntilSent(2);
    expect(screen.getByRole("list", { name: "Ordem de processamento" })).toHaveTextContent(
      /a\.csv.*b\.csv/,
    );
    expect(
      screen.getAllByRole("status").some((region) => region.textContent === "2 arquivos colados."),
    ).toBe(true);
  });

  it("a imagem colada ganha nome próprio, que não se repete na sessão", async () => {
    await setup({ recipe: "image-forge" });
    const print = () => new File(["png"], "image.png", { type: "image/png" });

    fireEvent.paste(document, { clipboardData: clipboard([print()]) });
    fireEvent.paste(document, { clipboardData: clipboard([print()]) });

    await waitUntilSent(2);
    const list = screen.getByRole("list", { name: "Ordem de processamento" });
    expect(list).toHaveTextContent("colado-1.png");
    expect(list).toHaveTextContent("colado-2.png");
  });

  it("colar texto num campo não adiciona arquivo", async () => {
    const { user, api } = await setup();
    await user.click(screen.getByRole("button", { name: "Salvar preset" }));
    const name = screen.getByRole("textbox", { name: "Nome do preset" });

    const notPrevented = fireEvent.paste(name, { clipboardData: clipboard([], "Meu preset") });

    expect(notPrevented).toBe(true);
    expect(uploadIntents(api.requests)).toHaveLength(0);
    expect(screen.getByText("Nenhum arquivo escolhido")).toBeInTheDocument();
  });

  it("colar num campo com texto e arquivo juntos fica com o texto", async () => {
    const { api } = await setup();
    const columns = screen.getByRole("textbox", { name: "Colunas finais, na ordem" });

    const notPrevented = fireEvent.paste(columns, {
      clipboardData: clipboard([csv("planilha.csv")], "nome,email"),
    });

    expect(notPrevented).toBe(true);
    expect(uploadIntents(api.requests)).toHaveLength(0);
  });

  it("colar arquivo com um diálogo aberto não mexe na Bancada atrás dele", async () => {
    const { user, api } = await setup();
    await user.click(screen.getByRole("button", { name: "Salvar preset" }));
    const name = screen.getByRole("textbox", { name: "Nome do preset" });

    const notPrevented = fireEvent.paste(name, { clipboardData: clipboard([csv("a.csv")]) });

    expect(notPrevented).toBe(true);
    expect(uploadIntents(api.requests)).toHaveLength(0);
  });

  it("colar mais arquivos que o teto avisa sem enviar nenhum", async () => {
    const { api } = await setup();
    const six = ["1", "2", "3", "4", "5", "6"].map((n) => csv(`${n}.csv`));

    fireEvent.paste(document, { clipboardData: clipboard(six) });

    const message =
      "Você colou 6 arquivos; esta receita aceita até 5 por execução. Nada foi enviado: cole menos arquivos de cada vez.";
    await waitFor(() => {
      expect(screen.getAllByRole("status").some((region) => region.textContent === message)).toBe(
        true,
      );
    });
    expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
      descriptionContaining(message),
    );
    expect(uploadIntents(api.requests)).toHaveLength(0);
    expect(screen.getByText("Nenhum arquivo escolhido")).toBeInTheDocument();
  });

  it("testar com exemplo depois de colar demais tira o aviso da colagem", async () => {
    const { fetchSample } = fakeSampleFetch({ body: "nome\nAna\n" });
    const { user } = await setup({ fetchSample });
    const six = ["1", "2", "3", "4", "5", "6"].map((n) => csv(`${n}.csv`));
    fireEvent.paste(document, { clipboardData: clipboard(six) });
    const message =
      "Você colou 6 arquivos; esta receita aceita até 5 por execução. Nada foi enviado: cole menos arquivos de cada vez.";
    expect(await screen.findAllByText(message)).not.toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Testar com arquivo de exemplo" }));

    await waitUntilSent(1);
    expect(screen.queryByText(message)).toBeNull();
  });

  it("colar fora da Bancada não faz nada", async () => {
    const { api, unmount } = await setup();
    unmount();

    const notPrevented = fireEvent.paste(document, { clipboardData: clipboard([csv("a.csv")]) });

    expect(notPrevented).toBe(true);
    expect(uploadIntents(api.requests)).toHaveLength(0);
  });
});

/** Colagem de uma pasta copiada no gerenciador de arquivos: o item da pasta e um `File` de 0 B. */
function clipboardWithFolder(dir: FakeEntry) {
  return { ...clipboard([new File([], dir.name)]), items: [fakeItem(dir)] };
}

function statusWith(message: string): boolean {
  return screen.getAllByRole("status").some((region) => region.textContent === message);
}

describe("Bancada: pasta inteira", () => {
  afterEach(() => {
    Reflect.deleteProperty(HTMLInputElement.prototype, "webkitdirectory");
  });

  it("colar uma pasta com mais arquivos que o teto avisa sem enviar nenhum", async () => {
    const { api } = await setup();
    const six = ["1", "2", "3", "4", "5", "6"].map((n) => fakeFile(`${n}.csv`));

    const notPrevented = fireEvent.paste(document, {
      clipboardData: clipboardWithFolder(fakeDir("tabelas", [six])),
    });

    expect(notPrevented).toBe(false);
    const message =
      "A pasta tem mais de 5 arquivos; esta receita aceita até 5 por execução. Escolha uma pasta menor ou os arquivos um a um.";
    await waitFor(() => {
      expect(statusWith(message)).toBe(true);
    });
    expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
      descriptionContaining(message),
    );
    expect(uploadIntents(api.requests)).toHaveLength(0);
    expect(screen.getByText("Nenhum arquivo escolhido")).toBeInTheDocument();
  });

  it("colar pasta com subpastas acima do teto, somando todas, também não envia nada", async () => {
    const { api } = await setup();
    const dir = fakeDir("raiz", [
      [
        fakeDir("jan", [[fakeFile("1.csv"), fakeFile("2.csv"), fakeFile("3.csv")]]),
        fakeDir("fev", [[fakeFile("4.csv"), fakeFile("5.csv"), fakeFile("6.csv")]]),
      ],
    ]);

    fireEvent.paste(document, { clipboardData: clipboardWithFolder(dir) });

    await waitFor(() => {
      expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
        descriptionContaining("A pasta tem mais de 5 arquivos"),
      );
    });
    expect(uploadIntents(api.requests)).toHaveLength(0);
  });

  it("colar pasta com subpastas, arquivo vazio e oculto envia os arquivos e conta o que ficou de fora", async () => {
    await setup();
    const dir = fakeDir("raiz", [
      [
        fakeFile(".DS_Store"),
        fakeFile("vazio.csv", ""),
        fakeDir("sub", [[fakeFile("b.csv")]]),
        fakeFile("a.csv"),
      ],
    ]);

    fireEvent.paste(document, { clipboardData: clipboardWithFolder(dir) });

    await waitUntilSent(3);
    expect(screen.getByRole("list", { name: "Ordem de processamento" })).toHaveTextContent(
      /a\.csv.*b\.csv.*vazio\.csv/,
    );
    const notice = "3 arquivos colados. 1 arquivo(s) oculto(s) ou de sistema ficaram de fora.";
    expect(statusWith(notice)).toBe(true);
    expect(screen.getByText(notice)).toBeVisible();
  });

  it("colar pasta com entrada que não é arquivo regular envia o resto e diz o que ficou de fora", async () => {
    await setup();
    const dir = fakeDir("raiz", [[fakeFile("a.csv"), fakeSpecial("fila")]]);

    fireEvent.paste(document, { clipboardData: clipboardWithFolder(dir) });

    await waitUntilSent(1);
    expect(statusWith("1 arquivo colado. 1 item não pôde ser lido e ficou de fora.")).toBe(true);
  });

  it("pasta só com ocultos não envia nada e diz por quê", async () => {
    const { api } = await setup();

    fireEvent.paste(document, {
      clipboardData: clipboardWithFolder(fakeDir("raiz", [[fakeFile(".DS_Store")]])),
    });

    await waitFor(() => {
      expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
        descriptionContaining(
          "A pasta não tem arquivos para enviar. 1 arquivo(s) oculto(s) ou de sistema ficaram de fora.",
        ),
      );
    });
    expect(uploadIntents(api.requests)).toHaveLength(0);
  });

  it("pasta colada que termina de ser lida depois de sair da Bancada não envia nada", async () => {
    const { api, unmount } = await setup();

    fireEvent.paste(document, {
      clipboardData: clipboardWithFolder(fakeDir("raiz", [[fakeFile("a.csv")]])),
    });
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(uploadIntents(api.requests)).toHaveLength(0);
  });

  it("pasta colada com a Bancada ficando ocupada no meio da leitura é descartada com aviso", async () => {
    const { user, api } = await setup();
    await chooseFiles(user, ["a.csv"]);
    await waitUntilSent(1);
    const held = fakeHeldDir("raiz", [fakeFile("b.csv")]);

    fireEvent.paste(document, { clipboardData: clipboardWithFolder(held.entry) });
    await user.click(screen.getByRole("button", { name: "Remover a.csv" }));
    await act(async () => {
      held.release();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    await waitFor(() => {
      expect(statusWith("Colagem cancelada: a Bancada está ocupada.")).toBe(true);
    });
    expect(uploadIntents(api.requests)).toHaveLength(1);
    expect(screen.queryByText("b.csv")).not.toBeInTheDocument();
  });

  it("pasta com entradas demais para ler diz isso, sem falar em arquivos", async () => {
    const { api } = await setup();
    const empties = Array.from({ length: 10_001 }, (_, i) => fakeDir(`d${String(i)}`, []));

    fireEvent.paste(document, {
      clipboardData: clipboardWithFolder(fakeDir("casa", [empties])),
    });

    await waitFor(() => {
      expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
        descriptionContaining(
          "A pasta tem pastas e itens demais para ler de uma vez. Escolha uma pasta menor ou os arquivos um a um.",
        ),
      );
    });
    expect(uploadIntents(api.requests)).toHaveLength(0);
  });

  it("escolher pasta acima do teto avisa sem enviar", async () => {
    Object.defineProperty(HTMLInputElement.prototype, "webkitdirectory", {
      configurable: true,
      value: false,
      writable: true,
    });
    const { user, api } = await setup();
    const six = ["1", "2", "3", "4", "5", "6"].map((n) => {
      const file = csv(`${n}.csv`);
      Object.defineProperty(file, "webkitRelativePath", { value: `tabelas/${n}.csv` });
      return file;
    });

    await user.upload(screen.getByLabelText("Escolher pasta"), six);

    expect(screen.getByLabelText("Escolher arquivos")).toHaveAccessibleDescription(
      descriptionContaining("A pasta tem mais de 5 arquivos"),
    );
    expect(uploadIntents(api.requests)).toHaveLength(0);
  });

  it("escolher pasta dentro do teto envia e anuncia", async () => {
    Object.defineProperty(HTMLInputElement.prototype, "webkitdirectory", {
      configurable: true,
      value: false,
      writable: true,
    });
    const { user } = await setup();
    const two = ["a", "b"].map((n) => {
      const file = csv(`${n}.csv`);
      Object.defineProperty(file, "webkitRelativePath", { value: `tabelas/${n}.csv` });
      return file;
    });

    await user.upload(screen.getByLabelText("Escolher pasta"), two);

    await waitUntilSent(2);
    expect(statusWith("2 arquivos da pasta adicionados.")).toBe(true);
  });
});
