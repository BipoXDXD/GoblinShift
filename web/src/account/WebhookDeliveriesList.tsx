import { useQuery } from "@tanstack/react-query";
import { Ban, CircleCheck, CircleX, Clock, RefreshCw, type LucideIcon } from "lucide-react";
import { useId, type ReactElement } from "react";
import { Link } from "react-router";

import { useApiClient } from "../api/ApiClientContext";
import { runPath } from "../app/paths";
import { FailureNotice } from "../components/feedback/FailureNotice";
import { Button } from "../components/ui/Button";
import { formatCount, formatDateTime } from "../format";
import { TEXT } from "../text";
import {
  listWebhookDeliveries,
  WEBHOOK_MAX_ATTEMPTS,
  webhookDeliveriesQueryKey,
  type WebhookDeliveryStatus,
  type WebhookDeliverySummary,
} from "./webhooksApi";

const T = TEXT.account.webhooks;

type Tone = "success" | "danger" | "info";

const TONES: Record<Tone, string> = {
  success: "bg-success-bg text-success-fg",
  danger: "bg-danger-bg text-danger-fg",
  info: "bg-info-bg text-info-fg",
};

const DELIVERY_LOOK: Record<
  WebhookDeliveryStatus,
  { readonly icon: LucideIcon; readonly tone: Tone }
> = {
  pending: { icon: Clock, tone: "info" },
  delivered: { icon: CircleCheck, tone: "success" },
  failed: { icon: CircleX, tone: "danger" },
  canceled: { icon: Ban, tone: "info" },
};

interface WebhookDeliveriesListProps {
  readonly webhookId: string;
  readonly webhookUrl: string;
}

/**
 * Painel de entregas por endpoint (inspiração Vercel / ElevenLabs / Resend):
 * linhas escaneáveis com badge de status HTTP, tipo de evento, latência em `tabular-nums`,
 * contagem de tentativas (`1/5`), código de erro quando falha e atualização sob demanda.
 */
export function WebhookDeliveriesList({
  webhookId,
  webhookUrl,
}: WebhookDeliveriesListProps): ReactElement {
  const client = useApiClient();
  const headingId = useId();
  const deliveries = useQuery({
    queryKey: webhookDeliveriesQueryKey(webhookId),
    queryFn: ({ signal }) => listWebhookDeliveries(client, webhookId, signal),
  });

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3 rounded-lg bg-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={headingId} className="text-base font-semibold text-fg">
          {T.deliveriesHeading}
        </h3>
        <Button
          type="button"
          variant="secondary"
          aria-busy={deliveries.isFetching}
          onClick={() => void deliveries.refetch()}
        >
          <RefreshCw aria-hidden="true" className="size-4" />
          {deliveries.isFetching ? T.reloadingDeliveries : T.reloadDeliveries}{" "}
          <span className="sr-only">{T.deliveriesOfEndpoint(webhookUrl)}</span>
        </Button>
      </div>
      <DeliveriesBody
        deliveries={deliveries.data ?? null}
        error={deliveries.error}
        webhookUrl={webhookUrl}
      />
    </section>
  );
}

interface DeliveriesBodyProps {
  readonly deliveries: readonly WebhookDeliverySummary[] | null;
  readonly error: Error | null;
  readonly webhookUrl: string;
}

function DeliveriesBody({ deliveries, error, webhookUrl }: DeliveriesBodyProps): ReactElement {
  if (deliveries === null) {
    return error === null ? (
      <p className="text-sm text-fg-muted">{T.deliveriesLoading}</p>
    ) : (
      <FailureNotice error={error} headingLevel={4} />
    );
  }
  if (deliveries.length === 0) {
    return <p className="text-sm text-fg-muted">{T.deliveriesEmpty}</p>;
  }
  return (
    <ul aria-label={T.deliveriesListLabel(webhookUrl)} className="flex flex-col gap-2">
      {deliveries.map((delivery) => (
        <li
          key={delivery.id}
          className="flex flex-col gap-2 rounded-lg bg-surface-sunken p-3 text-sm sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex flex-wrap items-center gap-2">
            <DeliveryStatusBadge status={delivery.status} />
            {delivery.http_status !== null && <HttpStatusPill status={delivery.http_status} />}
            <span className="font-mono font-semibold text-fg">{delivery.event_type}</span>
            {delivery.error_code !== null && (
              <span className="rounded-full bg-danger-bg px-3 py-1 font-mono text-xs font-semibold text-danger-fg">
                {delivery.error_code}
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted tabular-nums">
            <span>{T.attemptsCount(delivery.attempt_count, WEBHOOK_MAX_ATTEMPTS)}</span>
            {delivery.latency_ms !== null && (
              <span>{T.latencyMs(formatCount(delivery.latency_ms))}</span>
            )}
            <span>{formatDateTime(delivery.delivered_at ?? delivery.created_at)}</span>
            {delivery.run_id !== null && (
              <Link
                to={runPath(delivery.run_id)}
                className="inline-flex min-h-11 items-center font-semibold"
              >
                {T.viewRun}
              </Link>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Estado da entrega com ícone e texto (WCAG 1.4.1). */
export function DeliveryStatusBadge({
  status,
}: {
  readonly status: WebhookDeliveryStatus;
}): ReactElement {
  const { icon: Icon, tone } = DELIVERY_LOOK[status];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-semibold ${TONES[tone]}`}
    >
      <Icon aria-hidden="true" className="size-4" />
      {T.deliveryStatuses[status]}
    </span>
  );
}

/** Status HTTP da tentativa com contraste semântico e `tabular-nums`. */
export function HttpStatusPill({ status }: { readonly status: number }): ReactElement {
  const tone = status >= 200 && status < 300 ? TONES.success : TONES.danger;
  return (
    <span className={`rounded-full px-3 py-1 font-mono text-xs font-semibold tabular-nums ${tone}`}>
      {T.httpStatus(status)}
    </span>
  );
}
