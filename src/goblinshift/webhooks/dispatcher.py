"""Despachante de entregas de webhooks com backoff exponencial, anti-SSRF e telemetria (ADR 076)."""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

import httpx2
from cryptography.exceptions import InvalidTag
from opentelemetry.trace import NoOpTracer, Status, StatusCode, Tracer
from opentelemetry.util.types import AttributeValue
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.identity.tables import app_user
from goblinshift.platform.db import unit_of_work
from goblinshift.platform.telemetry import ServiceRole, WideEventKind
from goblinshift.webhooks.crypto import decrypt_secret, sign_payload
from goblinshift.webhooks.ssrf import (
    DEFAULT_CONNECT_TIMEOUT_S,
    DEFAULT_TOTAL_TIMEOUT_S,
    SsrfBlockedError,
    WebhookDeliveryResponse,
    WebhookUrlError,
    send_pinned_webhook,
)
from goblinshift.webhooks.store import (
    MAX_DELIVERY_ATTEMPTS,
    RETRY_BACKOFFS,
    WebhookDeliveryStatus,
)
from goblinshift.webhooks.tables import webhook_delivery, webhook_endpoint

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 10
DEFAULT_TICK_BUDGET_S = 12.0
# Folga maior que `total_timeout_s` (10 s) para evitar duplo envio entre réplicas em voo.
_CLAIM_LEASE = timedelta(seconds=60)
_TRANSIENT_HTTP_STATUSES = frozenset({408, 429})

type WebhookSender = Callable[..., WebhookDeliveryResponse]
type Clock = Callable[[], datetime]
type MonotonicClock = Callable[[], float]


def _never() -> bool:
    return False


class _OutcomeKind(StrEnum):
    DELIVERED = "delivered"
    RETRY = "retry"
    FAILED = "failed"
    CANCELED = "canceled"


@dataclass(frozen=True)
class DispatchStats:
    """Contagens de uma volta do despachante de webhooks."""

    claimed: int = 0
    delivered: int = 0
    retried: int = 0
    failed: int = 0
    canceled: int = 0


@dataclass(frozen=True)
class _ClaimedDelivery:
    id: UUID
    endpoint_id: UUID
    owner_id: UUID
    event_type: str
    payload_json: str
    attempt_count: int
    url: str
    secret_ciphertext: bytes
    secret_nonce: bytes


@dataclass(frozen=True)
class _DeliveryResult:
    kind: _OutcomeKind
    http_status: int | None
    error_code: str | None
    latency_ms: int


class WebhookDispatcher:
    """Lê entregas pendentes vencidas, assina em memória e envia via TCP pinado."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        keys: Sequence[bytes],
        *,
        sender: WebhookSender = send_pinned_webhook,
        tracer: Tracer | None = None,
        clock: Clock = lambda: datetime.now(UTC),
        monotonic: MonotonicClock = time.monotonic,
        batch_size: int = DEFAULT_BATCH_SIZE,
        tick_budget_s: float = DEFAULT_TICK_BUDGET_S,
        connect_timeout_s: float = DEFAULT_CONNECT_TIMEOUT_S,
        total_timeout_s: float = DEFAULT_TOTAL_TIMEOUT_S,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size precisa ser pelo menos 1")
        if tick_budget_s <= 0:
            raise ValueError("tick_budget_s precisa ser positivo")
        self._factory = factory
        self._keys = tuple(keys)
        self._sender = sender
        self._tracer: Tracer = tracer if tracer is not None else NoOpTracer()
        self._clock = clock
        self._monotonic = monotonic
        self._batch_size = batch_size
        self._tick_budget_s = tick_budget_s
        self._connect_timeout_s = connect_timeout_s
        self._total_timeout_s = total_timeout_s

    def dispatch_due(self, *, should_stop: Callable[[], bool] = _never) -> DispatchStats:
        """Reivindica até `batch_size` entregas devidas e processa dentro do orçamento do tick."""
        if should_stop():
            return DispatchStats()
        tick_deadline = self._monotonic() + self._tick_budget_s
        claim_now = self._clock()
        to_deliver, canceled_events = self._claim_batch(claim_now)
        for event_type, attempt_count in canceled_events:
            self._emit_telemetry(
                event_type=event_type,
                outcome=_OutcomeKind.CANCELED,
                attempt=attempt_count,
                http_status=None,
                error_code=None,
                duration_ms=0,
            )

        delivered = retried = failed = 0
        for index, item in enumerate(to_deliver):
            remaining_s = tick_deadline - self._monotonic()
            if should_stop() or remaining_s <= 0:
                self._release_unattempted([pending.id for pending in to_deliver[index:]], claim_now)
                break
            total_timeout_s = min(self._total_timeout_s, remaining_s)
            connect_timeout_s = min(self._connect_timeout_s, total_timeout_s)
            attempt_number = item.attempt_count + 1
            result = self._deliver_one(
                item,
                connect_timeout_s=connect_timeout_s,
                total_timeout_s=total_timeout_s,
            )
            recorded_kind = self._record_outcome(item.id, attempt_number, result)
            self._emit_telemetry(
                event_type=item.event_type,
                outcome=recorded_kind,
                attempt=attempt_number,
                http_status=result.http_status,
                error_code=result.error_code,
                duration_ms=result.latency_ms,
            )
            if recorded_kind is _OutcomeKind.DELIVERED:
                delivered += 1
            elif recorded_kind is _OutcomeKind.RETRY:
                retried += 1
            else:
                failed += 1

        return DispatchStats(
            claimed=len(to_deliver) + len(canceled_events),
            delivered=delivered,
            retried=retried,
            failed=failed,
            canceled=len(canceled_events),
        )

    def _claim_batch(self, now: datetime) -> tuple[list[_ClaimedDelivery], list[tuple[str, int]]]:
        with unit_of_work(self._factory) as session:
            rows = session.execute(
                select(
                    webhook_delivery.c.id,
                    webhook_delivery.c.endpoint_id,
                    webhook_delivery.c.owner_id,
                    webhook_delivery.c.event_type,
                    webhook_delivery.c.payload_json,
                    webhook_delivery.c.attempt_count,
                    webhook_endpoint.c.url,
                    webhook_endpoint.c.enabled,
                    webhook_endpoint.c.deleted_at,
                    webhook_endpoint.c.secret_ciphertext,
                    webhook_endpoint.c.secret_nonce,
                    app_user.c.deletion_requested_at,
                )
                .join(webhook_endpoint, webhook_endpoint.c.id == webhook_delivery.c.endpoint_id)
                .join(app_user, app_user.c.id == webhook_delivery.c.owner_id)
                .where(
                    webhook_delivery.c.status == WebhookDeliveryStatus.PENDING,
                    or_(
                        webhook_delivery.c.next_attempt_at.is_(None),
                        webhook_delivery.c.next_attempt_at <= now,
                    ),
                )
                .order_by(
                    webhook_delivery.c.next_attempt_at.asc().nulls_first(),
                    webhook_delivery.c.created_at.asc(),
                    webhook_delivery.c.id.asc(),
                )
                .limit(self._batch_size)
                .with_for_update(skip_locked=True, of=webhook_delivery)
            ).all()
            if not rows:
                return [], []

            to_cancel_ids: list[UUID] = []
            canceled_events: list[tuple[str, int]] = []
            to_deliver: list[_ClaimedDelivery] = []
            for row in rows:
                if (
                    row.deletion_requested_at is not None
                    or row.deleted_at is not None
                    or not row.enabled
                ):
                    to_cancel_ids.append(row.id)
                    canceled_events.append((row.event_type, row.attempt_count))
                else:
                    to_deliver.append(
                        _ClaimedDelivery(
                            id=row.id,
                            endpoint_id=row.endpoint_id,
                            owner_id=row.owner_id,
                            event_type=row.event_type,
                            payload_json=row.payload_json,
                            attempt_count=row.attempt_count,
                            url=row.url,
                            secret_ciphertext=row.secret_ciphertext,
                            secret_nonce=row.secret_nonce,
                        )
                    )

            if to_cancel_ids:
                session.execute(
                    update(webhook_delivery)
                    .where(webhook_delivery.c.id.in_(to_cancel_ids))
                    .values(status=WebhookDeliveryStatus.CANCELED, next_attempt_at=None)
                )
            if to_deliver:
                # Reserva curta em `next_attempt_at` libera a transação antes da chamada HTTP.
                session.execute(
                    update(webhook_delivery)
                    .where(webhook_delivery.c.id.in_([item.id for item in to_deliver]))
                    .values(next_attempt_at=now + _CLAIM_LEASE)
                )
            return to_deliver, canceled_events

    def _release_unattempted(self, delivery_ids: list[UUID], due_at: datetime) -> None:
        if not delivery_ids:
            return
        with unit_of_work(self._factory) as session:
            session.execute(
                update(webhook_delivery)
                .where(
                    webhook_delivery.c.id.in_(delivery_ids),
                    webhook_delivery.c.status == WebhookDeliveryStatus.PENDING,
                )
                .values(next_attempt_at=due_at)
            )

    def _deliver_one(
        self,
        item: _ClaimedDelivery,
        *,
        connect_timeout_s: float,
        total_timeout_s: float,
    ) -> _DeliveryResult:
        started = self._monotonic()
        try:
            secret = decrypt_secret(
                item.secret_ciphertext,
                item.secret_nonce,
                self._keys,
                owner_id=item.owner_id,
                endpoint_id=item.endpoint_id,
            )
        except InvalidTag, ValueError:
            return _DeliveryResult(
                kind=_OutcomeKind.FAILED,
                http_status=None,
                error_code="secret_decrypt_failed",
                latency_ms=_elapsed_ms(self._monotonic(), started),
            )

        timestamp = int(self._clock().timestamp())
        body_bytes = item.payload_json.encode("utf-8")
        signature = sign_payload(secret, timestamp, body_bytes)
        headers = {
            "Content-Type": "application/json",
            "X-GoblinShift-Delivery": str(item.id),
            "X-GoblinShift-Event": item.event_type,
            "X-GoblinShift-Timestamp": str(timestamp),
            "X-GoblinShift-Signature": signature,
        }
        try:
            response = self._sender(
                item.url,
                body_bytes,
                headers,
                connect_timeout_s=connect_timeout_s,
                total_timeout_s=total_timeout_s,
            )
        except WebhookUrlError:
            return _DeliveryResult(
                kind=_OutcomeKind.FAILED,
                http_status=None,
                error_code="invalid_webhook_url",
                latency_ms=_elapsed_ms(self._monotonic(), started),
            )
        except SsrfBlockedError:
            return _DeliveryResult(
                kind=_OutcomeKind.FAILED,
                http_status=None,
                error_code="ssrf_blocked",
                latency_ms=_elapsed_ms(self._monotonic(), started),
            )
        except httpx2.TimeoutException:
            return _DeliveryResult(
                kind=_OutcomeKind.RETRY,
                http_status=None,
                error_code="timeout",
                latency_ms=_elapsed_ms(self._monotonic(), started),
            )
        except httpx2.HTTPError, OSError:
            return _DeliveryResult(
                kind=_OutcomeKind.RETRY,
                http_status=None,
                error_code="network_error",
                latency_ms=_elapsed_ms(self._monotonic(), started),
            )

        return _classify_http_response(response)

    def _record_outcome(
        self, delivery_id: UUID, attempt_number: int, result: _DeliveryResult
    ) -> _OutcomeKind:
        now = self._clock()
        if result.kind is _OutcomeKind.DELIVERED:
            values: dict[str, object] = {
                "status": WebhookDeliveryStatus.DELIVERED,
                "attempt_count": attempt_number,
                "next_attempt_at": None,
                "last_http_status": result.http_status,
                "last_error_code": None,
                "last_latency_ms": result.latency_ms,
                "delivered_at": now,
            }
            effective_kind = _OutcomeKind.DELIVERED
        elif result.kind is _OutcomeKind.RETRY and attempt_number < MAX_DELIVERY_ATTEMPTS:
            backoff = RETRY_BACKOFFS[attempt_number - 1]
            values = {
                "status": WebhookDeliveryStatus.PENDING,
                "attempt_count": attempt_number,
                "next_attempt_at": now + backoff,
                "last_http_status": result.http_status,
                "last_error_code": result.error_code,
                "last_latency_ms": result.latency_ms,
            }
            effective_kind = _OutcomeKind.RETRY
        else:
            values = {
                "status": WebhookDeliveryStatus.FAILED,
                "attempt_count": attempt_number,
                "next_attempt_at": None,
                "last_http_status": result.http_status,
                "last_error_code": result.error_code,
                "last_latency_ms": result.latency_ms,
            }
            effective_kind = _OutcomeKind.FAILED

        with unit_of_work(self._factory) as session:
            session.execute(
                update(webhook_delivery)
                .where(
                    webhook_delivery.c.id == delivery_id,
                    webhook_delivery.c.status == WebhookDeliveryStatus.PENDING,
                )
                .values(**values)
            )
        return effective_kind

    def _emit_telemetry(
        self,
        *,
        event_type: str,
        outcome: _OutcomeKind,
        attempt: int,
        http_status: int | None,
        error_code: str | None,
        duration_ms: int,
    ) -> None:
        attributes: dict[str, AttributeValue] = {
            "main": True,
            "event.kind": WideEventKind.WEBHOOK_DELIVERY.value,
            "service.role": ServiceRole.MAINTENANCE.value,
            "webhook.event_type": event_type,
            "webhook.outcome": outcome.value,
            "webhook.attempt": attempt,
            "webhook.duration_ms": duration_ms,
        }
        if http_status is not None:
            attributes["webhook.http_status"] = http_status
        if error_code is not None:
            attributes["webhook.error_code"] = error_code

        span = self._tracer.start_span("webhook.delivery", attributes=attributes)
        if outcome is _OutcomeKind.FAILED:
            span.set_status(Status(StatusCode.ERROR, error_code or "webhook_failed"))
        span.end()

        fields: dict[str, object] = {
            "webhook.event_type": event_type,
            "webhook.outcome": outcome.value,
            "webhook.attempt": attempt,
            "webhook.duration_ms": duration_ms,
            "webhook.http_status": http_status,
            "webhook.error_code": error_code,
        }
        if outcome in (_OutcomeKind.DELIVERED, _OutcomeKind.CANCELED):
            logger.info("webhook processado", extra={"fields": fields})
        else:
            logger.warning("entrega de webhook falhou", extra={"fields": fields})


def _classify_http_response(response: WebhookDeliveryResponse) -> _DeliveryResult:
    status = response.status_code
    if 200 <= status < 300:
        return _DeliveryResult(
            kind=_OutcomeKind.DELIVERED,
            http_status=status,
            error_code=None,
            latency_ms=response.latency_ms,
        )
    if response.error_code == "redirect_blocked" or 300 <= status < 400:
        return _DeliveryResult(
            kind=_OutcomeKind.FAILED,
            http_status=status,
            error_code="redirect_blocked",
            latency_ms=response.latency_ms,
        )
    if status in _TRANSIENT_HTTP_STATUSES or status >= 500 or status < 200:
        return _DeliveryResult(
            kind=_OutcomeKind.RETRY,
            http_status=status,
            error_code=f"http_{status}",
            latency_ms=response.latency_ms,
        )
    return _DeliveryResult(
        kind=_OutcomeKind.FAILED,
        http_status=status,
        error_code=f"http_{status}",
        latency_ms=response.latency_ms,
    )


def _elapsed_ms(now: float, started: float) -> int:
    return max(0, round((now - started) * 1000))
