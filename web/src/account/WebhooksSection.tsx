import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, Pause } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactElement, type Ref } from "react";
import { flushSync } from "react-dom";
import { Link, useSearchParams } from "react-router";

import { useApiClient } from "../api/ApiClientContext";
import { ApiError } from "../api/response";
import { PATHS } from "../app/paths";
import { Field } from "../components/a11y/Field";
import { FieldGroup } from "../components/a11y/FieldGroup";
import { LiveRegion } from "../components/a11y/LiveRegion";
import { EmptyState } from "../components/feedback/EmptyState";
import { FailureNotice } from "../components/feedback/FailureNotice";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { ConfirmDialog } from "../components/ui/ConfirmDialog";
import { formatCount, formatDateTime } from "../format";
import { TEXT } from "../text";
import { NewWebhookForm } from "./NewWebhookForm";
import {
  DeliveryStatusBadge,
  HttpStatusPill,
  WebhookDeliveriesList,
} from "./WebhookDeliveriesList";
import { WebhookSecretReveal, type RevealedWebhookSecret } from "./WebhookSecretReveal";
import {
  deleteWebhook,
  listWebhooks,
  newWebhookChoicesFromSearch,
  rotateWebhookSecret,
  testWebhook,
  updateWebhook,
  WEBHOOK_EVENTS,
  webhookDeliveriesQueryKey,
  WEBHOOKS_QUERY_KEY,
  withoutNewWebhookChoices,
  type WebhookEndpointSummary,
  type WebhookEvent,
} from "./webhooksApi";

const T = TEXT.account.webhooks;

/**
 * Seção de Webhooks (Acesso): lista de endpoints, criação com segredo exibido uma vez,
 * ativar/pausar, editar eventos, disparo de teste, painel de entregas por endpoint,
 * rotação de segredo e exclusão com confirmação acessível (`ConfirmDialog`).
 */
export function WebhooksSection(): ReactElement {
  const headingId = useId();
  const client = useApiClient();
  const queryClient = useQueryClient();
  const webhooks = useQuery({
    queryKey: WEBHOOKS_QUERY_KEY,
    queryFn: ({ signal }) => listWebhooks(client, signal),
  });

  const [searchParams, setSearchParams] = useSearchParams();
  const [restored, setRestored] = useState(() => newWebhookChoicesFromSearch(searchParams));
  const [formOpen, setFormOpen] = useState(restored !== null);
  const restoredOnMount = useRef(restored !== null);
  useEffect(() => {
    if (restoredOnMount.current) {
      restoredOnMount.current = false;
      setSearchParams(withoutNewWebhookChoices, { replace: true });
    }
  }, [setSearchParams]);

  const [revealed, setRevealed] = useState<RevealedWebhookSecret | null>(null);
  const [announcement, setAnnouncement] = useState<string | null>(null);
  const [actionError, setActionError] = useState<Error | null>(null);

  const heading = useRef<HTMLHeadingElement>(null);
  const newWebhookButton = useRef<HTMLButtonElement>(null);

  const openForm = (): void => {
    setRevealed(null);
    setActionError(null);
    setFormOpen(true);
  };

  const closeAndFocusNewWebhook = (close: () => void): void => {
    flushSync(close);
    (newWebhookButton.current ?? heading.current)?.focus();
  };

  const toggleMutation = useMutation({
    mutationFn: (endpoint: WebhookEndpointSummary) =>
      updateWebhook(client, endpoint.id, { enabled: !endpoint.enabled }),
    onMutate: () => {
      setActionError(null);
      setAnnouncement(null);
    },
    onSuccess: async (updated) => {
      setAnnouncement(
        updated.enabled ? T.resumedAnnouncement(updated.url) : T.pausedAnnouncement(updated.url),
      );
      await queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY });
    },
    onError: async (error) => {
      await handleEndpointActionError({
        error,
        setActionError,
        setAnnouncement,
        queryClient,
      });
    },
  });

  const testMutation = useMutation({
    mutationFn: (endpoint: WebhookEndpointSummary) => testWebhook(client, endpoint.id),
    onMutate: () => {
      setActionError(null);
      setAnnouncement(null);
    },
    onSuccess: async (_delivery, endpoint) => {
      setAnnouncement(T.testSent(endpoint.url));
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY }),
        queryClient.invalidateQueries({ queryKey: webhookDeliveriesQueryKey(endpoint.id) }),
      ]);
    },
    onError: async (error) => {
      await handleEndpointActionError({
        error,
        setActionError,
        setAnnouncement,
        queryClient,
      });
    },
  });

  const rotate = useRotateSecret({
    onRevealed: (secret) => {
      setRevealed(secret);
    },
    onError: (error) => {
      setActionError(error);
    },
    onNotice: (message) => {
      setAnnouncement(message);
    },
  });

  const remove = useDeleteWebhook({
    onNotice: (message) => {
      setAnnouncement(message);
    },
    onError: (error) => {
      setActionError(error);
    },
  });

  return (
    <Card as="section" aria-labelledby={headingId}>
      <div className="flex flex-col gap-6">
        <div className="flex flex-col gap-2">
          <h2 id={headingId} ref={heading} tabIndex={-1} className="text-lg font-semibold text-fg">
            {T.heading}
          </h2>
          <p className="max-w-prose text-fg-muted">{T.intro}</p>
          <p>
            <Link to={PATHS.apiGuide} className="inline-flex min-h-11 items-center font-semibold">
              {T.guideLink}
            </Link>
          </p>
        </div>

        {revealed !== null && (
          <WebhookSecretReveal
            key={`${revealed.mode}:${revealed.secretPrefix}:${revealed.signingSecret}`}
            revealed={revealed}
            onDone={() => {
              closeAndFocusNewWebhook(() => {
                setRevealed(null);
              });
            }}
          />
        )}

        {formOpen && (
          <NewWebhookForm
            initial={restored ?? undefined}
            onCreated={(webhook) => {
              setFormOpen(false);
              setRestored(null);
              setActionError(null);
              setRevealed({
                mode: "created",
                url: webhook.url,
                secretPrefix: webhook.secret_prefix,
                signingSecret: webhook.signing_secret,
              });
            }}
            onCancel={() => {
              closeAndFocusNewWebhook(() => {
                setFormOpen(false);
                setRestored(null);
              });
              setSearchParams(withoutNewWebhookChoices, { replace: true });
            }}
          />
        )}

        <WebhooksBody
          webhooks={webhooks.data ?? null}
          error={webhooks.error}
          formOpen={formOpen}
          newWebhookRef={newWebhookButton}
          onNewWebhook={openForm}
          togglingId={toggleMutation.isPending ? toggleMutation.variables.id : null}
          testingId={testMutation.isPending ? testMutation.variables.id : null}
          onToggleEnabled={(endpoint) => {
            if (!toggleMutation.isPending) {
              toggleMutation.mutate(endpoint);
            }
          }}
          onTest={(endpoint) => {
            if (!testMutation.isPending) {
              testMutation.mutate(endpoint);
            }
          }}
          onRotateSecret={rotate.ask}
          onDelete={remove.ask}
          onEventsUpdated={(url) => {
            setActionError(null);
            setAnnouncement(T.eventsSaved(url));
          }}
          onEventsError={(error) => {
            void handleEndpointActionError({
              error,
              setActionError,
              setAnnouncement,
              queryClient,
            });
          }}
        />

        {actionError !== null && <FailureNotice error={actionError} headingLevel={3} />}
        <div className="break-words">
          <LiveRegion message={announcement} />
        </div>
      </div>

      <ConfirmDialog
        open={rotate.target !== null}
        title={T.rotateTitle(rotate.target?.url ?? "")}
        confirmLabel={rotate.pending ? T.rotating : T.rotateConfirm}
        cancelLabel={T.cancel}
        confirmBlocked={rotate.pending}
        busy={rotate.pending}
        returnFocusTo={rotate.toHeading ? heading : undefined}
        onCancel={rotate.cancel}
        onConfirm={rotate.confirm}
      >
        <p>{T.rotateBody}</p>
      </ConfirmDialog>

      <ConfirmDialog
        open={remove.target !== null}
        title={T.removeTitle(remove.target?.url ?? "")}
        confirmLabel={remove.pending ? T.removing : T.removeConfirm}
        cancelLabel={T.cancel}
        confirmBlocked={remove.pending}
        busy={remove.pending}
        returnFocusTo={remove.toHeading ? heading : undefined}
        onCancel={remove.cancel}
        onConfirm={remove.confirm}
      >
        <p>{T.removeBody}</p>
      </ConfirmDialog>
    </Card>
  );
}

interface WebhooksBodyProps {
  readonly webhooks: readonly WebhookEndpointSummary[] | null;
  readonly error: Error | null;
  readonly formOpen: boolean;
  readonly newWebhookRef: Ref<HTMLButtonElement>;
  readonly onNewWebhook: () => void;
  readonly togglingId: string | null;
  readonly testingId: string | null;
  readonly onToggleEnabled: (endpoint: WebhookEndpointSummary) => void;
  readonly onTest: (endpoint: WebhookEndpointSummary) => void;
  readonly onRotateSecret: (endpoint: WebhookEndpointSummary) => void;
  readonly onDelete: (endpoint: WebhookEndpointSummary) => void;
  readonly onEventsUpdated: (url: string) => void;
  readonly onEventsError: (error: Error) => void;
}

function WebhooksBody({
  webhooks,
  error,
  formOpen,
  newWebhookRef,
  onNewWebhook,
  togglingId,
  testingId,
  onToggleEnabled,
  onTest,
  onRotateSecret,
  onDelete,
  onEventsUpdated,
  onEventsError,
}: WebhooksBodyProps): ReactElement | null {
  if (webhooks === null) {
    return error === null ? (
      <p className="text-fg-muted">{T.loading}</p>
    ) : (
      <FailureNotice error={error} headingLevel={3} />
    );
  }
  const newButton = formOpen ? null : (
    <Button ref={newWebhookRef} type="button" variant="secondary" onClick={onNewWebhook}>
      {T.newWebhook}
    </Button>
  );
  if (webhooks.length === 0) {
    return formOpen ? null : (
      <EmptyState title={T.empty} headingLevel={3}>
        <p>{T.emptyHint}</p>
        {newButton}
      </EmptyState>
    );
  }
  return (
    <>
      <ul aria-label={T.listLabel} className="flex flex-col gap-4">
        {webhooks.map((endpoint) => (
          <WebhookItem
            key={endpoint.id}
            endpoint={endpoint}
            isToggling={togglingId === endpoint.id}
            isTesting={testingId === endpoint.id}
            onToggleEnabled={onToggleEnabled}
            onTest={onTest}
            onRotateSecret={onRotateSecret}
            onDelete={onDelete}
            onEventsUpdated={onEventsUpdated}
            onEventsError={onEventsError}
          />
        ))}
      </ul>
      {newButton !== null && <div>{newButton}</div>}
    </>
  );
}

interface WebhookItemProps {
  readonly endpoint: WebhookEndpointSummary;
  readonly isToggling: boolean;
  readonly isTesting: boolean;
  readonly onToggleEnabled: (endpoint: WebhookEndpointSummary) => void;
  readonly onTest: (endpoint: WebhookEndpointSummary) => void;
  readonly onRotateSecret: (endpoint: WebhookEndpointSummary) => void;
  readonly onDelete: (endpoint: WebhookEndpointSummary) => void;
  readonly onEventsUpdated: (url: string) => void;
  readonly onEventsError: (error: Error) => void;
}

function WebhookItem({
  endpoint,
  isToggling,
  isTesting,
  onToggleEnabled,
  onTest,
  onRotateSecret,
  onDelete,
  onEventsUpdated,
  onEventsError,
}: WebhookItemProps): ReactElement {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const [deliveriesOpen, setDeliveriesOpen] = useState(false);
  const [editingEvents, setEditingEvents] = useState(false);
  const [draftEvents, setDraftEvents] = useState<ReadonlySet<WebhookEvent>>(
    () => new Set(endpoint.events),
  );
  const [eventsError, setEventsError] = useState<string | null>(null);
  const editButtonRef = useRef<HTMLButtonElement>(null);
  const eventsGroupId = useId();

  const saveEventsMutation = useMutation({
    mutationFn: (events: readonly WebhookEvent[]) => updateWebhook(client, endpoint.id, { events }),
    onSuccess: async (updated) => {
      flushSync(() => {
        setEditingEvents(false);
        setEventsError(null);
      });
      editButtonRef.current?.focus();
      onEventsUpdated(updated.url);
      await queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY });
    },
    onError: (error) => {
      onEventsError(error);
    },
  });

  const openEventsEditor = (): void => {
    setDraftEvents(new Set(endpoint.events));
    setEventsError(null);
    setEditingEvents(true);
  };

  const cancelEventsEditor = (): void => {
    flushSync(() => {
      setEditingEvents(false);
      setEventsError(null);
    });
    editButtonRef.current?.focus();
  };

  const toggleDraftEvent = (eventName: WebhookEvent, checked: boolean): void => {
    setDraftEvents((current) => {
      const next = new Set(current);
      if (checked) {
        next.add(eventName);
      } else {
        next.delete(eventName);
      }
      return next;
    });
  };

  const saveEvents = (): void => {
    if (saveEventsMutation.isPending) {
      return;
    }
    const ordered = WEBHOOK_EVENTS.filter((eventName) => draftEvents.has(eventName));
    if (ordered.length === 0) {
      setEventsError(T.errors.eventsRequired);
      return;
    }
    setEventsError(null);
    saveEventsMutation.mutate(ordered);
  };

  return (
    <li className="flex flex-col gap-4 rounded-lg bg-surface-sunken p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <EndpointStatusBadge enabled={endpoint.enabled} />
            <span className="break-all font-mono text-sm font-semibold text-fg">
              {endpoint.url}
            </span>
          </div>
          <p className="text-sm text-fg-muted">
            <span className="font-mono">{T.secretPrefix(endpoint.secret_prefix)}</span>
            {" · "}
            {T.createdAt(formatDateTime(endpoint.created_at))}
          </p>
          <div className="flex flex-wrap gap-2">
            {endpoint.events.map((eventName) => (
              <span
                key={eventName}
                className="rounded-full bg-surface px-3 py-1 font-mono text-xs font-semibold text-fg"
              >
                {eventName}
              </span>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            aria-disabled={isToggling}
            onClick={() => {
              onToggleEnabled(endpoint);
            }}
          >
            {isToggling
              ? endpoint.enabled
                ? T.pausing
                : T.resuming
              : endpoint.enabled
                ? T.pause
                : T.resume}{" "}
            <span className="sr-only">{T.ofEndpoint(endpoint.url)}</span>
          </Button>
          <Button
            ref={editButtonRef}
            type="button"
            variant="secondary"
            aria-expanded={editingEvents}
            onClick={() => {
              if (editingEvents) {
                cancelEventsEditor();
              } else {
                openEventsEditor();
              }
            }}
          >
            {T.editEvents} <span className="sr-only">{T.ofEndpoint(endpoint.url)}</span>
          </Button>
          <Button
            type="button"
            variant="secondary"
            aria-disabled={isTesting}
            onClick={() => {
              onTest(endpoint);
            }}
          >
            {isTesting ? T.testingPing : T.testPing}{" "}
            <span className="sr-only">{T.ofEndpoint(endpoint.url)}</span>
          </Button>
          <Button
            type="button"
            variant="tertiary"
            aria-expanded={deliveriesOpen}
            onClick={() => {
              setDeliveriesOpen((open) => !open);
            }}
          >
            {deliveriesOpen ? T.hideDeliveries : T.deliveries}{" "}
            <span className="sr-only">{T.ofEndpoint(endpoint.url)}</span>
          </Button>
          <Button
            type="button"
            variant="tertiary"
            onClick={() => {
              onRotateSecret(endpoint);
            }}
          >
            {T.rotateSecret} <span className="sr-only">{T.ofEndpoint(endpoint.url)}</span>
          </Button>
          <Button
            type="button"
            variant="tertiary"
            onClick={() => {
              onDelete(endpoint);
            }}
          >
            {T.remove} <span className="sr-only">{T.ofEndpoint(endpoint.url)}</span>
          </Button>
        </div>
      </div>

      {editingEvents && (
        <div className="flex flex-col gap-4 rounded-lg bg-surface p-4">
          <FieldGroup id={eventsGroupId} legend={T.editingEventsHeading} error={eventsError}>
            <div className="flex flex-col gap-1">
              {WEBHOOK_EVENTS.map((eventName) => (
                <Field
                  key={eventName}
                  id={`${eventsGroupId}-${eventName}`}
                  label={T.eventLabels[eventName]}
                  layout="inline"
                >
                  {(control) => (
                    <input
                      {...control}
                      type="checkbox"
                      checked={draftEvents.has(eventName)}
                      onChange={(event) => {
                        toggleDraftEvent(eventName, event.currentTarget.checked);
                      }}
                    />
                  )}
                </Field>
              ))}
            </div>
          </FieldGroup>
          <div className="flex flex-col gap-3 sm:flex-row">
            <Button
              type="button"
              variant="primary"
              aria-disabled={saveEventsMutation.isPending}
              onClick={saveEvents}
            >
              {saveEventsMutation.isPending ? T.savingEvents : T.saveEvents}
            </Button>
            <Button type="button" variant="secondary" onClick={cancelEventsEditor}>
              {T.cancel}
            </Button>
          </div>
        </div>
      )}

      <LastDeliveryBar endpoint={endpoint} />

      {deliveriesOpen && (
        <WebhookDeliveriesList webhookId={endpoint.id} webhookUrl={endpoint.url} />
      )}
    </li>
  );
}

function EndpointStatusBadge({ enabled }: { readonly enabled: boolean }): ReactElement {
  return enabled ? (
    <span className="inline-flex items-center gap-1 rounded-full bg-success-bg px-3 py-1 text-xs font-semibold text-success-fg">
      <CircleCheck aria-hidden="true" className="size-4" />
      {T.statuses.active}
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 rounded-full bg-info-bg px-3 py-1 text-xs font-semibold text-info-fg">
      <Pause aria-hidden="true" className="size-4" />
      {T.statuses.paused}
    </span>
  );
}

function LastDeliveryBar({
  endpoint,
}: {
  readonly endpoint: WebhookEndpointSummary;
}): ReactElement {
  const delivery = endpoint.last_delivery;
  if (delivery === null) {
    return <p className="text-sm text-fg-muted">{T.noDeliveriesYet}</p>;
  }
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-surface px-3 py-2 text-sm text-fg-muted">
      <span className="font-semibold text-fg">{T.lastDelivery}</span>
      <DeliveryStatusBadge status={delivery.status} />
      <span className="font-mono text-xs text-fg">{delivery.event_type}</span>
      {delivery.http_status !== null && <HttpStatusPill status={delivery.http_status} />}
      {delivery.latency_ms !== null && (
        <span className="text-xs tabular-nums">
          {T.latencyMs(formatCount(delivery.latency_ms))}
        </span>
      )}
      <span className="text-xs tabular-nums">
        {formatDateTime(delivery.delivered_at ?? delivery.created_at)}
      </span>
    </div>
  );
}

interface RotateSecretState {
  readonly target: WebhookEndpointSummary | null;
  readonly pending: boolean;
  readonly toHeading: boolean;
  readonly ask: (endpoint: WebhookEndpointSummary) => void;
  readonly cancel: () => void;
  readonly confirm: () => void;
}

function useRotateSecret({
  onRevealed,
  onError,
  onNotice,
}: {
  readonly onRevealed: (secret: RevealedWebhookSecret) => void;
  readonly onError: (error: Error | null) => void;
  readonly onNotice: (message: string | null) => void;
}): RotateSecretState {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const [target, setTarget] = useState<WebhookEndpointSummary | null>(null);
  const [toHeading, setToHeading] = useState(false);

  const mutation = useMutation({
    mutationFn: (endpoint: WebhookEndpointSummary) => rotateWebhookSecret(client, endpoint.id),
    gcTime: 0,
    onSuccess: async (rotated, endpoint) => {
      mutation.reset();
      onError(null);
      onNotice(null);
      await queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY });
      // Fecha o <dialog> primeiro para que o close() não roube o foco do h3 do segredo revelado.
      flushSync(() => {
        setTarget(null);
      });
      flushSync(() => {
        onRevealed({
          mode: "rotated",
          url: endpoint.url,
          secretPrefix: rotated.secret_prefix,
          signingSecret: rotated.signing_secret,
        });
      });
    },
    onError: async (error, endpoint) => {
      await queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY });
      const relisted =
        queryClient.getQueryData<readonly WebhookEndpointSummary[]>(WEBHOOKS_QUERY_KEY);
      const stillPresent = relisted?.some((candidate) => candidate.id === endpoint.id) ?? false;
      if (isNotFound(error)) {
        onNotice(T.notFound);
        onError(null);
      } else {
        onError(error);
      }
      flushSync(() => {
        setToHeading(isNotFound(error) || !stillPresent);
        setTarget(null);
      });
    },
  });

  return {
    target,
    pending: mutation.isPending,
    toHeading,
    ask: (endpoint) => {
      if (!mutation.isPending) {
        mutation.reset();
        onError(null);
        onNotice(null);
      }
      setToHeading(false);
      setTarget(endpoint);
    },
    cancel: () => {
      setTarget(null);
    },
    confirm: () => {
      if (target !== null && !mutation.isPending) {
        mutation.mutate(target);
      }
    },
  };
}

interface DeleteWebhookState {
  readonly target: WebhookEndpointSummary | null;
  readonly pending: boolean;
  readonly toHeading: boolean;
  readonly ask: (endpoint: WebhookEndpointSummary) => void;
  readonly cancel: () => void;
  readonly confirm: () => void;
}

function useDeleteWebhook({
  onNotice,
  onError,
}: {
  readonly onNotice: (message: string | null) => void;
  readonly onError: (error: Error | null) => void;
}): DeleteWebhookState {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const [target, setTarget] = useState<WebhookEndpointSummary | null>(null);
  const [toHeading, setToHeading] = useState(false);

  const mutation = useMutation({
    mutationFn: (endpoint: WebhookEndpointSummary) => deleteWebhook(client, endpoint.id),
    onSuccess: (_result, endpoint) => {
      onError(null);
      onNotice(T.removed(endpoint.url));
    },
    onError: (error) => {
      if (isNotFound(error)) {
        onNotice(T.notFound);
        onError(null);
      } else {
        onError(error);
      }
    },
    onSettled: async (_result, error, endpoint) => {
      await queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY });
      const relisted =
        queryClient.getQueryData<readonly WebhookEndpointSummary[]>(WEBHOOKS_QUERY_KEY);
      const stillPresent = relisted?.some((candidate) => candidate.id === endpoint.id) ?? false;
      flushSync(() => {
        setToHeading(error === null || isNotFound(error) || !stillPresent);
        setTarget(null);
      });
    },
  });

  return {
    target,
    pending: mutation.isPending,
    toHeading,
    ask: (endpoint) => {
      if (!mutation.isPending) {
        mutation.reset();
        onError(null);
        onNotice(null);
      }
      setToHeading(false);
      setTarget(endpoint);
    },
    cancel: () => {
      setTarget(null);
    },
    confirm: () => {
      if (target !== null && !mutation.isPending) {
        mutation.mutate(target);
      }
    },
  };
}

async function handleEndpointActionError({
  error,
  setActionError,
  setAnnouncement,
  queryClient,
}: {
  readonly error: Error;
  readonly setActionError: (error: Error | null) => void;
  readonly setAnnouncement: (message: string | null) => void;
  readonly queryClient: ReturnType<typeof useQueryClient>;
}): Promise<void> {
  if (isNotFound(error)) {
    setActionError(null);
    setAnnouncement(T.notFound);
    await queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY });
    return;
  }
  setActionError(error);
}

function isNotFound(error: Error): boolean {
  return (
    error instanceof ApiError &&
    error.failure.kind === "problem" &&
    error.failure.problem.code === "NOT_FOUND"
  );
}
