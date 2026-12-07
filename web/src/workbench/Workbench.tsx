import { useMutation } from "@tanstack/react-query";
import {
  Fragment,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactElement,
  type ReactNode,
  type SubmitEvent,
} from "react";
import { ChevronLeft, CircleAlert, CircleCheck, LoaderCircle, Upload, WifiOff } from "lucide-react";
import { Link, useNavigate } from "react-router";

import { useApiClient } from "../api/ApiClientContext";
import { useIdempotencyKey } from "../api/idempotency";
import { ApiError } from "../api/response";
import type { RunCommand } from "../api/types";
import { PATHS, runPath } from "../app/paths";
import { GoblinIllustration } from "../art/GoblinIllustration";
import type { SystemPreset } from "../catalog/api";
import {
  ErrorSummary,
  formIssue,
  type FormField,
  type FormIssue,
} from "../components/a11y/ErrorSummary";
import { FileDropzone } from "../components/a11y/FileDropzone";
import { FocusHeading } from "../components/a11y/FocusHeading";
import { ANNOUNCE_DELAY_MS, LiveRegion } from "../components/a11y/LiveRegion";
import { moveItem, ReorderableList } from "../components/a11y/ReorderableList";
import { EmptyState } from "../components/feedback/EmptyState";
import { asGuidanceCode, FailureNotice } from "../components/feedback/FailureNotice";
import type { DisplayableFailure } from "../components/feedback/ProblemAlert";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { ConfirmDialog } from "../components/ui/ConfirmDialog";
import { formatBytes, formatCount } from "../format";
import { useLocale } from "../i18n/context";
import type { Preset } from "../presets/api";
import {
  withoutUploadBoundParameters,
  type RecipeForm,
  type RecipeModule,
} from "../recipes/registry";
import type { RecipeDraft, RecipeId, RecipeInput } from "../recipes/types";
import { createRun } from "../runs/commands";
import { SharedFilesPrompt } from "../share/SharedFilesPrompt";
import { ShareNotice } from "../share/ShareNotice";
import { useSharedFiles } from "../share/useSharedFiles";
import { TEXT } from "../text";
import { useClientTelemetry } from "../telemetry/TelemetryContext";
import {
  observeStage,
  rememberProcessingStart,
  type StageObserver,
} from "../telemetry/observations";
import { useUploadBatch, type UploadEntry, type UploadServices } from "../upload/useUploadBatch";
import { orderEntries, runInputs, uploadAnnouncement, type RunInputs } from "./inputs";
import { DeletionFailures } from "./DeletionFailures";
import { saveDraft } from "./draft";
import { loadSample } from "./samples";
import { SavePreset } from "./SavePreset";
import { SystemPresets, systemPresetName } from "./SystemPresets";
import { UpdatePreset } from "./UpdatePreset";
import type { FolderPick } from "../upload/folderFiles";
import { UploadEntryView } from "./UploadEntryView";
import { usePasteFiles } from "./usePasteFiles";

const FILES_FIELD_ID = "bancada-arquivos";
// O resumo de erros cita o campo de arquivos pelo título da seção, não pelo botão de escolher.
const filesField = (): FormField => ({
  fieldId: FILES_FIELD_ID,
  label: TEXT.workbench.filesHeading,
});

/** Resultado de uma colagem ou pasta: o que entrou e ficou de fora, ou a recusa no campo. */
type PickNotice =
  | { readonly tone: "info"; readonly message: string }
  | { readonly tone: "error"; readonly message: string };

/** O último ajuste pronto aplicado; `count` remonta os campos também ao reaplicar o mesmo. */
interface AppliedPreset {
  readonly key: string;
  readonly count: number;
}

type PendingRemoval =
  | { readonly kind: "one"; readonly localId: string; readonly name: string }
  | { readonly kind: "all"; readonly count: number };

interface WorkbenchProps {
  readonly recipe: RecipeModule;
  /** Formulário com os defaults e limites da versão no catálogo. */
  readonly form: RecipeForm;
  /** Ajustes prontos da versão (D3); lista vazia na receita sem ajustes. */
  readonly systemPresets: readonly SystemPreset[];
  /** O formulário da mesma versão com outros valores iniciais: o de um ajuste pronto aplicado. */
  readonly formWith: (defaults: Readonly<Record<string, unknown>>) => RecipeForm | null;
  readonly uploadServices: UploadServices;
  /** De onde vieram os parâmetros (preset), logo abaixo do título; `null` sem aviso. */
  readonly notice?: ReactNode;
  /** O preset cujos parâmetros abriram o formulário, que "Atualizar preset" substitui. */
  readonly sourcePreset?: Preset | null;
  /**
   * A URL pediu a amostra (`?exemplo=1`, vindo da abertura): a Bancada a carrega uma vez e chama
   * `onSampleRequested`, que tira o parâmetro; recarregar a página não a carrega de novo.
   */
  readonly sampleRequested?: boolean;
  readonly onSampleRequested?: () => void;
  /** Compartilhamento cujos arquivos entram no lote ao abrir (ADR 064); `null` sem nenhum. */
  readonly sharedId?: string | null;
}

interface Submission {
  readonly command: RunCommand;
  readonly idempotencyKey: string;
  readonly observation: StageObserver;
}

/**
 * Bancada de uma receita (2.2): escolher e enviar arquivos, ordenar as entradas, preencher os
 * parâmetros e executar. Os erros só aparecem depois da primeira tentativa de executar; a
 * `Idempotency-Key` acompanha o comando, então repetir o mesmo envio não cria outra execução.
 */
export function Workbench({
  recipe,
  form: initialForm,
  systemPresets,
  formWith,
  uploadServices,
  notice = null,
  sourcePreset = null,
  sampleRequested = false,
  onSampleRequested,
  sharedId = null,
}: WorkbenchProps): ReactElement {
  useLocale();
  const client = useApiClient();
  const navigate = useNavigate();
  const telemetry = useClientTelemetry();
  const pendingObservation = useRef<StageObserver | null>(null);
  const observationLease = useRef<object | null>(null);
  const batch = useUploadBatch(uploadServices);
  const shared = useSharedFiles(sharedId, batch.add);
  const [order, setOrder] = useState<readonly string[]>([]);
  const [form, setForm] = useState(initialForm);
  const [applied, setApplied] = useState<AppliedPreset | null>(null);
  // Separado de `applied` (a key dos campos): enviar apaga o anúncio sem remontar o formulário.
  const [presetNotice, setPresetNotice] = useState<string | null>(null);
  const [draft, setDraft] = useState<RecipeDraft<RecipeId>>(initialForm.initialDraft);
  const [attempt, setAttempt] = useState(0);
  const [pendingRemoval, setPendingRemoval] = useState<PendingRemoval | null>(null);
  const [pickNotice, setPickNotice] = useState<PickNotice | null>(null);
  const [sampleGuideVisible, setSampleGuideVisible] = useState(false);
  const focusFilesAfterRemoval = useRef(false);
  const filesHeadingId = useId();
  const parametersHeadingId = useId();
  const parametersHeadingRef = useRef<HTMLHeadingElement>(null);

  if (sampleGuideVisible && batch.entries.length === 0) {
    setSampleGuideVisible(false);
  }

  const entries = orderEntries(batch.entries, order);
  const inputs = runInputs(entries, form.inputLimits);
  const readyInputs = useStableInputs(entries);
  const totalBytes = entries.reduce((sum, entry) => sum + entry.file.size, 0);
  const failedCount = entries.filter((entry) => entry.state.status === "failed").length;
  const formats = acceptedFormats(recipe.accept);
  const command = commandFrom(draft, inputs);
  const intent = command === null ? "" : JSON.stringify(command);
  const idempotency = useIdempotencyKey(intent);
  const { announcement, announce } = useUploadAnnouncement(batch.entries);
  // A amostra entra como uma escolha de arquivos: o aviso da última colagem ou pasta sai.
  const addToBatch = batch.add;
  const addSample = useCallback(
    (files: readonly File[]) => {
      setPickNotice(null);
      setSampleGuideVisible(true);
      addToBatch(files);
    },
    [addToBatch],
  );
  const sample = useSample({
    recipeId: recipe.id,
    fetcher: uploadServices.fetchSample,
    add: addSample,
    announce,
    entryCount: batch.entries.length,
  });
  // O botão some quando a amostra entra na lista: o foco vai para a escolha de arquivos, e não
  // para o body. Só no clique: com `?exemplo=1` o foco fica onde a página o pôs.
  const loadSampleFromButton = (): void => {
    sample.load(focusFilesField);
  };
  // Quem chega pelo Compartilhar já trouxe os próprios arquivos: o pedido de amostra só sai da URL.
  useSampleRequest(sampleRequested, sharedId === null ? sample.load : null, onSampleRequested);

  const mutation = useMutation({
    mutationFn: (submission: Submission) =>
      createRun(client, {
        ...submission,
        observeAcceptance: (response) => {
          submission.observation.requestId = response.requestId;
        },
      }),
  });
  useEffect(() => {
    if (mutation.error !== null) {
      mutation.variables.observation.fail(mutation.error);
    }
  }, [mutation.error, mutation.variables]);
  useEffect(() => {
    const lease = {};
    observationLease.current = lease;
    return () => {
      queueMicrotask(() => {
        if (observationLease.current === lease) pendingObservation.current?.end();
      });
    };
  }, []);
  const failure = mutation.error === null ? null : failureOf(mutation.error);
  // Erros por campo do servidor valem para o comando enviado; mudou o comando, eles saem de cena.
  const submittedIntent =
    mutation.variables === undefined ? null : JSON.stringify(mutation.variables.command);
  const serverIssues =
    failure !== null && submittedIntent === intent ? fieldIssuesOf(failure, recipe) : null;

  const issues = [...(attempt > 0 ? clientIssues(inputs, draft) : []), ...(serverIssues ?? [])];
  const fieldErrors = new Map(
    issues.flatMap((issue) => (issue.fieldId === null ? [] : [[issue.fieldId, issue.message]])),
  );

  // Remover pede confirmação (decisão do usuário, 2026-10-15). O alvo é o localId guardado ao
  // abrir, nunca a posição: confirmar duas vezes não alcança outro arquivo.
  const askRemoval = (localId: string): void => {
    const entry = batch.entries.find((candidate) => candidate.localId === localId);
    if (entry !== undefined) {
      setPendingRemoval({ kind: "one", localId, name: entry.file.name });
    }
  };

  const confirmRemoval = (): void => {
    if (pendingRemoval === null) {
      return;
    }
    if (pendingRemoval.kind === "one") {
      batch.remove(pendingRemoval.localId);
    } else {
      batch.removeAll();
    }
    focusFilesAfterRemoval.current = true;
    setPendingRemoval(null);
  };

  // O botão Remover some com o item: o foco vai para a escolha de arquivos, e não para o body. Só
  // depois de o diálogo fechar (o efeito do filho roda antes deste), porque com o modal aberto o
  // resto da página está inerte e o focus() não pega.
  useEffect(() => {
    if (pendingRemoval === null && focusFilesAfterRemoval.current) {
      focusFilesAfterRemoval.current = false;
      focusFilesField();
    }
  }, [pendingRemoval]);

  const chooseFiles = (files: readonly File[]): void => {
    setPickNotice(null);
    batch.add(files);
  };

  // Acima do teto de entradas nada sobe: enviar parte em silêncio deixaria a pessoa sem saber o
  // que ficou de fora, e enviar tudo só adiaria a recusa para o Executar.
  const pasteFiles = (files: readonly File[]): void => {
    const max = form.inputLimits.maxInputs;
    if (files.length > max) {
      setPickNotice({ tone: "error", message: TEXT.workbench.pasteTooMany(files.length, max) });
      return;
    }
    setPickNotice({ tone: "info", message: TEXT.workbench.pasted(files.length) });
    batch.add(files);
  };

  // `added` diz quantos arquivos entraram: "colados" ou "da pasta adicionados".
  const receiveFolder = (pick: FolderPick, added: (count: number) => string): void => {
    if (pick.overflow !== null) {
      const message =
        pick.overflow === "files"
          ? TEXT.workbench.folderTooBig(form.inputLimits.maxInputs)
          : TEXT.workbench.folderTooManyEntries;
      setPickNotice({ tone: "error", message });
      return;
    }
    const message = [
      pick.files.length === 0 ? TEXT.workbench.folderEmpty : added(pick.files.length),
      ...(pick.skippedHidden > 0 ? [TEXT.workbench.folderSkipped(pick.skippedHidden)] : []),
      ...(pick.skippedUnreadable > 0
        ? [TEXT.workbench.folderUnreadable(pick.skippedUnreadable)]
        : []),
    ].join(" ");
    if (pick.files.length === 0) {
      setPickNotice({ tone: "error", message });
      return;
    }
    setPickNotice({ tone: "info", message });
    batch.add(pick.files);
  };

  usePasteFiles(pendingRemoval === null && !mutation.isPending, {
    maxFiles: form.inputLimits.maxInputs,
    onFiles: pasteFiles,
    onFolder: (pick) => {
      receiveFolder(pick, TEXT.workbench.pasted);
    },
    onCanceled: () => {
      setPickNotice({ tone: "info", message: TEXT.workbench.pasteCanceled });
    },
  });
  const pickError = pickNotice?.tone === "error" ? pickNotice.message : null;

  // Aplicar troca só o formulário: arquivos, ordem e o resultado do último envio ficam como estão.
  const applyPreset = (preset: SystemPreset): void => {
    const next = formWith(preset.parameters);
    if (next === null) {
      return;
    }
    setForm(next);
    setDraft(next.initialDraft);
    setApplied({ key: preset.key, count: (applied?.count ?? 0) + 1 });
    setPresetNotice(TEXT.workbench.systemPresets.applied(systemPresetName(preset)));
  };
  const onSubmit = (event: SubmitEvent<HTMLFormElement>): void => {
    event.preventDefault();
    if (mutation.isPending) {
      return;
    }
    setSampleGuideVisible(false);
    setAttempt((current) => current + 1);
    // Uma falha do envio não pode repetir o anúncio de um ajuste aplicado antes.
    setPresetNotice(null);
    if (command === null) {
      return;
    }
    // Antes do POST: se a resposta se perder e a pessoa voltar a este comando, a chave é a mesma.
    idempotency.markSent(intent);
    const observation = observeStage({ telemetry, stage: "processing", complete: true });
    pendingObservation.current?.end();
    pendingObservation.current = observation;
    mutation.mutate(
      { command, idempotencyKey: idempotency.key, observation },
      {
        onSuccess: (run) => {
          const marker = rememberProcessingStart({
            reporter: telemetry,
            runId: run.id,
            startedAt: observation.startedAt,
            requestId: observation.requestId,
          });
          observation.detach();
          pendingObservation.current = null;
          idempotency.rotate();
          // Os uploads agora são da Run: sair da Bancada não pode excluí-los.
          batch.consume();
          void navigate(runPath(run.id), { state: { clientObservation: marker } });
        },
        onError: (error) => {
          if (isAuthGuidance(error)) {
            saveDraft(sessionDraftStorage, {
              recipeId: recipe.id,
              recipeVersion: String(recipe.version),
              stored: {
                kind: "kept",
                parameters: withoutUploadBoundParameters(recipe, command.parameters).parameters,
              },
              savedAtMs: Date.now(),
            });
          }
        },
      },
    );
  };

  return (
    <div className="flex flex-col gap-8">
      {notice}
      {shared.expired && <ShareNotice>{TEXT.share.expired}</ShareNotice>}
      <form noValidate onSubmit={onSubmit} className="flex flex-col gap-8">
        <ErrorSummary issues={issues} attempt={attempt} />
        {/* Duas colunas a partir de 1024 px (D9): arquivos fluida, parâmetros com largura fixa. A
            ordem do DOM é a da leitura e a do Tab: arquivos, parâmetros, Executar. */}
        <div className="flex flex-col gap-8 lg:flex-row lg:items-start">
          <section aria-labelledby={filesHeadingId} className="flex min-w-0 flex-1 flex-col gap-6">
            <div className="flex flex-col gap-4 rounded-lg bg-surface p-4 shadow-card md:p-6">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line-soft pb-3">
                <h2 id={filesHeadingId} className={SECTION_HEADING}>
                  {TEXT.workbench.filesHeading}
                </h2>
                {formats.length > 0 && (
                  <ul aria-hidden="true" className="flex flex-wrap items-center gap-1">
                    {formats.map((format) => (
                      <li
                        key={format}
                        className="rounded-full bg-info-bg px-2 py-0 font-mono text-xs font-semibold text-info-fg"
                      >
                        {format}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <FileDropzone
                id={FILES_FIELD_ID}
                label={TEXT.workbench.chooseFiles}
                description={`${TEXT.workbench.chooseFilesHint} ${limitsHint(form)}`}
                {...(recipe.accept === null ? {} : { accept: recipe.accept })}
                error={fieldErrors.get(FILES_FIELD_ID) ?? pickError}
                chosenCount={entries.length}
                onFiles={chooseFiles}
                folder={{
                  maxFiles: form.inputLimits.maxInputs,
                  onPick: (pick) => {
                    receiveFolder(pick, TEXT.workbench.folderAdded);
                  },
                }}
                notice={pickNotice?.tone === "info" ? pickNotice.message : null}
                extraAction={
                  // Com o compartilhado em leitura ou à espera da decisão, a amostra iria no
                  // mesmo lote.
                  entries.length === 0 &&
                  !shared.reading &&
                  shared.pending.length === 0 && (
                    <Button
                      type="button"
                      variant="secondary"
                      aria-disabled={sample.status === "loading"}
                      onClick={loadSampleFromButton}
                    >
                      {sample.status === "loading"
                        ? TEXT.workbench.sampleLoading
                        : TEXT.workbench.trySample}
                    </Button>
                  )
                }
              />
              {sample.status === "failed" && entries.length === 0 && (
                <p
                  role="alert"
                  className="rounded-lg border-l-4 border-danger-accent bg-danger-bg p-4 font-semibold text-danger-fg"
                >
                  {TEXT.workbench.sampleFailed}
                </p>
              )}
              <SharedFilesPrompt shared={shared} onDone={focusFilesField} />
            </div>
            {entries.length === 0 ? (
              <EmptyState
                title={TEXT.workbench.noFilesYet}
                headingLevel={3}
                illustration={<GoblinIllustration state="vazio" rotationKey={recipe.id} />}
              >
                <p>{TEXT.workbench.noFilesYetHint}</p>
              </EmptyState>
            ) : (
              <div className="flex flex-col gap-4">
                <ReorderableList
                  label={TEXT.workbench.orderLabel}
                  items={entries}
                  getKey={(entry) => entry.localId}
                  getName={(entry) => entry.file.name}
                  numbered={recipe.numberedInputs === true}
                  renderItem={(entry) => (
                    <UploadEntryView entry={entry} onRetry={batch.retry} onRemove={askRemoval} />
                  )}
                  onMove={(move) => {
                    setOrder(moveItem(entries.map(localIdOf), move));
                  }}
                />
                {entries.length >= 2 && (
                  // O Button não aceita className: o wrapper evita que ele estique na coluna.
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-surface px-4 py-3 shadow-card">
                    <span className="font-mono text-sm text-fg-muted tabular-nums">
                      {formatBytes(totalBytes)}
                    </span>
                    <Button
                      type="button"
                      variant="tertiary"
                      onClick={() => {
                        // A contagem fica guardada na abertura (Foco da revisão, item 3).
                        setPendingRemoval({ kind: "all", count: entries.length });
                      }}
                    >
                      {TEXT.workbench.removal.removeAll}
                    </Button>
                  </div>
                )}
              </div>
            )}
            <DeletionFailures failures={batch.failedDeletions} onRetry={batch.retryDeletions} />
            <LiveRegion message={announcement} visuallyHidden />
            {/* A recusa fica visível no campo de arquivos; aqui ela só é anunciada. */}
            <LiveRegion message={pickError} visuallyHidden />
          </section>
          <div className="flex flex-col gap-6 lg:w-112 lg:flex-none">
            <Card as="section" aria-labelledby={parametersHeadingId}>
              <div className="flex flex-col gap-6">
                <h2
                  id={parametersHeadingId}
                  ref={parametersHeadingRef}
                  tabIndex={-1}
                  className={`border-b border-line-soft pb-3 ${SECTION_HEADING}`}
                >
                  {TEXT.workbench.parametersHeading}
                </h2>
                {sampleGuideVisible && (
                  <SampleGuideNotice
                    hasSystemPresets={systemPresets.length > 0}
                    onDismiss={() => {
                      setSampleGuideVisible(false);
                      parametersHeadingRef.current?.focus();
                    }}
                  />
                )}
                <SystemPresets presets={systemPresets} onApply={applyPreset} />
                {/* A key remonta só os campos, com os valores do ajuste; o resto da Bancada fica. */}
                <Fragment key={applied === null ? "" : `${applied.key}-${String(applied.count)}`}>
                  {form.renderFields({
                    errors: fieldErrors,
                    onDraftChange: setDraft,
                    inputs: readyInputs,
                  })}
                </Fragment>
              </div>
            </Card>
            <div className="flex flex-col gap-4 rounded-lg bg-surface p-4 shadow-card md:p-6">
              {/* Secundárias antes da primária: Executar fecha o conteúdo e a ordem do Tab. */}
              <div className="flex flex-col gap-3 border-b border-line-soft pb-4">
                {sourcePreset !== null && <UpdatePreset draft={draft} preset={sourcePreset} />}
                <SavePreset draft={draft} />
              </div>
              <ActionStatus
                isPaused={mutation.isPaused}
                isPending={mutation.isPending}
                error={serverIssues === null ? mutation.error : null}
                entryCount={entries.length}
                readyCount={readyInputs.length}
                failedCount={failedCount}
                maxInputs={form.inputLimits.maxInputs}
                totalBytes={totalBytes}
              />
              <Button
                type="submit"
                variant="primary"
                size="lg"
                fullWidth
                aria-disabled={mutation.isPending}
              >
                {TEXT.workbench.run}
              </Button>
            </div>
          </div>
        </div>
        <LiveRegion
          message={runLiveMessage(mutation.isPending, mutation.isPaused, presetNotice)}
          visuallyHidden
        />
        <ConfirmDialog
          open={pendingRemoval !== null}
          title={removalTitle(pendingRemoval)}
          confirmLabel={
            pendingRemoval?.kind === "all"
              ? TEXT.workbench.removal.confirmAll
              : TEXT.workbench.removal.confirm
          }
          cancelLabel={TEXT.workbench.removal.cancel}
          onConfirm={confirmRemoval}
          onCancel={() => {
            setPendingRemoval(null);
          }}
        >
          <p>
            {pendingRemoval?.kind === "all"
              ? TEXT.workbench.removal.bodyAll
              : TEXT.workbench.removal.bodyOne}
          </p>
        </ConfirmDialog>
      </form>
    </div>
  );
}

/** Aviso leve dispensável exibido quando a Bancada é carregada com arquivo de exemplo. */
function SampleGuideNotice({
  hasSystemPresets,
  onDismiss,
}: {
  readonly hasSystemPresets: boolean;
  readonly onDismiss: () => void;
}): ReactElement {
  const { withPresets, withoutPresets, dismiss } = TEXT.workbench.sampleGuide;
  return (
    <div
      role="status"
      className="flex flex-wrap items-center justify-between gap-3 rounded-lg border-l-4 border-info-fg bg-info-bg p-4 text-sm text-info-fg"
    >
      <p className="min-w-0 flex-1 leading-relaxed">
        {hasSystemPresets ? withPresets : withoutPresets}
      </p>
      <Button type="button" variant="tertiary" onClick={onDismiss}>
        {dismiss.visible}
        {/* O espaço fica fora do span: quem calcula o nome junta os pedaços já aparados. */}{" "}
        <span className="sr-only">{dismiss.screenReaderOnly}</span>
      </Button>
    </div>
  );
}

/** Rótulo de seção alinhado nos dois painéis da Bancada. */
const SECTION_HEADING = "font-display text-xl font-semibold text-fg";

interface ActionStatusProps {
  readonly isPaused: boolean;
  readonly isPending: boolean;
  readonly error: Error | null;
  readonly entryCount: number;
  readonly readyCount: number;
  readonly failedCount: number;
  readonly maxInputs: number;
  readonly totalBytes: number;
}

/** Estado visível da barra de ação: offline, em envio, falha do pedido, fila ou pronta. */
function ActionStatus({
  isPaused,
  isPending,
  error,
  entryCount,
  readyCount,
  failedCount,
  maxInputs,
  totalBytes,
}: ActionStatusProps): ReactElement {
  if (isPaused) {
    return (
      <p className="flex items-start gap-2 rounded-lg border-l-4 border-warning-accent bg-warning-bg p-3 text-sm font-semibold text-warning-fg">
        <WifiOff aria-hidden="true" className="mt-1 size-4 flex-none" />
        <span>{TEXT.workbench.waitingConnection}</span>
      </p>
    );
  }
  if (isPending) {
    return (
      <p className="flex items-center gap-2 rounded-lg bg-info-bg p-3 text-sm font-semibold text-info-fg">
        <LoaderCircle aria-hidden="true" className="size-4 flex-none" />
        <span>{TEXT.workbench.creatingRun}</span>
      </p>
    );
  }
  if (error !== null) {
    return <FailureNotice error={error} />;
  }
  if (entryCount === 0) {
    return (
      <p className="flex items-center justify-between gap-2 rounded-lg bg-surface-sunken px-3 py-2 text-sm text-fg-muted tabular-nums">
        <span className="inline-flex items-center gap-2">
          <Upload aria-hidden="true" className="size-4 flex-none" />
          <span>{`0 / ${formatCount(maxInputs)}`}</span>
        </span>
      </p>
    );
  }
  if (failedCount > 0) {
    return (
      <p className="flex items-start gap-2 rounded-lg border-l-4 border-danger-accent bg-danger-bg p-3 text-sm font-semibold text-danger-fg">
        <CircleAlert aria-hidden="true" className="mt-1 size-4 flex-none" />
        <span>{TEXT.workbench.errors.failedFiles}</span>
      </p>
    );
  }
  if (readyCount < entryCount) {
    return (
      <p className="flex items-center justify-between gap-2 rounded-lg bg-info-bg px-3 py-2 text-sm text-info-fg tabular-nums">
        <span className="inline-flex items-center gap-2">
          <LoaderCircle aria-hidden="true" className="size-4 flex-none" />
          <span>{`${formatCount(readyCount)} / ${formatCount(entryCount)}`}</span>
        </span>
        <span className="font-mono">{formatBytes(totalBytes)}</span>
      </p>
    );
  }
  return (
    <p className="flex items-center justify-between gap-2 rounded-lg bg-success-bg px-3 py-2 text-sm font-semibold text-success-fg tabular-nums">
      <span className="inline-flex items-center gap-2">
        <CircleCheck aria-hidden="true" className="size-4 flex-none" />
        <span>{`${formatCount(readyCount)} / ${formatCount(entryCount)}`}</span>
      </span>
      <span className="font-mono">{formatBytes(totalBytes)}</span>
    </p>
  );
}

function acceptedFormats(accept: string | null): readonly string[] {
  if (accept === null) {
    return [];
  }
  return accept
    .split(",")
    .map((token) => token.trim())
    .filter((token) => token.startsWith("."))
    .map((ext) => ext.slice(1).toUpperCase());
}

/** Volta à Oficina e o título da Bancada; fica no CatalogGate, estável da espera à Bancada. */
export function WorkbenchHeader({ title }: { readonly title: string }): ReactElement {
  useLocale();
  return (
    <div className="flex flex-col gap-2">
      <Link
        to={PATHS.home}
        className="inline-flex min-h-11 items-center gap-1 self-start text-sm font-semibold"
      >
        <ChevronLeft aria-hidden="true" className="size-4" />
        {TEXT.workbench.backHome}
      </Link>
      <FocusHeading>{title}</FocusHeading>
    </div>
  );
}

function limitsHint({ inputLimits }: RecipeForm): string {
  const bytes = (value: number | null): string | null =>
    value === null ? null : formatBytes(value);
  return TEXT.workbench.limitsHint(
    inputLimits.maxInputs,
    bytes(inputLimits.maxTotalBytes),
    bytes(inputLimits.maxFileBytes),
  );
}

function removalTitle(removal: PendingRemoval | null): string {
  if (removal === null) {
    return "";
  }
  return removal.kind === "one"
    ? TEXT.workbench.removal.titleOne(removal.name)
    : TEXT.workbench.removal.titleAll(removal.count);
}

function commandFrom(draft: RecipeDraft<RecipeId>, inputs: RunInputs): RunCommand | null {
  if (!draft.ok || !inputs.ok) {
    return null;
  }
  return { ...draft.command, input_upload_ids: [...inputs.uploadIds] };
}

function clientIssues(inputs: RunInputs, draft: RecipeDraft<RecipeId>): FormIssue[] {
  return [
    ...(inputs.ok ? [] : [formIssue(filesField(), inputs.message)]),
    ...(draft.ok ? [] : draft.issues),
  ];
}

function failureOf(error: Error): DisplayableFailure {
  return error instanceof ApiError ? error.failure : { kind: "internal" };
}

function sessionDraftStorage(): Storage {
  return window.sessionStorage;
}

function isAuthGuidance(error: Error): boolean {
  if (!(error instanceof ApiError) || error.failure.kind !== "problem") {
    return false;
  }
  const code = asGuidanceCode(error.failure.problem.code);
  return code === "AUTHENTICATION_REQUIRED" || code === "REAUTH_REQUIRED";
}

function runLiveMessage(
  isPending: boolean,
  isPaused: boolean,
  presetNotice: string | null,
): string | null {
  if (!isPending) {
    return presetNotice;
  }
  return isPaused ? TEXT.workbench.waitingConnection : TEXT.workbench.creatingRun;
}

/**
 * Erros por campo de um VALIDATION_FAILED, com o texto de `fieldErrorText`; `null`
 * para as outras falhas, que vão para o alerta com texto próprio.
 */
function fieldIssuesOf(failure: DisplayableFailure, recipe: RecipeModule): FormIssue[] | null {
  if (failure.kind !== "problem" || failure.problem.code !== "VALIDATION_FAILED") {
    return null;
  }
  const errors = failure.problem.errors ?? [];
  if (errors.length === 0) {
    return null;
  }
  return errors.map(({ field, code, message }) =>
    formIssue(fieldForServerPath(field, recipe), fieldErrorText(code, message)),
  );
}

const SERVER_FIELD_ERRORS: Readonly<Record<string, string>> = TEXT.workbench.serverFieldErrors;

/**
 * Texto de um erro por campo. `value_error` traz a regra de negócio escrita pelo próprio GoblinShift
 * (pt-BR, só com a opção e a regra, sem eco da entrada); os outros códigos são do Pydantic, em
 * inglês, e ganham texto próprio.
 */
function fieldErrorText(code: string, message: string): string {
  if (code === "value_error") {
    return message;
  }
  const known = Object.hasOwn(SERVER_FIELD_ERRORS, code) ? SERVER_FIELD_ERRORS[code] : undefined;
  return known ?? TEXT.workbench.serverFieldErrors.fallback;
}

function fieldForServerPath(field: string, recipe: RecipeModule): FormField | null {
  // O servidor aponta o campo a partir do corpo: `body.parameters.filters.0.value`.
  const segments = field.split(".");
  const [root, ...rest] = segments[0] === "body" ? segments.slice(1) : segments;
  if (root === "parameters") {
    return recipe.fieldFor(rest);
  }
  return root === "input_upload_ids" ? filesField() : null;
}

/**
 * Arquivos prontos, na ordem da lista, como o formulário da receita os cita. A referência só
 * muda quando a lista muda: o formulário do PDF Press recalcula o rascunho a cada mudança dela.
 */
function useStableInputs(entries: readonly UploadEntry[]): readonly RecipeInput[] {
  const ready = entries.flatMap((entry) =>
    entry.state.status === "ready"
      ? [{ uploadId: entry.state.uploadId, name: entry.file.name }]
      : [],
  );
  const key = JSON.stringify(ready);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a chave é o conteúdo da lista.
  return useMemo(() => ready, [key]);
}

type SampleStatus = "idle" | "loading" | "failed";

interface SampleOptions {
  readonly recipeId: RecipeId;
  readonly fetcher: typeof fetch;
  readonly add: (files: readonly File[]) => void;
  /** Anuncia na região viva da Bancada. */
  readonly announce: (message: string) => void;
  /** Quantos arquivos há no lote: quando muda, a falha anterior deixa de valer. */
  readonly entryCount: number;
}

interface Sample {
  readonly status: SampleStatus;
  /** Baixa a amostra; `onLoaded` roda logo depois de ela entrar no lote. */
  readonly load: (onLoaded?: () => void) => void;
}

/**
 * O "Testar com arquivo de exemplo": baixa a amostra da receita e a põe no mesmo caminho do
 * upload. Clique repetido durante o download não baixa de novo; a resposta que chega depois de a
 * Bancada sair de cena não entra em lote nenhum.
 */
function useSample({ recipeId, fetcher, add, announce, entryCount }: SampleOptions): Sample {
  const [status, setStatus] = useState<SampleStatus>("idle");
  const [seenCount, setSeenCount] = useState(entryCount);
  const loading = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  if (seenCount !== entryCount) {
    // Ajuste de estado durante a renderização: escolher ou remover arquivos apaga a falha velha.
    setSeenCount(entryCount);
    if (status === "failed") {
      setStatus("idle");
    }
  }
  const load = useCallback(
    (onLoaded?: () => void) => {
      if (loading.current) {
        return;
      }
      loading.current = true;
      setStatus("loading");
      announce(TEXT.workbench.sampleLoading);
      loadSample(recipeId, fetcher).then(
        (files) => {
          loading.current = false;
          if (!mounted.current) {
            return;
          }
          setStatus("idle");
          add(files);
          onLoaded?.();
          // Depois da espera: a mudança de foco de `onLoaded` cancelaria a fala.
          window.setTimeout(() => {
            if (mounted.current) {
              announce(TEXT.workbench.sampleLoaded(files.map((file) => file.name).join(", ")));
            }
          }, ANNOUNCE_DELAY_MS);
        },
        () => {
          loading.current = false;
          if (mounted.current) {
            setStatus("failed");
          }
        },
      );
    },
    [recipeId, fetcher, add, announce],
  );
  return { status, load };
}

/**
 * Carrega a amostra pedida pela URL e avisa quem tirou o pedido dela. Com `load` nulo, o pedido é
 * ignorado, mas o aviso sai do mesmo jeito. O modo estrito roda o efeito duas vezes antes de a URL
 * mudar; o segundo `load` não baixa de novo, porque o primeiro ainda está em curso.
 */
function useSampleRequest(
  requested: boolean,
  load: (() => void) | null,
  onRequested: (() => void) | undefined,
): void {
  useEffect(() => {
    if (requested) {
      load?.();
      onRequested?.();
    }
  }, [requested, load, onRequested]);
}

function focusFilesField(): void {
  document.getElementById(FILES_FIELD_ID)?.focus();
}

function localIdOf(entry: UploadEntry): string {
  return entry.localId;
}

type StatusById = ReadonlyMap<string, UploadEntry["state"]["status"]>;

/**
 * Anúncio de envio concluído ou falho, recalculado só quando algum arquivo muda de estado.
 * `announce` põe outro texto na mesma região, até a próxima mudança.
 */
function useUploadAnnouncement(entries: readonly UploadEntry[]): {
  readonly announcement: string | null;
  readonly announce: (message: string) => void;
} {
  const [tracked, setTracked] = useState<{ statuses: StatusById; message: string | null }>({
    statuses: new Map(),
    message: null,
  });
  const statuses: StatusById = new Map(entries.map((entry) => [entry.localId, entry.state.status]));
  if (!sameStatuses(tracked.statuses, statuses)) {
    // Ajuste de estado durante a renderização: o padrão do React para estado derivado de dados.
    setTracked({
      statuses,
      message: uploadAnnouncement(tracked.statuses, entries) ?? tracked.message,
    });
  }
  const announce = useCallback((message: string) => {
    setTracked((current) => ({ ...current, message }));
  }, []);
  return { announcement: tracked.message, announce };
}

function sameStatuses(previous: StatusById, next: StatusById): boolean {
  return (
    previous.size === next.size &&
    [...next].every(([localId, status]) => previous.get(localId) === status)
  );
}
