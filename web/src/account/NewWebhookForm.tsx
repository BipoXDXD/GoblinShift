import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type ReactElement, type SubmitEvent } from "react";
import { useSearchParams } from "react-router";

import { useApiClient } from "../api/ApiClientContext";
import { useIdempotencyKey } from "../api/idempotency";
import { ErrorSummary, type FormIssue } from "../components/a11y/ErrorSummary";
import { Field } from "../components/a11y/Field";
import { FieldGroup } from "../components/a11y/FieldGroup";
import { FailureNotice } from "../components/feedback/FailureNotice";
import { Button } from "../components/ui/Button";
import { TEXT } from "../text";
import { isReauthRequired } from "./newKeyParams";
import {
  createWebhook,
  newWebhookChoicesToSearch,
  parseNewWebhook,
  WEBHOOK_EVENTS,
  WEBHOOK_URL_LIMITS,
  WEBHOOKS_QUERY_KEY,
  withoutNewWebhookChoices,
  type CreatedWebhook,
  type CreateWebhookCommand,
  type NewWebhookChoices,
  type NewWebhookErrors,
  type WebhookEvent,
} from "./webhooksApi";

const T = TEXT.account.webhooks;
const NO_ERRORS: NewWebhookErrors = { url: null, events: null };

interface NewWebhookFormProps {
  readonly onCreated: (webhook: CreatedWebhook) => void;
  readonly onCancel: () => void;
  readonly initial?: NewWebhookChoices | undefined;
}

/**
 * Formulário de criação de webhook (`POST /api/v1/webhooks`).
 * Preserva apenas URL e eventos na query string quando o servidor responde `REAUTH_REQUIRED`;
 * o segredo nunca entra em URL, storage ou cache (`gcTime: 0` + `reset()`).
 */
export function NewWebhookForm({
  onCreated,
  onCancel,
  initial,
}: NewWebhookFormProps): ReactElement {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const headingId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const ids = { url: useId(), events: useId(), kept: useId() };
  const [, setSearchParams] = useSearchParams();
  const [url, setUrl] = useState(initial?.url ?? "");
  const [events, setEvents] = useState<ReadonlySet<WebhookEvent>>(
    () => new Set(initial?.events ?? ["run.succeeded", "run.failed"]),
  );
  const [errors, setErrors] = useState<NewWebhookErrors>(NO_ERRORS);
  const [attempt, setAttempt] = useState(0);

  const intent = JSON.stringify({
    url: url.trim(),
    events: WEBHOOK_EVENTS.filter((candidate) => events.has(candidate)),
  });
  const idempotency = useIdempotencyKey(intent);

  useEffect(() => {
    heading.current?.focus();
  }, []);

  const create = useMutation({
    mutationFn: ({
      command,
      idempotencyKey,
    }: {
      readonly command: CreateWebhookCommand;
      readonly idempotencyKey: string;
    }) => createWebhook(client, command, idempotencyKey),
    gcTime: 0,
    onSuccess: async (webhook) => {
      create.reset();
      idempotency.rotate();
      setSearchParams(withoutNewWebhookChoices, { replace: true });
      onCreated(webhook);
      await queryClient.invalidateQueries({ queryKey: WEBHOOKS_QUERY_KEY });
    },
    onError: (error, { command }) => {
      if (isReauthRequired(error)) {
        setSearchParams(
          (current) =>
            newWebhookChoicesToSearch({ url: command.url, events: command.events }, current),
          { replace: true },
        );
      }
    },
  });

  const submit = (event: SubmitEvent<HTMLFormElement>): void => {
    event.preventDefault();
    if (create.isPending) {
      return;
    }
    const parsed = parseNewWebhook({ url, events }, WEBHOOK_EVENTS);
    setAttempt((value) => value + 1);
    if (!parsed.ok) {
      setErrors(parsed.errors);
      return;
    }
    setErrors(NO_ERRORS);
    idempotency.markSent(intent);
    create.mutate({ command: parsed.command, idempotencyKey: idempotency.key });
  };

  const toggleEvent = (webhookEvent: WebhookEvent, checked: boolean): void => {
    setEvents((current) => {
      const next = new Set(current);
      if (checked) {
        next.add(webhookEvent);
      } else {
        next.delete(webhookEvent);
      }
      return next;
    });
  };

  const issues: FormIssue[] = [
    ...(errors.url === null ? [] : [{ fieldId: ids.url, label: T.urlLabel, message: errors.url }]),
    ...(errors.events === null
      ? []
      : [{ fieldId: firstEventId(ids.events), label: T.eventsLabel, message: errors.events }]),
  ];

  return (
    <form
      aria-labelledby={headingId}
      aria-describedby={initial === undefined ? undefined : ids.kept}
      noValidate
      onSubmit={submit}
      className="flex flex-col gap-6 rounded-lg bg-surface-sunken p-6"
    >
      <h3 id={headingId} ref={heading} tabIndex={-1} className="font-semibold text-fg">
        {T.formHeading}
      </h3>
      {initial !== undefined && (
        <p id={ids.kept} className="text-sm text-fg-muted">
          {T.choicesKept}
        </p>
      )}
      <ErrorSummary issues={issues} attempt={attempt} headingLevel={4} />
      <Field id={ids.url} label={T.urlLabel} description={T.urlHint} error={errors.url}>
        {(control) => (
          <input
            {...control}
            type="url"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            maxLength={WEBHOOK_URL_LIMITS.max}
            placeholder="https://hooks.example.com/goblinshift"
            className="font-mono text-sm"
            value={url}
            onChange={(event) => {
              setUrl(event.currentTarget.value);
            }}
          />
        )}
      </Field>
      <FieldGroup id={ids.events} legend={T.eventsLabel} error={errors.events}>
        <div className="flex flex-col gap-1">
          {WEBHOOK_EVENTS.map((webhookEvent, index) => (
            <Field
              key={webhookEvent}
              id={index === 0 ? firstEventId(ids.events) : `${ids.events}-${webhookEvent}`}
              label={T.eventLabels[webhookEvent]}
              layout="inline"
            >
              {(control) => (
                <input
                  {...control}
                  type="checkbox"
                  checked={events.has(webhookEvent)}
                  onChange={(event) => {
                    toggleEvent(webhookEvent, event.currentTarget.checked);
                  }}
                />
              )}
            </Field>
          ))}
        </div>
      </FieldGroup>
      {create.error !== null && (
        <FailureNotice
          error={create.error}
          headingLevel={4}
          messages={{
            STATE_CONFLICT: T.tooMany,
          }}
        />
      )}
      <div className="flex flex-col gap-3 sm:flex-row">
        <Button type="submit" variant="primary" aria-disabled={create.isPending}>
          {create.isPending ? T.creating : T.create}
        </Button>
        <Button type="button" variant="secondary" onClick={onCancel}>
          {T.cancel}
        </Button>
      </div>
    </form>
  );
}

function firstEventId(groupId: string): string {
  return `${groupId}-primeiro`;
}
