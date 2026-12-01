// A matriz de telas × estados que as specs de contraste, foco, movimento e CSP percorrem. Cada
// entrada abre a tela e espera o estado ficar visível; os estados de execução vêm semeados na API
// falsa, porque a API real não para num estado sob encomenda.
import type { Page, Route } from "@playwright/test";

import { CSV_FILES, PDF_FILES } from "../fixtures/files";
import { AcessoPage } from "../pages/AcessoPage";
import { BancadaPage } from "../pages/BancadaPage";
import { ExecucaoPage } from "../pages/ExecucaoPage";
import { HistoricoPage } from "../pages/HistoricoPage";
import type { FakeApi, RunOverrides, SeededOutput } from "./fakeApi";
import { expect } from "./test";

export interface Screen {
  readonly name: string;
  readonly open: (page: Page, api: FakeApi) => Promise<void>;
  /** Entra na medição do build com o incidente (NOTICE_INCIDENT_SCREENS). */
  readonly incidentBand?: true;
}

const LATER = "2026-10-15T12:00:00Z";
/** Qualquer script do build, com ou sem query: depois da carga, só os pedaços `lazy` pedem. */
const SCRIPT_FILE = /\.js(\?.*)?$/;

/**
 * Amostra com nome em branco, nome só com espaço e uma linha mais longa que o cabeçalho: a tabela
 * da prévia entra na medição com o cabeçalho completado e rotulado. O `<th>` vazio é regra
 * best-practice do axe, fora das WCAG medidas aqui; quem o vigia é o RunPage.test.tsx.
 */
const RAGGED_SAMPLE = Buffer.from("nome,, \nAna,1,2,extra\n");
const RAGGED_CSV: SeededOutput = {
  name: "clientes.csv",
  body: RAGGED_SAMPLE,
  preview: { name: "clientes.csv", body: RAGGED_SAMPLE, contentType: "application/octet-stream" },
};

function runScreen(name: string, overrides: RunOverrides, visibleText: string): Screen {
  return {
    name,
    open: async (page: Page, api: FakeApi): Promise<void> => {
      const execucao = new ExecucaoPage(page);
      await execucao.open(api.seedRun(overrides));
      await expect(page.getByText(visibleText, { exact: true }).first()).toBeVisible();
    },
  };
}

/**
 * Execução concluída com o selo do prazo à vista: `soon` põe o prazo nas 6 h finais (tom de
 * aviso); sem ele, o tom neutro. As duas entram na matriz para o contraste medir os dois tons.
 */
function retentionScreen(name: string, soon: boolean): Screen {
  return {
    name,
    open: async (page: Page, api: FakeApi): Promise<void> => {
      const runId = api.seedRun({ status: "succeeded" });
      if (soon) {
        api.expireResultsSoon(runId);
      }
      await new ExecucaoPage(page).open(runId);
      await expect(page.getByText(/^Disponível até .* · apagado automaticamente em/)).toBeVisible();
    },
  };
}

/**
 * Execuções paradas para as telas de lista: uma de cada estado que a lista pinta diferente, com
 * `extra` concluídas a mais, um minuto mais antigas cada, para passar de uma página. Devolve
 * quantas semeou.
 */
export function seedRunHistory(api: FakeApi, extra = 0): number {
  const recent: readonly RunOverrides[] = [
    { status: "running", deadline_at: LATER, recipe_id: "image-forge" },
    { status: "queued", recipe_id: "downloads-detox" },
    { status: "failed", error: { code: "INPUT_INVALID", message: "CSV inválido." } },
    { status: "succeeded_with_warnings", recipe_id: "image-forge" },
    { status: "canceled" },
    { status: "succeeded" },
  ];
  const all = [
    ...recent,
    ...Array.from({ length: extra }, () => ({ status: "succeeded" as const })),
  ];
  all.forEach((overrides, index) => {
    api.seedRun({ ...overrides, created_at: minutesBefore(HISTORY_START, index) });
  });
  return all.length;
}

const HISTORY_START = Date.parse("2026-10-14T11:59:00Z");

/**
 * O `GET /status` público responde pela própria página: a rota é sem credencial, e a API falsa do
 * contexto só conhece as rotas autenticadas. A rota da página vence a do contexto.
 */
async function routeServiceStatus(
  page: Page,
  response: Parameters<Route["fulfill"]>[0],
): Promise<void> {
  await page.route("**/api/v1/status", (route) => route.fulfill(response));
}

function minutesBefore(startMs: number, minutes: number): string {
  return new Date(startMs - minutes * 60_000).toISOString();
}

export const SCREENS: readonly Screen[] = [
  {
    name: "Oficina",
    incidentBand: true,
    open: async (page: Page): Promise<void> => {
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    },
  },
  {
    name: "Oficina com execuções recentes",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      seedRunHistory(api);
      await page.goto("/");
      await expect(page.getByRole("link", { name: "Ver o histórico completo" })).toBeVisible();
    },
  },
  {
    name: "Histórico vazio",
    open: async (page: Page): Promise<void> => {
      await new HistoricoPage(page).open();
      await expect(page.getByText("Nenhuma execução ainda")).toBeVisible();
    },
  },
  {
    name: "Histórico com Carregar mais",
    incidentBand: true,
    open: async (page: Page, api: FakeApi): Promise<void> => {
      seedRunHistory(api, 25);
      const historico = new HistoricoPage(page);
      await historico.open();
      await expect(page.getByRole("button", { name: "Carregar mais" })).toBeVisible();
    },
  },
  {
    name: "Histórico filtrado, sem resultado",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      seedRunHistory(api);
      await new HistoricoPage(page).open("?estado=stopping&periodo=7d");
      await expect(page.getByText("Nenhuma execução com esses filtros")).toBeVisible();
    },
  },
  {
    name: "Bancada vazia (CSV Janitor)",
    open: async (page: Page): Promise<void> => {
      await new BancadaPage(page).open("csv-janitor");
    },
  },
  {
    name: "Bancada com arquivos (CSV Janitor)",
    open: async (page: Page): Promise<void> => {
      const bancada = new BancadaPage(page);
      await bancada.open("csv-janitor");
      await bancada.addFiles(CSV_FILES);
    },
  },
  {
    name: "Bancada com erros (CSV Janitor)",
    incidentBand: true,
    open: async (page: Page): Promise<void> => {
      const bancada = new BancadaPage(page);
      await bancada.open("csv-janitor");
      await bancada.runButton().click();
      await expect(page.getByText("Corrija os itens abaixo antes de continuar.")).toBeVisible();
    },
  },
  {
    name: "Bancada (Image Forge)",
    open: async (page: Page): Promise<void> => {
      await new BancadaPage(page).open("image-forge");
    },
  },
  {
    name: "Bancada (Downloads Detox)",
    open: async (page: Page): Promise<void> => {
      await new BancadaPage(page).open("downloads-detox");
    },
  },
  {
    // A tela de formulário mais complexa: cartões numa lista reordenável aninhada no formulário,
    // cada um com seus campos, e o mapa de páginas previsto ao lado.
    name: "Bancada do PDF Press montando com as páginas escolhidas",
    open: async (page: Page): Promise<void> => {
      const bancada = new BancadaPage(page);
      await bancada.open("pdf-press");
      await bancada.addFiles(PDF_FILES);
      await bancada.choose("O que fazer com os PDFs", "Montar um PDF com as páginas escolhidas");
      await bancada.press("Adicionar página");
      await bancada.press("Adicionar página");
      await bancada.choose("PDF da página 2", "anexo.pdf");
      const pageMap = page.getByRole("region", { name: "Mapa de páginas previsto" });
      await expect(pageMap.getByText("anexo.pdf, página 1", { exact: true })).toBeVisible();
    },
  },
  {
    // M7: o aviso de origem é o parágrafo que diz por que a Bancada abriu com os padrões. Execução
    // cujos parâmetros a retenção já apagou. Busca pela tag, porque o aviso pode ter papel de
    // status ou de parágrafo.
    name: "Bancada com os padrões e o aviso de origem",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      const runId = api.seedRun({ status: "succeeded", parameters: null });
      await page.goto(`/bancada/csv-janitor?execucao=${runId}`);
      await expect(
        page.locator("p").filter({ hasText: /^Os parâmetros desta execução não estão mais/ }),
      ).toBeVisible();
    },
  },
  {
    name: "Bancada (Media Mill)",
    open: async (page: Page): Promise<void> => {
      await new BancadaPage(page).open("media-mill");
    },
  },
  runScreen("Execução na fila", { status: "queued", queue_ahead: 2 }, "Na fila"),
  runScreen(
    "Execução em andamento",
    {
      status: "running",
      deadline_at: LATER,
      progress: { phase: "processing", processed: 1, total: 3 },
    },
    "Em andamento",
  ),
  {
    // O toggle ligado (D3): a escolha salva e a permissão dada, sem o diálogo do navegador.
    name: "Execução em andamento com aviso",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      await page.addInitScript(() => {
        window.localStorage.setItem("gs-run-alerts", "on");
        Object.defineProperty(Notification, "permission", { get: () => "granted" });
      });
      await new ExecucaoPage(page).open(
        api.seedRun({
          status: "running",
          deadline_at: LATER,
          progress: { phase: "processing", processed: 1, total: 3 },
        }),
      );
      await expect(page.getByRole("button", { name: "Aviso ligado" })).toBeVisible();
    },
  },
  runScreen(
    "Execução concluída",
    { status: "succeeded", progress: { phase: null, processed: 2, total: 2 } },
    "Concluída",
  ),
  runScreen(
    "Execução concluída com avisos e rejeição (detalhe por arquivo)",
    {
      status: "succeeded_with_warnings",
      progress: { phase: null, processed: 3, total: 3 },
      summary: { inputs: 3, ok: 2, rejected: 1, duplicates: 0, outputs: 2 },
      items: [
        {
          position: 0,
          upload_id: "7d3c2a1e-0000-4000-8000-000000000001",
          original_name: "clientes.csv",
          status: "ok",
          error_code: null,
          warnings: ["CSV_FORMULA_CELLS"],
          notices: [],
          counts: { records_read: 1200, filtered_out: 3, written: 1197 },
          duplicate_of: null,
          formula_cells: {
            columns: [
              { name: "saldo", cells: 14 },
              { name: "observação", cells: 1 },
            ],
            more_columns: 2,
          },
          comparison: null,
        },
        {
          position: 1,
          upload_id: "7d3c2a1e-0000-4000-8000-000000000002",
          original_name: null,
          status: "rejected",
          error_code: "CSV_STRUCTURE_INVALID",
          warnings: [],
          notices: [],
          counts: {},
          duplicate_of: null,
          formula_cells: null,
          comparison: null,
        },
        {
          position: 2,
          upload_id: "7d3c2a1e-0000-4000-8000-000000000003",
          original_name: null,
          status: "ok",
          error_code: null,
          warnings: [],
          notices: [],
          counts: { records_read: 10, written: 10 },
          duplicate_of: null,
          formula_cells: null,
          comparison: null,
        },
      ],
    },
    "Arquivo 2",
  ),
  retentionScreen("Execução concluída com o prazo dos resultados", false),
  retentionScreen("Execução concluída com os resultados perto de expirar", true),
  runScreen(
    "Execução que falhou",
    {
      status: "failed",
      error: { code: "INPUT_INVALID", message: "O arquivo clientes-a.csv não é um CSV válido." },
    },
    "Falhou",
  ),
  {
    name: "Execução com prévia de CSV sem cabeçalho completo",
    incidentBand: true,
    open: async (page: Page, api: FakeApi): Promise<void> => {
      await new ExecucaoPage(page).open(api.seedRun({ status: "succeeded" }, [RAGGED_CSV]));
      await expect(page.getByRole("table")).toBeVisible();
    },
  },
  {
    name: "Bancada sem sessão (convite para entrar)",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      api.account.apiKeyValid = false;
      await page.goto("/bancada/csv-janitor");
      await expect(page.getByRole("region", { name: "Entre para continuar" })).toBeVisible();
    },
  },
  {
    name: "Entrar",
    open: async (page: Page): Promise<void> => {
      await page.goto("/entrar");
      await expect(page.getByRole("link", { name: "Entrar com GitHub" })).toBeVisible();
    },
  },
  {
    name: "Login recusado",
    open: async (page: Page): Promise<void> => {
      await page.goto("/?login_error=failed");
      await expect(page.getByRole("alert")).toBeVisible();
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    },
  },
  {
    name: "Acesso com sessão e chaves",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      api.account.seedKey();
      api.account.seedKey({
        revoked_at: "2026-10-05T12:00:00Z",
        last_used_at: "2026-10-04T12:00:00Z",
      });
      api.account.seedKey({ expires_at: "2026-10-02T12:00:00Z" });
      await api.signIn();
      await new AcessoPage(page).open();
      await expect(new AcessoPage(page).keyItems()).toHaveCount(3);
      // Só a ativa oferece Revogar: sem isto, a chave padrão vencida passava calada na matriz.
      await expect(page.getByRole("button", { name: /^Revogar a chave gsk_/ })).toHaveCount(1);
    },
  },
  {
    name: "Acesso com a chave recém-criada",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      await api.signIn();
      const acesso = new AcessoPage(page);
      await acesso.open();
      await expect(await acesso.createKey(["Ler arquivos (files:read)"])).toBeVisible();
    },
  },
  {
    name: "Acesso: confirmar a exclusão da conta",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      await api.signIn();
      const acesso = new AcessoPage(page);
      await acesso.open();
      await expect(await acesso.askDeleteAccount()).toBeVisible();
    },
  },
  {
    name: "Aceite dos termos",
    open: async (page: Page, api: FakeApi): Promise<void> => {
      await api.signIn({ termsAccepted: false });
      await page.goto("/historico");
      await expect(page.getByRole("button", { name: "Aceitar e continuar" })).toBeVisible();
    },
  },
  {
    name: "Termos de Uso",
    open: async (page: Page): Promise<void> => {
      await page.goto("/termos");
      await expect(
        page.getByRole("heading", { level: 1, name: "Termos de Uso do GoblinShift" }),
      ).toBeVisible();
    },
  },
  {
    name: "Guia da API",
    open: async (page: Page): Promise<void> => {
      await page.goto("/acesso/guia-da-api");
      await expect(page.getByRole("list", { name: "Passo a passo" })).toBeVisible();
    },
  },
  {
    name: "Créditos",
    open: async (page: Page): Promise<void> => {
      await page.goto("/creditos");
      await expect(page.getByRole("heading", { level: 1, name: "Créditos" })).toBeVisible();
    },
  },
  {
    name: "Aviso de Privacidade",
    open: async (page: Page): Promise<void> => {
      await page.goto("/privacidade");
      await expect(
        page.getByRole("heading", { level: 1, name: "Aviso de Privacidade do GoblinShift" }),
      ).toBeVisible();
    },
  },
  {
    name: "Acessibilidade",
    open: async (page: Page): Promise<void> => {
      await page.goto("/acessibilidade");
      await expect(
        page.getByRole("heading", {
          level: 1,
          name: "Declaração de Acessibilidade do GoblinShift",
        }),
      ).toBeVisible();
    },
  },
  {
    name: "Estado: tudo normal",
    open: async (page: Page): Promise<void> => {
      await routeServiceStatus(page, {
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          api: "up",
          processing: "normal",
          queue: "free",
          checked_at: "2026-10-14T12:00:00Z",
        }),
      });
      await page.goto("/estado");
      await expect(page.getByText("Livre", { exact: true })).toBeVisible();
    },
  },
  {
    name: "Estado: API fora",
    open: async (page: Page): Promise<void> => {
      await routeServiceStatus(page, {
        status: 503,
        contentType: "application/problem+json",
        headers: { "Retry-After": "5" },
        body: JSON.stringify({
          type: "https://goblinshift.dev/problems/service-unavailable",
          title: "Serviço indisponível",
          status: 503,
          detail: "Tente de novo em instantes.",
          instance: "/api/v1/status",
          code: "SERVICE_UNAVAILABLE",
          request_id: "0b8f3c2e-5d4a-4f1b-9c7e-2a6d8e0f1b3c",
        }),
      });
      await page.goto("/estado");
      await expect(page.getByText("Fora do ar", { exact: true })).toBeVisible();
    },
  },
  {
    name: "Exclusão pedida",
    open: async (page: Page): Promise<void> => {
      await page.goto("/conta-excluida");
      await expect(page.getByRole("heading", { level: 1, name: "Exclusão pedida" })).toBeVisible();
    },
  },
  {
    // M10: a moldura já rodou e só o pedaço da rota seguinte não chega, como num deploy que
    // trocou os arquivos com a aba aberta.
    name: "Tela que não abriu",
    open: async (page: Page): Promise<void> => {
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.route(SCRIPT_FILE, (route) => route.abort());
      await page
        .getByRole("navigation", { name: "Principal" })
        .getByRole("link", { name: "Histórico" })
        .click();
      // Só o pedido de recarregar: a primeira frase do alerta muda no #271.
      await expect(
        page.getByRole("alert").filter({ hasText: "Recarregue a página e tente de novo." }),
      ).toBeVisible();
    },
  },
  {
    // Sem service worker no E2E (serviceWorkers: "block"), a caixa de entrada fica vazia: a
    // página mostra o vencido com todas as receitas, o estado com mais conteúdo.
    name: "Compartilhamento vencido",
    open: async (page: Page): Promise<void> => {
      await page.goto("/compartilhar?id=nao-existe");
      await expect(
        page.getByRole("list", { name: "Receitas para estes arquivos" }).getByRole("link"),
      ).toHaveCount(5);
    },
  },
  {
    name: "Oficina com o compartilhamento indisponível",
    open: async (page: Page): Promise<void> => {
      await page.goto("/?compartilhamento=indisponivel");
      await expect(
        page.getByRole("status").filter({ hasText: "Os arquivos compartilhados não chegaram" }),
      ).toBeVisible();
    },
  },
  {
    name: "Página não encontrada",
    open: async (page: Page): Promise<void> => {
      await page.goto("/nao-existe");
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Página não encontrada");
    },
  },
];

/**
 * Telas do build com o incidente (fase notice-incident): a faixa vermelha sobre uma tela comum,
 * uma lista, um formulário com erro e uma tabela.
 */
export const NOTICE_INCIDENT_SCREENS: readonly Screen[] = SCREENS.filter(
  (screen) => screen.incidentBand === true,
);
