// API falsa do E2E local, dentro do processo do Playwright (context.route). Fala o contrato da
// spec (tipos de src/api/schema.d.ts) e guarda estado por contexto: uploads, execuções que andam a
// cada consulta e artefatos para baixar. Só existe no modo local; com E2E_BASE_URL a suíte usa a
// API real (support/env.ts).
import { createHash, randomUUID } from "node:crypto";

import type { BrowserContext, Request, Route } from "@playwright/test";
import { z } from "zod";

import type { components } from "../../src/api/schema";
import { CATALOG_BODY } from "../../src/test/catalogBody";
import {
  clientTelemetryBatchSchema,
  MAX_BATCH_BYTES,
  type ClientTelemetryBatch,
} from "../../src/telemetry/contract";
import { THUMBNAIL_JPEG } from "../fixtures/files";
import { writeArtifact } from "./artifacts";
import { E2E } from "./env";
import {
  FakeAccount,
  fulfillProblem as fulfillRefusal,
  isRefusal,
  type Principal,
  type SessionOptions,
} from "./fakeAccount";
import { RESULTS_LEFT_MS, RESULTS_URGENT_LEFT_MS, resultsExpiresAt } from "./resultsExpiry";

type Schemas = components["schemas"];
type Run = Schemas["RunResponse"];
type ArtifactReference = Schemas["ResultReferenceResponse"];
type Preset = Schemas["PresetResponse"];

// O pedido sai do bundle, que monta o corpo pela spec; a API falsa lê só o que usa, e um corpo
// fora desse formato derruba o teste com o erro do Zod em vez de seguir com lixo.
const uploadIntentsSchema = z.object({
  items: z.array(z.object({ name: z.string(), size: z.number().int() })),
});
const presetDraftSchema = z.object({
  name: z.string().min(1).max(100),
  recipe_id: z.string(),
  recipe_version: z.number().int(),
  parameters: z.record(z.string(), z.unknown()),
});
const runCommandSchema = z.object({
  recipe_id: z.string(),
  recipe_version: z.number().int(),
  parameters: z.record(z.string(), z.unknown()),
  input_upload_ids: z.array(z.string()),
});
const reuseArtifactSchema = z
  .object({
    filename: z.string().min(1).optional(),
  })
  .strict();

const webhookEventSchema = z.enum(["run.succeeded", "run.failed", "run.canceled"]);
const createWebhookSchema = z
  .object({
    url: z.string().min(10).max(512),
    events: z.array(webhookEventSchema).min(1).max(3),
  })
  .strict();
const patchWebhookSchema = z
  .object({
    enabled: z.boolean().optional(),
    events: z.array(webhookEventSchema).min(1).max(3).optional(),
  })
  .strict();

interface FakeWebhookDelivery {
  readonly id: string;
  readonly event_type: string;
  readonly status: "pending" | "delivered" | "failed" | "canceled";
  readonly attempt_count: number;
  readonly http_status: number | null;
  readonly error_code: string | null;
  readonly latency_ms: number | null;
  readonly run_id: string | null;
  readonly created_at: string;
  readonly delivered_at: string | null;
}

interface FakeWebhookEndpoint {
  readonly id: string;
  readonly url: string;
  events: readonly z.infer<typeof webhookEventSchema>[];
  enabled: boolean;
  secret_prefix: string;
  readonly created_at: string;
  last_delivery: FakeWebhookDelivery | null;
}

// GET /runs: os parâmetros que a interface manda, com os limites da spec (1 a 100 por página).
const runListQuerySchema = z
  .object({
    limit: z.coerce.number().int().min(1).max(100).default(25),
    recipe_id: z.string().max(64).optional(),
    status: z.string().optional(),
    created_from: z.iso.datetime({ offset: true }).optional(),
    cursor: z.string().max(1024).optional(),
  })
  .strict();
type RunListQuery = z.infer<typeof runListQuerySchema>;

/** O que a API falsa guarda de cada POST /runs aceito. */
export type RunCommand = z.infer<typeof runCommandSchema>;

/** Execução com os campos que a matriz de estados troca (status, progresso, erro…). */
type RunDetail = Schemas["RunDetailResponse"];
type RunDetailParts = Pick<RunDetail, "summary" | "items">;

/** Execução com os campos que a matriz de estados troca (status, progresso, erro, itens…). */
export type RunOverrides = Partial<Omit<Run, "id"> & RunDetailParts>;

/** Preview de uma saída semeada, entregue por GET /artifacts/{id da saída}/preview (ADR 037). */
export interface SeededPreview {
  /** Nome que a receita dá ao preview: `.jpg`, `.csv` ou `.json`. */
  readonly name: string;
  readonly body: Buffer;
  /** O que a API real manda: `image/jpeg` para a imagem, bytes opacos para o resto. */
  readonly contentType: "image/jpeg" | "application/octet-stream";
}

/** Saída publicada de uma execução semeada, com ou sem preview. */
export interface SeededOutput {
  readonly name: string;
  readonly body: Buffer;
  readonly preview?: SeededPreview;
  readonly sourcePreview?: SeededPreview;
}

export interface FakeApi {
  /** Lotes analíticos aceitos pela sessão sintética; não são eventos de SLO. */
  readonly clientTelemetry: readonly ClientTelemetryBatch[];
  /** Corpo de cada POST /runs aceito, na ordem. */
  readonly createdRuns: readonly RunCommand[];
  /** Nome de cada upload excluído por DELETE /uploads/{id}, na ordem. */
  readonly deletedUploads: readonly string[];
  /** Pedido que nenhuma rota da API falsa reconhece; o fixture exige lista vazia ao fim. */
  readonly unhandled: readonly string[];
  /** Nome do upload pelo id, para conferir a ordem das entradas de uma execução. */
  uploadName(uploadId: string): string | undefined;
  /**
   * Execução parada num estado, para as telas da matriz; devolve o id. Com `outputs`, os
   * resultados são essas saídas (e os previews delas) no lugar do pacote.
   */
  seedRun(overrides: RunOverrides, outputs?: readonly SeededOutput[]): string;
  /** O prazo das saídas acaba: o /results passa a dizer `expired`, com o vencimento passado. */
  expireResults(runId: string): void;
  /** O prazo das saídas fica nas 6 h finais: o selo do prazo aparece no tom de aviso. */
  expireResultsSoon(runId: string): void;
  /** Sessão, termos e chaves da conta (fakeAccount.ts). */
  readonly account: FakeAccount;
  /** Segredos de webhook emitidos pela API falsa, para checar ausência de vazamento. */
  readonly issuedWebhookSecrets: readonly string[];
  /** Fixa o relógio da API falsa para prazos relativos (ex.: capturas determinísticas da vitrine). */
  setFixedTime(now: Date): void;
  /**
   * Entra com sessão no contexto, como depois do callback do login: com a sessão, a chave do
   * processo de teste deixa de ir (support/apiKey.ts).
   */
  signIn(options?: SessionOptions): Promise<void>;
}

const API_PREFIX = "/api/v1";
// Mesmo intervalo de consulta que a API real devolve (runs.py, POLL_RETRY_AFTER_SECONDS).
const POLL_RETRY_AFTER_SECONDS = "2";
const NOW = "2026-10-14T12:00:00Z";
const LATER = "2026-10-15T12:00:00Z";
// ZIP vazio válido: só o registro de fim do diretório central.
const EMPTY_ZIP = Buffer.from([0x50, 0x4b, 0x05, 0x06, ...new Array<number>(18).fill(0)]);

interface StoredUpload {
  readonly name: string;
  readonly size: number;
  content: Buffer | null;
}

interface StoredRun {
  run: Run;
  /** Resumo e itens da semeada; a criada por POST /runs os deriva das entradas. */
  readonly detail?: RunDetailParts;
  /** Execução criada por POST /runs anda a cada consulta; a semeada fica parada. */
  readonly advances: boolean;
  readonly inputIds: readonly string[];
  readonly outputs: readonly SeededOutput[];
}

/** Cabeçalhos com que a API real entrega o preview (artifacts.py e transfers.py). */
const PREVIEW_PROTECTION_HEADERS: Readonly<Record<string, string>> = {
  "X-Content-Type-Options": "nosniff",
  "Content-Security-Policy": "default-src 'none'; sandbox",
  "Cross-Origin-Resource-Policy": "same-origin",
  "Cache-Control": "no-store",
};

/**
 * Liga a API falsa em todas as páginas do contexto. Pedido sem sessão nem
 * `Authorization: Bearer <apiKey>` recebe 401 AUTHENTICATION_REQUIRED, como na API real: é assim
 * que a suíte prova que a chave só chega pelo processo de teste (support/apiKey.ts) e nunca pelo
 * bundle. A sessão, o CSRF e o aceite dos termos seguem as regras da API (fakeAccount.ts).
 *
 * Os artefatos vão para `artifactsDir`, que o servidor local entrega (support/artifacts.ts).
 */
export async function installFakeApi(
  context: BrowserContext,
  apiKey: string,
  artifactsDir: string,
): Promise<FakeApi> {
  const state = new FakeState(artifactsDir);
  const account = new FakeAccount(context, apiKey);
  await context.route(`**${API_PREFIX}/**`, async (route) => {
    const request = route.request();
    const principal = await account.identify(request);
    if (isRefusal(principal)) {
      await fulfillProblem(route, principal.code, principal);
      return;
    }
    const template = routeTemplate(request);
    const termsRefusal = account.termsRefusal(principal, template);
    if (termsRefusal !== null) {
      await fulfillProblem(route, termsRefusal.code, termsRefusal);
      return;
    }
    if (template === "POST /telemetry/client") {
      if (principal === null) {
        await fulfillProblem(route, "AUTHENTICATION_REQUIRED", { status: 401 });
      } else if (principal.via !== "session") {
        await fulfillProblem(route, "FORBIDDEN", { status: 403 });
      } else if ((request.postDataBuffer()?.byteLength ?? 0) > MAX_BATCH_BYTES) {
        await fulfillProblem(route, "BODY_TOO_LARGE", { status: 413 });
      } else {
        let body: unknown;
        try {
          body = request.postDataJSON();
        } catch {
          await fulfillProblem(route, "VALIDATION_FAILED", { status: 422 });
          return;
        }
        const parsed = clientTelemetryBatchSchema.safeParse(body);
        if (!parsed.success) {
          await fulfillProblem(route, "VALIDATION_FAILED", { status: 422 });
        } else {
          state.clientTelemetry.push(parsed.data);
          await route.fulfill({ status: 204 });
        }
      }
      return;
    }
    if (!(await account.handle(route, principal, template))) {
      await state.handle(route, request, principal);
    }
  });
  await context.route("**/auth/**", async (route) => {
    if (!(await account.handleAuth(route))) {
      const request = route.request();
      state.unhandled.push(`${request.method()} ${new URL(request.url()).pathname}`);
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
    }
  });
  return {
    clientTelemetry: state.clientTelemetry,
    createdRuns: state.createdRuns,
    deletedUploads: state.deletedUploads,
    unhandled: state.unhandled,
    uploadName: (uploadId) => state.uploads.get(uploadId)?.name,
    seedRun: (overrides, outputs) => state.seedRun(overrides, outputs),
    expireResults: (runId) => state.runsWithExpiredOutputs.add(runId),
    expireResultsSoon: (runId) => state.runsExpiringSoon.add(runId),
    account,
    issuedWebhookSecrets: state.issuedWebhookSecrets,
    setFixedTime: (now) => {
      state.nowMs = now.getTime();
    },
    signIn: (options) => account.signIn(new URL(E2E.baseUrl).origin, options),
  };
}

/** "MÉTODO /caminho" sem o /api/v1, com o id das chaves no lugar do valor. */
function routeTemplate(request: Request): string {
  const path = new URL(request.url()).pathname
    .slice(API_PREFIX.length)
    .replace(/^\/api-keys\/[^/]+$/, "/api-keys/{id}");
  return `${request.method()} ${path}`;
}

class FakeState {
  readonly clientTelemetry: ClientTelemetryBatch[] = [];
  readonly uploads = new Map<string, StoredUpload>();
  readonly runs = new Map<string, StoredRun>();
  readonly createdRuns: RunCommand[] = [];
  /** Execuções cujas saídas foram excluídas ou venceram: o /results diz a disponibilidade. */
  readonly runsWithoutOutputs = new Set<string>();
  readonly runsWithExpiredOutputs = new Set<string>();
  readonly runsExpiringSoon = new Set<string>();
  readonly presets = new Map<string, Preset>();
  readonly deletedUploads: string[] = [];
  readonly unhandled: string[] = [];
  nowMs: number | null = null;
  readonly webhooks = new Map<
    string,
    { endpoint: FakeWebhookEndpoint; deliveries: FakeWebhookDelivery[] }
  >();
  readonly issuedWebhookSecrets: string[] = [];
  /** Preview publicado, pelo id da saída de origem. */
  readonly previews = new Map<string, SeededPreview>();
  /** Preview da entrada (antes), pelo id da saída de origem. */
  readonly sourcePreviews = new Map<string, SeededPreview>();
  /** Artefatos publicados, pelo artifact_id, para suportar reuso. */
  readonly publishedArtifacts = new Map<
    string,
    {
      readonly runId: string;
      readonly name: string;
      readonly body: Buffer;
      readonly role: ArtifactReference["role"];
    }
  >();
  readonly #artifactsDir: string;

  constructor(artifactsDir: string) {
    this.#artifactsDir = artifactsDir;
  }

  async handle(route: Route, request: Request, principal: Principal): Promise<void> {
    const path = new URL(request.url()).pathname.slice(API_PREFIX.length);
    const method = request.method();
    const segments = path.split("/").filter((segment) => segment !== "");
    const [resource, id, action] = segments;

    if (resource === "webhooks") {
      await this.handleWebhooks(route, request, principal);
    } else if (method === "GET" && path === "/catalog") {
      await fulfillJson(route, CATALOG_BODY, { status: 200, headers: { ETag: '"catalogo-e2e"' } });
    } else if (method === "POST" && path === "/uploads") {
      await this.createUploads(route, request);
    } else if (method === "PUT" && resource === "uploads" && action === "content" && id) {
      await this.receiveContent(route, request, id);
    } else if (method === "GET" && resource === "uploads" && id && segments.length === 2) {
      await this.getUpload(route, id);
    } else if (resource === "presets" && action === undefined) {
      await this.handlePreset(route, request, id);
    } else if (method === "DELETE" && resource === "uploads" && id && segments.length === 2) {
      await this.deleteUpload(route, id);
    } else if (method === "POST" && path === "/runs") {
      await this.createRun(route, request);
    } else if (method === "GET" && path === "/runs") {
      await this.listRuns(route, request);
    } else if (method === "GET" && resource === "runs" && id && segments.length === 2) {
      await this.pollRun(route, id);
    } else if (method === "POST" && resource === "runs" && id && action === "cancel") {
      await this.cancelRun(route, id);
    } else if (method === "GET" && resource === "runs" && id && action === "results") {
      await this.results(route, id);
    } else if (method === "DELETE" && resource === "runs" && id && action === "artifacts") {
      await this.deleteRunArtifacts(route, id);
    } else if (method === "GET" && resource === "artifacts" && id && action === "download") {
      // O Chromium cancela download vindo do route.fulfill: segue para o servidor local, que
      // entrega o que publishArtifacts gravou (e2e/server/serve-dist.ts).
      await route.continue();
    } else if (method === "GET" && resource === "artifacts" && id && action === "preview") {
      await this.preview(route, id);
    } else if (method === "GET" && resource === "artifacts" && id && action === "source-preview") {
      await this.sourcePreview(route, id);
    } else if (method === "POST" && resource === "artifacts" && id && action === "reuse") {
      await this.reuseArtifact(route, request, id);
    } else {
      this.unhandled.push(`${method} ${path}`);
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
    }
  }

  seedRun(overrides: RunOverrides, outputs: readonly SeededOutput[] = []): string {
    const id = randomUUID();
    const { summary = null, items = [], ...runOverrides } = overrides;
    const run = { ...runBody(id, "csv-janitor"), ...runOverrides };
    this.runs.set(id, {
      run,
      detail: { summary, items },
      advances: false,
      inputIds: [],
      outputs,
    });
    return id;
  }

  private async createUploads(route: Route, request: Request): Promise<void> {
    const { items } = uploadIntentsSchema.parse(request.postDataJSON());
    const created: Schemas["CreatedUpload"][] = items.map(({ name, size }) => {
      const id = randomUUID();
      this.uploads.set(id, { name, size, content: null });
      return {
        id,
        name,
        size,
        state: "created",
        expires_at: LATER,
        content: {
          method: "PUT",
          url: `${API_PREFIX}/uploads/${id}/content`,
          headers: { "Content-Type": "application/octet-stream" },
        },
      };
    });
    await fulfillJson(route, { items: created } satisfies Schemas["CreatedUploads"], {
      status: 201,
    });
  }

  private async receiveContent(route: Route, request: Request, id: string): Promise<void> {
    const upload = this.uploads.get(id);
    const content = request.postDataBuffer() ?? Buffer.alloc(0);
    if (upload === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    if (content.length !== upload.size) {
      await fulfillProblem(route, "BAD_REQUEST", { status: 400 });
      return;
    }
    upload.content = content;
    const received: Schemas["ReceivedContent"] = {
      id,
      state: "ready",
      size: content.length,
      sha256: createHash("sha256").update(content).digest("hex"),
    };
    await fulfillJson(route, received, { status: 200 });
  }

  /**
   * Presets como a API (presets.py): lista por nome, nome único (409), e DELETE só com o `If-Match`
   * da revisão atual (ausente → 428, vencido → 412).
   */
  private async handlePreset(
    route: Route,
    request: Request,
    id: string | undefined,
  ): Promise<void> {
    const method = request.method();
    if (id === undefined) {
      await (method === "POST" ? this.createPreset(route, request) : this.listPresets(route));
      return;
    }
    const preset = this.presets.get(id);
    if (preset === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
    } else if (method === "DELETE") {
      await this.deletePreset(route, request, preset);
    } else {
      await fulfillJson(route, preset, {
        status: 200,
        headers: { ETag: `"${String(preset.revision)}"` },
      });
    }
  }

  private async listPresets(route: Route): Promise<void> {
    const data = [...this.presets.values()].sort((a, b) => a.name.localeCompare(b.name));
    await fulfillJson(route, { data } satisfies Schemas["PresetListResponse"], { status: 200 });
  }

  private async createPreset(route: Route, request: Request): Promise<void> {
    const draft = presetDraftSchema.parse(request.postDataJSON());
    if ([...this.presets.values()].some((preset) => preset.name === draft.name)) {
      await fulfillProblem(route, "STATE_CONFLICT", { status: 409 });
      return;
    }
    const preset: Preset = {
      ...draft,
      id: randomUUID(),
      revision: 1,
      created_at: NOW,
      updated_at: NOW,
    };
    this.presets.set(preset.id, preset);
    await fulfillJson(route, preset, { status: 201, headers: { ETag: '"1"' } });
  }

  private async deletePreset(route: Route, request: Request, preset: Preset): Promise<void> {
    const ifMatch = await request.headerValue("if-match");
    if (ifMatch === null) {
      await fulfillProblem(route, "PRECONDITION_REQUIRED", { status: 428 });
    } else if (ifMatch !== `"${String(preset.revision)}"`) {
      await fulfillProblem(route, "PRECONDITION_FAILED", { status: 412 });
    } else {
      this.presets.delete(preset.id);
      await route.fulfill({ status: 204 });
    }
  }

  /** Como a API: 202 para o próprio upload (repetir também) e 404 para o que nunca existiu. */
  private async deleteUpload(route: Route, id: string): Promise<void> {
    const upload = this.uploads.get(id);
    if (upload === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    this.deletedUploads.push(upload.name);
    await route.fulfill({ status: 202 });
  }

  private async createRun(route: Route, request: Request): Promise<void> {
    const command = runCommandSchema.parse(request.postDataJSON());
    const inputIds = command.input_upload_ids;
    const allReady = inputIds.every((uploadId) => isReceived(this.uploads.get(uploadId)));
    if ((await request.headerValue("idempotency-key")) === null || !allReady) {
      await fulfillProblem(route, "BAD_REQUEST", { status: 400 });
      return;
    }
    this.createdRuns.push(command);
    const id = randomUUID();
    const run = {
      ...runBody(id, command.recipe_id),
      recipe_version: command.recipe_version,
      parameters: command.parameters,
    };
    this.runs.set(id, { run, advances: true, inputIds, outputs: [] });
    const accepted: Schemas["AcceptedRunResponse"] = { ...run, idempotency_expires_at: LATER };
    await fulfillJson(route, accepted, { status: 202 });
  }

  /**
   * As execuções da conta, das mais novas para as mais antigas, com keyset por (created_at, id)
   * como a API real. O cursor guarda o fim da página e os filtros: cursor de outros filtros, ou
   * ilegível, recebe 400, que é o que a interface trata como cursor vencido.
   */
  private async listRuns(route: Route, request: Request): Promise<void> {
    const parsed = runListQuerySchema.safeParse(
      Object.fromEntries(new URL(request.url()).searchParams),
    );
    const cursor = parsed.success ? readCursor(parsed.data) : undefined;
    if (!parsed.success || cursor === null) {
      await fulfillProblem(route, "BAD_REQUEST", { status: 400 });
      return;
    }
    const query = parsed.data;
    const matching = [...this.runs.values()]
      .map((stored) => stored.run)
      .filter((run) => matchesFilters(run, query))
      .sort(newestFirst)
      .filter((run) => cursor === undefined || newestFirst(run, cursor) > 0);
    const data = matching.slice(0, query.limit);
    const last = data.at(-1);
    const next_cursor =
      matching.length > query.limit && last !== undefined ? writeCursor(last, query) : null;
    await fulfillJson(route, { data, next_cursor } satisfies Schemas["RunListResponse"], {
      status: 200,
    });
  }

  /** Fila → em andamento → concluída: uma transição por consulta, como um worker rápido. */
  private async pollRun(route: Route, id: string): Promise<void> {
    const stored = this.runs.get(id);
    if (stored === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    if (stored.run.status === "stopping") {
      stored.run = canceled(stored.run);
    } else if (stored.advances) {
      stored.run = nextState(stored.run, stored.inputIds.length);
    }
    const headers: Record<string, string> = isTerminal(stored.run)
      ? {}
      : { "Retry-After": POLL_RETRY_AFTER_SECONDS };
    const detail: RunDetail = { ...stored.run, ...(stored.detail ?? derivedDetail(stored)) };
    await fulfillJson(route, detail, { status: 200, headers });
  }

  /** Como a API: 404 sem a execução, 409 antes do fim, 202 (também ao repetir) depois. */
  private async deleteRunArtifacts(route: Route, id: string): Promise<void> {
    const stored = this.runs.get(id);
    if (stored === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
    } else if (!isTerminal(stored.run)) {
      await fulfillProblem(route, "STATE_CONFLICT", { status: 409 });
    } else {
      this.runsWithoutOutputs.add(id);
      await route.fulfill({ status: 202 });
    }
  }

  /**
   * Como runs/cancellation.py: a fila cancela na hora (200 `canceled`), o trabalho em curso passa a
   * `stopping` (202) e vira `canceled` na consulta seguinte; terminal devolve o que é (200).
   */
  private async cancelRun(route: Route, id: string): Promise<void> {
    const stored = this.runs.get(id);
    if (stored === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    if (stored.run.status === "queued") {
      stored.run = canceled(stored.run);
    } else if (stored.run.status === "running") {
      stored.run = { ...stored.run, status: "stopping" };
    }
    const outcome: Schemas["CancelResponse"] = {
      id,
      status: stored.run.status,
      error_code: stored.run.error?.code ?? null,
    };
    await fulfillJson(route, outcome, { status: stored.run.status === "stopping" ? 202 : 200 });
  }

  private async results(route: Route, id: string): Promise<void> {
    const stored = this.runs.get(id);
    if (stored === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    if (!isTerminal(stored.run)) {
      await fulfillProblem(route, "STATE_CONFLICT", { status: 409 });
      return;
    }
    const availability = this.availabilityOf(id);
    const artifacts =
      stored.outputs.length > 0
        ? this.publishSeededOutputs(id, stored.outputs, availability)
        : this.publishArtifacts(id, stored, availability);
    const results: Schemas["RunResultsResponse"] = {
      published: true,
      expires_at: this.resultsExpiry(id),
      artifacts,
    };
    await fulfillJson(route, results, { status: 200 });
  }

  /**
   * O vencimento das saídas: o passado se venceram; senão, relativo ao relógio real, que é o que o
   * app usa sem o `Date` da API (resultsExpiry.ts).
   */
  private resultsExpiry(runId: string): string {
    if (this.runsWithExpiredOutputs.has(runId)) {
      return NOW;
    }
    const left = this.runsExpiringSoon.has(runId) ? RESULTS_URGENT_LEFT_MS : RESULTS_LEFT_MS;
    return resultsExpiresAt(this.nowMs ?? Date.now(), left);
  }

  /** Como a API: excluídas valem mais que vencidas; as saídas de uma execução andam juntas. */
  private availabilityOf(runId: string): ArtifactReference["availability"] {
    if (this.runsWithoutOutputs.has(runId)) {
      return "deleted";
    }
    return this.runsWithExpiredOutputs.has(runId) ? "expired" : "available";
  }

  /** Pacote `<receita>.zip` (nome da API real, packaging/spec.py) e um arquivo por entrada. */
  private publishArtifacts(
    runId: string,
    stored: StoredRun,
    availability: ArtifactReference["availability"],
  ): ArtifactReference[] {
    const recipeId = stored.run.recipe_id;
    const outputs: SeededOutput[] = stored.inputIds.flatMap((uploadId) => {
      const upload = this.uploads.get(uploadId);
      return upload?.content ? [{ name: upload.name, body: upload.content }] : [];
    });
    const files: (SeededOutput & { readonly role: "package" | "output" })[] = [
      { role: "package", name: `${recipeId}.zip`, body: EMPTY_ZIP },
      ...(recipeId === "media-mill"
        ? outputs.flatMap((output) => mediaMillOutputs(output, stored.run.parameters))
        : outputs
      ).map((output) => ({ role: "output" as const, ...output })),
    ];
    return files.flatMap(({ role, name, body, preview, sourcePreview }) => {
      const artifactId = randomUUID();
      writeArtifact(this.#artifactsDir, artifactId, {
        fileName: name,
        body,
        contentType: role === "package" ? "application/zip" : "application/octet-stream",
      });
      this.publishedArtifacts.set(artifactId, { runId, name, body, role });
      const reference: ArtifactReference = {
        artifact_id: artifactId,
        logical_name: name,
        role,
        file_name: name,
        availability,
        source_artifact_id: null,
      };
      return [
        reference,
        ...(preview === undefined ? [] : [this.publishPreview(artifactId, preview, availability)]),
        ...(sourcePreview === undefined
          ? []
          : [this.publishSourcePreview(artifactId, sourcePreview, availability)]),
      ];
    });
  }

  /** As saídas semeadas, cada uma seguida do seu preview e source_preview (D18). */
  private publishSeededOutputs(
    runId: string,
    outputs: readonly SeededOutput[],
    availability: ArtifactReference["availability"],
  ): ArtifactReference[] {
    return outputs.flatMap((output) => {
      const artifactId = randomUUID();
      writeArtifact(this.#artifactsDir, artifactId, {
        fileName: output.name,
        body: output.body,
        contentType: "application/octet-stream",
      });
      this.publishedArtifacts.set(artifactId, {
        runId,
        name: output.name,
        body: output.body,
        role: "output",
      });
      const reference: ArtifactReference = {
        artifact_id: artifactId,
        logical_name: output.name,
        role: "output",
        file_name: output.name,
        availability,
        source_artifact_id: null,
      };
      return [
        reference,
        ...(output.preview === undefined
          ? []
          : [this.publishPreview(artifactId, output.preview, availability)]),
        ...(output.sourcePreview === undefined
          ? []
          : [this.publishSourcePreview(artifactId, output.sourcePreview, availability)]),
      ];
    });
  }

  /** Preview da entrada (antes), com papel `source_preview` e o id da saída (D18). */
  private publishSourcePreview(
    sourceId: string,
    sourcePreview: SeededPreview,
    availability: ArtifactReference["availability"],
  ): ArtifactReference {
    this.sourcePreviews.set(sourceId, sourcePreview);
    return {
      artifact_id: randomUUID(),
      logical_name: `previews/source-${sourcePreview.name}`,
      role: "source_preview",
      file_name: sourcePreview.name,
      availability,
      source_artifact_id: sourceId,
    };
  }

  /** Preview de uma saída, com papel `preview` e o id da saída de origem (ADR 037). */
  private publishPreview(
    sourceId: string,
    preview: SeededPreview,
    availability: ArtifactReference["availability"],
  ): ArtifactReference {
    this.previews.set(sourceId, preview);
    return {
      artifact_id: randomUUID(),
      logical_name: `previews/${preview.name}`,
      role: "preview",
      file_name: preview.name,
      availability,
      source_artifact_id: sourceId,
    };
  }

  /** GET /artifacts/{id}/preview: recebe o id da saída; sem preview, 404 como na API. */
  private async preview(route: Route, sourceId: string): Promise<void> {
    const preview = this.previews.get(sourceId);
    if (preview === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: preview.contentType,
      headers: {
        "Content-Disposition": `attachment; filename="${preview.name}"`,
        ...PREVIEW_PROTECTION_HEADERS,
      },
      body: preview.body,
    });
  }

  /** GET /artifacts/{id}/source-preview: recebe o id da saída; sem source_preview, 404. */
  private async sourcePreview(route: Route, sourceId: string): Promise<void> {
    const preview = this.sourcePreviews.get(sourceId);
    if (preview === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: preview.contentType,
      headers: {
        "Content-Disposition": `attachment; filename="${preview.name}"`,
        ...PREVIEW_PROTECTION_HEADERS,
      },
      body: preview.body,
    });
  }

  /** GET /uploads/{id}: metadados de um upload já existente. */
  private async getUpload(route: Route, id: string): Promise<void> {
    const upload = this.uploads.get(id);
    if (upload === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    const details: Schemas["UploadDetails"] = {
      id,
      name: upload.name,
      size: upload.size,
      state: upload.content === null ? "created" : "ready",
      availability: "available",
      sha256:
        upload.content === null ? null : createHash("sha256").update(upload.content).digest("hex"),
      created_at: NOW,
      ready_at: upload.content === null ? null : NOW,
      expires_at: LATER,
    };
    await fulfillJson(route, details, { status: 200 });
  }

  /** POST /artifacts/{id}/reuse: cria um upload `ready` sem copiar bytes (ADR 007). */
  private async reuseArtifact(route: Route, request: Request, artifactId: string): Promise<void> {
    const artifact = this.publishedArtifacts.get(artifactId);
    if (artifact === undefined) {
      await fulfillProblem(route, "NOT_FOUND", { status: 404 });
      return;
    }
    if (artifact.role !== "output" || this.availabilityOf(artifact.runId) !== "available") {
      await fulfillProblem(route, "STATE_CONFLICT", { status: 409 });
      return;
    }
    const rawBody = request.postData();
    const parsed = reuseArtifactSchema.parse(
      rawBody === null || rawBody.trim() === "" ? {} : request.postDataJSON(),
    );
    const baseName = artifact.name.split(/[\\/]/).at(-1) ?? "";
    const chosenName = parsed.filename ?? (baseName === "" ? artifact.name : baseName);
    const uploadId = randomUUID();
    this.uploads.set(uploadId, {
      name: chosenName,
      size: artifact.body.length,
      content: artifact.body,
    });
    const details: Schemas["UploadDetails"] = {
      id: uploadId,
      name: chosenName,
      size: artifact.body.length,
      state: "ready",
      availability: "available",
      sha256: createHash("sha256").update(artifact.body).digest("hex"),
      created_at: NOW,
      ready_at: NOW,
      expires_at: LATER,
    };
    await fulfillJson(route, details, { status: 201 });
  }

  private async handleWebhooks(
    route: Route,
    request: Request,
    principal: Principal,
  ): Promise<void> {
    if (principal?.via !== "session") {
      await fulfillProblem(route, "FORBIDDEN", { status: 403 });
      return;
    }
    const path = new URL(request.url()).pathname.slice(API_PREFIX.length);
    const [, id, action] = path.split("/").filter((segment) => segment !== "");
    const method = request.method();
    if (id === undefined) {
      if (method === "GET") {
        const data = [...this.webhooks.values()].map((item) => item.endpoint);
        await fulfillJson(route, { data }, { status: 200 });
        return;
      }
      if (method === "POST") {
        const parsed = createWebhookSchema.safeParse(request.postDataJSON());
        if (!parsed.success || !parsed.data.url.startsWith("https://")) {
          await fulfillProblem(route, "VALIDATION_FAILED", { status: 422 });
          return;
        }
        const webhookId = randomUUID();
        const prefix = `whsec_${webhookId.slice(0, 6)}`;
        const signingSecret = `${prefix}.CANARY-${randomUUID()}`;
        this.issuedWebhookSecrets.push(signingSecret);
        const endpoint: FakeWebhookEndpoint = {
          id: webhookId,
          url: parsed.data.url,
          events: parsed.data.events,
          enabled: true,
          secret_prefix: prefix,
          created_at: new Date().toISOString(),
          last_delivery: null,
        };
        this.webhooks.set(webhookId, { endpoint, deliveries: [] });
        await fulfillJson(
          route,
          { ...endpoint, signing_secret: signingSecret },
          { status: 201, headers: { "Cache-Control": "no-store" } },
        );
        return;
      }
    }

    if (id !== undefined) {
      const stored = this.webhooks.get(id);
      if (stored === undefined) {
        await fulfillProblem(route, "NOT_FOUND", { status: 404 });
        return;
      }
      if (action === undefined && method === "PATCH") {
        const parsed = patchWebhookSchema.safeParse(request.postDataJSON());
        if (!parsed.success) {
          await fulfillProblem(route, "VALIDATION_FAILED", { status: 422 });
          return;
        }
        if (parsed.data.enabled !== undefined) {
          stored.endpoint.enabled = parsed.data.enabled;
        }
        if (parsed.data.events !== undefined) {
          stored.endpoint.events = parsed.data.events;
        }
        await fulfillJson(route, stored.endpoint, { status: 200 });
        return;
      }
      if (action === undefined && method === "DELETE") {
        this.webhooks.delete(id);
        await route.fulfill({ status: 204 });
        return;
      }
      if (action === "rotate-secret" && method === "POST") {
        const newPrefix = `whsec_${randomUUID().slice(0, 6)}`;
        const signingSecret = `${newPrefix}.CANARY-${randomUUID()}`;
        this.issuedWebhookSecrets.push(signingSecret);
        stored.endpoint.secret_prefix = newPrefix;
        await fulfillJson(
          route,
          { id, secret_prefix: newPrefix, signing_secret: signingSecret },
          { status: 200, headers: { "Cache-Control": "no-store" } },
        );
        return;
      }
      if (action === "test" && method === "POST") {
        const nowIso = new Date().toISOString();
        const delivery: FakeWebhookDelivery = {
          id: randomUUID(),
          event_type: "webhook.test",
          status: "delivered",
          attempt_count: 1,
          http_status: 200,
          error_code: null,
          latency_ms: 48,
          run_id: null,
          created_at: nowIso,
          delivered_at: nowIso,
        };
        stored.endpoint.last_delivery = delivery;
        stored.deliveries.unshift(delivery);
        await fulfillJson(route, delivery, { status: 202 });
        return;
      }
      if (action === "deliveries" && method === "GET") {
        await fulfillJson(route, { data: stored.deliveries }, { status: 200 });
        return;
      }
    }

    this.unhandled.push(`${method} /webhooks${id ? `/${id}` : ""}${action ? `/${action}` : ""}`);
    await fulfillProblem(route, "NOT_FOUND", { status: 404 });
  }
}

const AUDIO_EXTENSIONS: Readonly<Record<string, string>> = {
  wav: "wav",
  flac: "flac",
  mp3: "mp3",
  aac: "m4a",
  opus: "opus",
};

const THUMBNAIL_EXTENSIONS: Readonly<Record<string, string>> = {
  jpeg: "jpg",
  webp: "webp",
  png: "png",
};

/**
 * Media Mill: saídas por vídeo conforme parâmetros v1/v2/v3, nos grupos de `out/` da API real
 * (ADR 036 e ADR 078); a miniatura (ou tira de contato) é também o preview dela (ADR 037).
 */
function mediaMillOutputs(
  { name }: { readonly name: string },
  parameters: Readonly<Record<string, unknown>> | null,
): SeededOutput[] {
  const stem = name.replace(/\.[^.]*$/, "");
  const params = parameters ?? {};
  const extractAudio = params["extract_audio"] !== false;
  const audioFormat = typeof params["audio_format"] === "string" ? params["audio_format"] : "wav";
  const audioExt = AUDIO_EXTENSIONS[audioFormat] ?? "wav";
  const thumbnailCount =
    typeof params["thumbnail_count"] === "number" ? params["thumbnail_count"] : 1;
  const thumbnailFormat =
    typeof params["thumbnail_format"] === "string" ? params["thumbnail_format"] : "jpeg";
  const thumbExt = THUMBNAIL_EXTENSIONS[thumbnailFormat] ?? "jpg";
  const contactSheet = params["contact_sheet"] === true;
  const transcodeVideo = params["transcode_video"] === true;

  const result: SeededOutput[] = [];
  if (extractAudio) {
    result.push({ name: `audio/${stem}.${audioExt}`, body: Buffer.from("RIFF") });
  }
  if (thumbnailCount > 0) {
    const thumbFile = contactSheet
      ? `${stem}-contact-sheet.${thumbExt}`
      : `${stem}-10pct.${thumbExt}`;
    const previewFile = contactSheet ? `${stem}-contact-sheet.jpg` : `${stem}-10pct.jpg`;
    result.push({
      name: `thumbnails/${thumbFile}`,
      body: THUMBNAIL_JPEG,
      preview: { name: previewFile, body: THUMBNAIL_JPEG, contentType: "image/jpeg" },
    });
  }
  if (transcodeVideo) {
    result.push({ name: `video/${stem}.webm`, body: Buffer.from("WEBM") });
  }
  return result;
}

/** Como o worker: itens pendentes enquanto roda; ao concluir, todos ok e o resumo. */
function derivedDetail({ run, inputIds }: StoredRun): RunDetailParts {
  if (run.status === "queued") {
    return { summary: null, items: [] };
  }
  const done = isTerminal(run);
  const items = inputIds.map((uploadId, index) => ({
    position: index,
    upload_id: uploadId,
    original_name: null,
    status: done ? ("ok" as const) : ("pending" as const),
    error_code: null,
    warnings: [],
    notices: [],
    counts: {},
    duplicate_of: null,
    formula_cells: null,
    comparison: null,
  }));
  const count = inputIds.length;
  const summary = done
    ? { inputs: count, ok: count, rejected: 0, duplicates: 0, outputs: count }
    : null;
  return { summary, items };
}

function isReceived(upload: StoredUpload | undefined): boolean {
  return upload !== undefined && upload.content !== null;
}

function matchesFilters(run: Run, query: RunListQuery): boolean {
  return (
    (query.recipe_id === undefined || run.recipe_id === query.recipe_id) &&
    (query.status === undefined || run.status === query.status) &&
    (query.created_from === undefined ||
      Date.parse(run.created_at) >= Date.parse(query.created_from))
  );
}

/** Ordem do GET /runs: created_at decrescente, e o id desempata. */
function newestFirst(a: Pick<Run, "created_at" | "id">, b: Pick<Run, "created_at" | "id">): number {
  const byDate = Date.parse(b.created_at) - Date.parse(a.created_at);
  return byDate !== 0 ? byDate : b.id.localeCompare(a.id);
}

const cursorSchema = z.object({ created_at: z.string(), id: z.string(), filters: z.string() });

function filtersKey({ recipe_id, status, created_from }: RunListQuery): string {
  return JSON.stringify([recipe_id ?? null, status ?? null, created_from ?? null]);
}

function writeCursor(run: Run, query: RunListQuery): string {
  const cursor = { created_at: run.created_at, id: run.id, filters: filtersKey(query) };
  return Buffer.from(JSON.stringify(cursor)).toString("base64url");
}

/** Sem cursor → undefined; cursor ilegível ou de outros filtros → null. */
function readCursor(query: RunListQuery): Pick<Run, "created_at" | "id"> | null | undefined {
  if (query.cursor === undefined) {
    return undefined;
  }
  try {
    const decoded: unknown = JSON.parse(Buffer.from(query.cursor, "base64url").toString("utf8"));
    const cursor = cursorSchema.parse(decoded);
    return cursor.filters === filtersKey(query) ? cursor : null;
  } catch {
    // Cursor forjado ou truncado: a API real também responde 400, sem detalhar.
    return null;
  }
}

function runBody(id: string, recipeId: string): Run {
  return {
    id,
    recipe_id: recipeId,
    recipe_version: 1,
    status: "queued",
    attempt: 1,
    progress: { phase: null, processed: 0, total: 0 },
    queue_ahead: 0,
    created_at: NOW,
    queue_expires_at: LATER,
    deadline_at: null,
    error: null,
    parameters: {},
    preset_id: null,
    preset_revision: null,
    results_expire_at: null,
  };
}

function nextState(run: Run, inputs: number): Run {
  if (run.status === "queued") {
    return {
      ...run,
      status: "running",
      deadline_at: LATER,
      progress: { phase: "processing", processed: 0, total: inputs },
    };
  }
  if (run.status === "running") {
    return {
      ...run,
      status: "succeeded",
      progress: { phase: null, processed: inputs, total: inputs },
    };
  }
  return run;
}

function canceled(run: Run): Run {
  return {
    ...run,
    status: "canceled",
    progress: { ...run.progress, phase: null },
    error: { code: "CANCELED", message: "Execução cancelada." },
  };
}

const TERMINAL: ReadonlySet<Run["status"]> = new Set([
  "succeeded",
  "succeeded_with_warnings",
  "canceled",
  "failed",
]);

function isTerminal(run: Run): boolean {
  return TERMINAL.has(run.status);
}

interface Reply {
  readonly status: number;
  readonly headers?: Record<string, string>;
}

async function fulfillJson(
  route: Route,
  body: unknown,
  { status, headers = {} }: Reply,
): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    headers: { "X-Request-ID": randomUUID(), ...headers },
    body: JSON.stringify(body),
  });
}

async function fulfillProblem(
  route: Route,
  code: Schemas["ProblemCode"],
  { status, headers = {} }: Reply,
): Promise<void> {
  await fulfillRefusal(route, { status, code, headers });
}
