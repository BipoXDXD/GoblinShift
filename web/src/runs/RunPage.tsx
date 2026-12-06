import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, Download } from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";
import { z } from "zod";

import { useApiClient } from "../api/ApiClientContext";
import type { ApiResponse } from "../api/response";
import {
  isTelemetryPlaceholder,
  telemetryGeneration,
  useClientTelemetry,
} from "../telemetry/TelemetryContext";
import { clientErrorCode, classifyResultAvailability } from "../telemetry/classification";
import { recordObservation } from "../telemetry/observations";
import { useStageObservation } from "../telemetry/useStageObservation";
import { NotFoundPage } from "../app/NotFoundPage";
import { workbenchPath } from "../app/paths";
import { useNow } from "../app/useNow";
import { GoblinIllustration, type GoblinState } from "../art/GoblinIllustration";
import { FocusHeading } from "../components/a11y/FocusHeading";
import { LiveRegion } from "../components/a11y/LiveRegion";
import { EmptyState } from "../components/feedback/EmptyState";
import {
  FailureNotice,
  guidanceAnnouncement,
  isGuidance,
} from "../components/feedback/FailureNotice";
import { buttonClassName } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { StatusBadge } from "../components/ui/StatusBadge";
import { Steps } from "../components/ui/Steps";
import { findRecipe } from "../recipes/registry";
import { TEXT } from "../text";
import type { Run, RunStatus } from "./api";
import { useCompletionAlert } from "./alerts";
import { CancelRun } from "./CancelRun";
import { CompletionAlertToggle } from "./CompletionAlertToggle";
import type { ResultReference, RunResults as RunResultsData } from "./commands";
import { artifactDownloadPath, getRunResultsResponse } from "./commands";
import { unavailableReason } from "./availability";
import {
  DOWNLOAD_FAILURE_PARAM,
  downloadFailureCode,
  type DownloadFailureCode,
} from "./downloadFailure";
import { DownloadFailureNotice } from "./DownloadFailureNotice";
import { isTerminalStatus } from "./polling";
import { ResultPreview } from "./preview/ResultPreview";
import { ResultsAvailability } from "./ResultsAvailability";
import { ReuseArtifactMenu } from "./ReuseArtifactMenu";
import { RunItems } from "./RunItems";
import { useRunPolling } from "./useRunPolling";

const T = TEXT.run;
/** De quanto em quanto tempo o prazo dos resultados é recontado com a tela aberta. */
const RETENTION_TICK_MS = 60_000;
const runIdSchema = z.uuid();

const SUCCEEDED: ReadonlySet<RunStatus> = new Set(["succeeded", "succeeded_with_warnings"]);
/** Estados em que a fase atual diz algo: há trabalho em curso. */
const WORKING: ReadonlySet<RunStatus> = new Set(["running", "stopping"]);
/** Goblin de cada estado; a cancelada fica sem, porque não é espera, sucesso nem erro. */
const GOBLIN_OF_STATUS: Readonly<Record<RunStatus, GoblinState | null>> = {
  queued: "carregando",
  running: "carregando",
  stopping: "carregando",
  succeeded: "sucesso",
  succeeded_with_warnings: "sucesso",
  failed: "erro",
  canceled: null,
};

/**
 * Rota de uma execução: o id da URL só vira consulta se for um UUID. `now` é o relógio do
 * servidor (serverClock.ts), que dá o prazo dos resultados.
 */
export function RunPage({ now }: { readonly now: () => number }): ReactElement {
  const parsed = runIdSchema.safeParse(useParams()["runId"]);
  if (!parsed.success) {
    return <NotFoundPage />;
  }
  return <RunView key={parsed.data} runId={parsed.data} now={now} />;
}

/**
 * Execução e resultado na mesma rota (2.2): estado por polling que respeita o Retry-After,
 * mudanças anunciadas em `aria-live` e, ao concluir, os downloads.
 */
function RunView({
  runId,
  now,
}: {
  readonly runId: string;
  readonly now: () => number;
}): ReactElement {
  const location: { readonly state: unknown } = useLocation();
  const marker = z.object({ clientObservation: z.string() }).safeParse(location.state);
  const { query, announcement, acknowledge, failure } = useRunPolling(runId, {
    observationMarker: marker.success ? marker.data.clientObservation : undefined,
  });
  const telemetry = useClientTelemetry();
  const [downloadFailure, dismissDownloadFailure] = useDownloadFailure();
  const reportedDownloadFailure = useRef(false);
  useEffect(() => {
    if (
      downloadFailure !== null &&
      !reportedDownloadFailure.current &&
      !isTelemetryPlaceholder(telemetry)
    ) {
      reportedDownloadFailure.current = true;
      recordObservation(telemetry, {
        stage: "result",
        outcome: "rejected",
        error_code: clientErrorCode(downloadFailure),
        duration_ms: 0,
        observation: "partial",
        ...(query.data === undefined ? {} : { run_id: runId }),
      });
    }
  }, [telemetry, downloadFailure, runId, query.data]);
  const run = query.data;
  useCompletionAlert(run);
  const header = useRef<HTMLDivElement>(null);
  // O título é o alvo estável quando o Avisar quando terminar some com o foco nele.
  const focusTitle = useCallback(() => {
    header.current?.querySelector("h1")?.focus();
  }, []);
  // O convite para entrar (ou aceitar os termos) não é alerta; anunciado aqui, uma vez só.
  const showsGuidance = failure !== null && isGuidance(failure);
  const guidanceText = failure === null ? null : guidanceAnnouncement(failure);
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <div ref={header} className="flex flex-col gap-2">
        {run !== undefined && <BackToWorkbench recipeId={run.recipe_id} />}
        <FocusHeading>{T.title}</FocusHeading>
      </div>
      <LiveRegion message={guidanceText ?? announcement} visuallyHidden />
      {run === undefined && query.isPending && <p className="text-fg-muted">{T.loading}</p>}
      {failure !== null && <FailureNotice error={failure} messages={{ NOT_FOUND: T.notFound }} />}
      {/* Os resultados sobem para antes do cartão de estado e do detalhe por arquivo: a goblin em
          destaque empurraria o Baixar para fora da primeira tela, no celular e no notebook de
          1280×800. A ordem do DOM (e a do Tab, que só passa pelos links dos resultados e pela nova
          execução) continua a mesma. */}
      {run !== undefined && (
        <div className="order-1 flex flex-col gap-8">
          <RunDetails
            run={run}
            actions={
              // Com o convite na tela, o Cancelar só abriria um segundo convite: sem sessão, a
              // ação some e os dados já carregados ficam. Os resultados só aparecem no estado
              // terminal, em que o polling já parou e não há 401 dele.
              showsGuidance ? null : (
                <div className="flex flex-wrap items-start gap-3">
                  <CancelRun runId={run.id} status={run.status} onAnnounced={acknowledge} />
                  <CompletionAlertToggle
                    finished={isTerminalStatus(run.status)}
                    onLeave={focusTitle}
                  />
                </div>
              )
            }
          />
          {run.items.length > 0 && <RunItems items={run.items} summary={run.summary} />}
        </div>
      )}
      {run !== undefined && SUCCEEDED.has(run.status) && (
        <RunResults
          runId={run.id}
          recipeId={run.recipe_id}
          now={now}
          downloadFailure={downloadFailure}
          onDownload={dismissDownloadFailure}
        />
      )}
      {run !== undefined && (
        <div className="order-2">
          <NewRunLink recipeId={run.recipe_id} />
        </div>
      )}
    </div>
  );
}

/**
 * A falha do download que voltou à tela com `?falha=<code>` (64a). Lida uma vez e guardada em
 * estado; o parâmetro sai da URL com `replace`, para recarregar ou voltar não repetir o aviso.
 */
function useDownloadFailure(): readonly [DownloadFailureCode | null, () => void] {
  const [searchParams, setSearchParams] = useSearchParams();
  const [code, setCode] = useState(() => downloadFailureCode(searchParams));
  useEffect(() => {
    if (!searchParams.has(DOWNLOAD_FAILURE_PARAM)) {
      return;
    }
    const next = new URLSearchParams(searchParams);
    next.delete(DOWNLOAD_FAILURE_PARAM);
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);
  const dismiss = useCallback(() => {
    setCode(null);
  }, []);
  return [code, dismiss];
}

function BackToWorkbench({ recipeId }: { readonly recipeId: string }): ReactElement | null {
  const recipe = findRecipe(recipeId);
  if (recipe === null) {
    return null;
  }
  return (
    <Link
      to={workbenchPath(recipe.id)}
      className="inline-flex min-h-11 items-center gap-1 self-start text-sm font-semibold"
    >
      <ChevronLeft aria-hidden="true" className="size-4" />
      {T.backToWorkbench(recipe.title)}
    </Link>
  );
}

interface RunDetailsProps {
  readonly run: Run;
  /** Ações que exigem sessão (o Cancelar), ou `null` quando a tela pede para entrar de novo. */
  readonly actions: ReactNode;
}

/**
 * Cartão de estado. Os rótulos que só repetiriam o óbvio ficam para o leitor de tela (`sr-only`):
 * o selo já diz o estado e o texto grande diz a fase (RUI cap. 2, "Labels are a last resort").
 */
function RunDetails({ run, actions }: RunDetailsProps): ReactElement {
  const recipe = findRecipe(run.recipe_id);
  const { phase, processed, total } = run.progress;
  const flavor = flavorOf(run.status);
  const goblin = GOBLIN_OF_STATUS[run.status];
  return (
    <Card>
      <div className="flex flex-col gap-6 md:flex-row md:items-start">
        <div className="flex flex-1 flex-col gap-6">
          <dl className="flex flex-wrap items-center justify-between gap-3">
            <Detail label={T.status} hiddenLabel>
              <StatusBadge status={run.status} />
            </Detail>
            <Detail label={T.recipe} hiddenLabel>
              <span className="text-fg-muted">{recipe?.title ?? run.recipe_id}</span>
            </Detail>
          </dl>
          {flavor !== null && <p className="text-fg-muted">{flavor}</p>}
          {phase !== null && (
            <dl>
              <Detail label={T.phase} hiddenLabel>
                <span className="text-lg font-semibold text-fg">{T.phases[phase]}</span>
              </Detail>
            </dl>
          )}
          {phase !== null && WORKING.has(run.status) && <Steps phase={phase} />}
          <dl className="flex flex-col gap-6">
            {total > 0 && (
              <Detail label={T.progress}>
                <span className="flex flex-col gap-2">
                  <span className="tabular-nums">{T.progressValue(processed, total)}</span>
                  <progress aria-label={T.progress} value={processed} max={total} />
                </span>
              </Detail>
            )}
            {run.status === "queued" && (
              <Detail label={T.queueAhead}>
                <span className="tabular-nums">{run.queue_ahead}</span>
              </Detail>
            )}
            {run.error !== null && (
              <Detail label={T.failureReason}>
                <span className="font-semibold text-danger-fg">{run.error.message}</span>
              </Detail>
            )}
            <Detail label={T.attempt}>
              <span className="tabular-nums">{run.attempt}</span>
            </Detail>
          </dl>
          {actions}
        </div>
        {/* Depois do texto: o leitor de tela ouve o estado antes da goblin, e no celular ela fica
            embaixo, sem empurrar o estado para fora da primeira dobra. */}
        {goblin !== null && <GoblinIllustration state={goblin} rotationKey={run.id} />}
      </div>
    </Card>
  );
}

interface DetailProps {
  readonly label: string;
  /** Rótulo só para o leitor de tela, quando o valor já se explica na tela. */
  readonly hiddenLabel?: boolean;
  readonly children: ReactNode;
}

function Detail({ label, hiddenLabel = false, children }: DetailProps): ReactElement {
  return (
    <div className="flex flex-col gap-1">
      <dt className={hiddenLabel ? "sr-only" : "text-sm text-fg-muted"}>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** Uma frase leve da voz (D11), só na espera e no sucesso; nunca no erro. */
function flavorOf(status: RunStatus): string | null {
  if (status === "queued") {
    return T.flavor.queued;
  }
  return SUCCEEDED.has(status) ? T.flavor.succeeded : null;
}

interface RunResultsProps {
  readonly runId: string;
  readonly recipeId: string;
  readonly now: () => number;
  /** Falha do download que voltou à tela, mostrada acima da lista; some ao baixar de novo. */
  readonly downloadFailure: DownloadFailureCode | null;
  readonly onDownload: () => void;
}

interface ObservedResultsResponse extends ApiResponse<RunResultsData> {
  readonly telemetryGeneration: number | null;
}

function RunResults({
  runId,
  recipeId,
  now,
  downloadFailure,
  onDownload,
}: RunResultsProps): ReactElement {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const telemetry = useClientTelemetry();
  const [observesStart] = useState(
    () => queryClient.getQueryData(["runs", runId, "results"]) === undefined,
  );
  const headingId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const results = useQuery({
    queryKey: ["runs", runId, "results"] as const,
    queryFn: async ({ signal }): Promise<ObservedResultsResponse> => {
      // Capturar antes do await: resposta/callback A nunca adota a geração B.
      const generation = telemetryGeneration(telemetry);
      const response = await getRunResultsResponse(client, runId, signal);
      return { ...response, telemetryGeneration: generation };
    },
    select: (response) => response.data,
    retry: false,
  });
  const response = queryClient.getQueryData<ObservedResultsResponse>(["runs", runId, "results"]);
  useStageObservation({
    telemetry,
    stage: "result",
    runId,
    complete: observesStart,
    requestId: response?.requestId,
    result: results.data === undefined ? null : classifyResultAvailability(results.data),
    error: results.error,
    recovered: results.isSuccess,
  });
  const download = (): void => {
    const generation = telemetryGeneration(telemetry);
    const validated = queryClient.getQueryData<ObservedResultsResponse>(["runs", runId, "results"]);
    if (
      generation !== null &&
      validated?.telemetryGeneration === generation &&
      validated.data === results.data
    ) {
      recordObservation(telemetry, {
        stage: "result",
        outcome: "download_started",
        duration_ms: 0,
        observation: "partial",
        run_id: runId,
      });
    }
    onDownload();
  };
  // Anda com a tela aberta (o selo passa a aviso nas últimas horas) e se acerta a cada leitura.
  const nowMs = useNow(now, RETENTION_TICK_MS, results.dataUpdatedAt);
  return (
    <Card as="section" aria-labelledby={headingId}>
      {/* tabIndex -1: recebe o foco quando Apagar agora some com ele. */}
      <h2
        id={headingId}
        ref={heading}
        tabIndex={-1}
        className="mb-6 font-display text-xl font-semibold text-fg"
      >
        {T.results.heading}
      </h2>
      {/* Reserva a altura do Baixar com a data: no celular este cartão fica acima do de estado, e
          crescer depois empurraria tudo o que vem embaixo (CLS). */}
      {results.isPending && <p className="min-h-24 text-fg-muted">{T.results.loading}</p>}
      {results.error !== null && (
        // 404 aqui é a execução que sumiu: o texto geral manda conferir uma lista que a tela não tem.
        <FailureNotice
          error={results.error}
          headingLevel={3}
          messages={{ NOT_FOUND: T.notFound }}
        />
      )}
      {results.data !== undefined && (
        <>
          {downloadFailure !== null && (
            <div className="mb-6">
              <DownloadFailureNotice code={downloadFailure} headingLevel={3} />
            </div>
          )}
          <ResultsAvailability
            runId={runId}
            results={results.data}
            nowMs={nowMs}
            onDeleted={() => heading.current?.focus()}
          >
            <ResultFiles results={results.data} recipeId={recipeId} onDownload={download} />
          </ResultsAvailability>
        </>
      )}
    </Card>
  );
}

/**
 * O pacote com tudo é a ação primária da tela (Baixar); os arquivos avulsos são links (pirâmide de
 * ações, RUI cap. 2). Download sempre por navegação, nunca por fetch (2.2), e sem o atributo
 * `download`: o `attachment` da API decide, e a recusa volta à tela com `?falha=` (64a).
 */
function ResultFiles({
  results,
  recipeId,
  onDownload,
}: {
  readonly results: RunResultsData;
  readonly recipeId: string;
  readonly onDownload: () => void;
}): ReactElement {
  if (!results.published || results.artifacts.length === 0) {
    return (
      <EmptyState title={T.results.empty} headingLevel={3}>
        <p>{T.results.emptyHint}</p>
      </EmptyState>
    );
  }
  const packages = results.artifacts.filter((artifact) => artifact.role === "package");
  // Previews (saída e entrada) não são downloads: aparecem junto da saída de que derivam (ADR 037, D18).
  const others = results.artifacts.filter(
    (artifact) =>
      artifact.role !== "package" &&
      artifact.role !== "preview" &&
      artifact.role !== "source_preview",
  );
  const previews = artifactsBySource(results.artifacts, "preview");
  const sourcePreviews = artifactsBySource(results.artifacts, "source_preview");
  return (
    <div className="flex flex-col gap-6">
      {packages.map((artifact) => {
        const reason = unavailableReason(artifact.availability, results.expires_at);
        return reason === null ? (
          <a
            key={artifact.artifact_id}
            href={artifactDownloadPath(artifact.artifact_id)}
            onClick={onDownload}
            // Nome sem espaço quebra em qualquer ponto em vez de empurrar a página (WCAG 1.4.10).
            className={`${buttonClassName({ variant: "primary", size: "lg" })} wrap-anywhere`}
          >
            <Download aria-hidden="true" className="size-6" />
            {T.results.download(artifact.file_name)}
            {/* Espaço fora do sr-only, que fora do fluxo perde o espaço inicial (HomePage). */}{" "}
            <span className="sr-only">({T.results.roles[artifact.role]})</span>
          </a>
        ) : (
          <p key={artifact.artifact_id}>
            <UnavailableFile reference={artifact} reason={reason} />
          </p>
        );
      })}
      {others.length > 0 && (
        <div className="flex flex-col gap-2">
          {packages.length > 0 && (
            <h3 className="text-sm font-semibold text-fg-muted">{T.results.otherFiles}</h3>
          )}
          <ul className={previews.size > 0 ? "flex flex-col gap-6" : "flex flex-col gap-2"}>
            {others.map((artifact) => {
              const reason = unavailableReason(artifact.availability, results.expires_at);
              const preview = previews.get(artifact.artifact_id);
              const sourcePreview = sourcePreviews.get(artifact.artifact_id);
              return (
                <li key={artifact.artifact_id} className="flex flex-col gap-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <span className="flex flex-wrap items-baseline gap-x-2">
                      {reason === null ? (
                        <>
                          <a
                            href={artifactDownloadPath(artifact.artifact_id)}
                            onClick={onDownload}
                            className="inline-flex min-h-11 items-center font-mono text-sm wrap-anywhere"
                          >
                            {T.results.download(artifact.file_name)}
                          </a>
                          <span className="text-sm text-fg-muted">
                            ({T.results.roles[artifact.role]})
                          </span>
                        </>
                      ) : (
                        <UnavailableFile reference={artifact} reason={reason} />
                      )}
                    </span>
                    {reason === null && artifact.role === "output" && (
                      <ReuseArtifactMenu artifact={artifact} currentRecipeId={recipeId} />
                    )}
                  </div>
                  {/* Saída indisponível já diz o motivo; o preview dela só o repetiria. */}
                  {reason === null && preview !== undefined && (
                    <ResultPreview
                      source={artifact}
                      preview={preview}
                      sourcePreview={sourcePreview}
                    />
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

/** O primeiro artefato derivado (`preview` ou `source_preview`) de cada saída, pelo id dela. */
function artifactsBySource(
  artifacts: readonly ResultReference[],
  role: "preview" | "source_preview",
): ReadonlyMap<string, ResultReference> {
  const bySource = new Map<string, ResultReference>();
  for (const artifact of artifacts) {
    const source = artifact.source_artifact_id;
    if (artifact.role === role && source !== null && !bySource.has(source)) {
      bySource.set(source, artifact);
    }
  }
  return bySource;
}

interface UnavailableFileProps {
  readonly reference: RunResultsData["artifacts"][number];
  readonly reason: string;
}

/** Arquivo que não pode mais ser baixado: o nome, sem link, com o motivo. */
function UnavailableFile({ reference, reason }: UnavailableFileProps): ReactElement {
  return (
    <>
      <span className="font-mono text-sm wrap-anywhere text-fg-muted">{reference.file_name}</span>{" "}
      <span className="text-sm text-fg-muted">
        ({T.results.roles[reference.role]}): {reason}.
      </span>
    </>
  );
}

function NewRunLink({ recipeId }: { readonly recipeId: string }): ReactElement | null {
  const recipe = findRecipe(recipeId);
  if (recipe === null) {
    return null;
  }
  return (
    <p>
      <Link
        to={workbenchPath(recipe.id)}
        className="inline-flex min-h-11 items-center font-semibold"
      >
        {T.newRun}
      </Link>
    </p>
  );
}
