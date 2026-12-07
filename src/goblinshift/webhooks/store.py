"""Persistência de endpoints e outbox transacional de entregas de webhooks (ADR 076)."""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.orm import Session

from goblinshift.identity import UnknownAccountError
from goblinshift.identity.accounts import ACTIVE_STATUS
from goblinshift.identity.tables import app_user
from goblinshift.platform.sql import skip_locked_batch
from goblinshift.runs.lifecycle import RunState
from goblinshift.runs.store import LoadedRun
from goblinshift.runs.tables import run, run_output
from goblinshift.webhooks.crypto import encrypt_secret, generate_signing_secret
from goblinshift.webhooks.ssrf import validate_webhook_url
from goblinshift.webhooks.tables import webhook_delivery, webhook_endpoint

MAX_ACTIVE_ENDPOINTS = 5
MAX_STORED_ENDPOINTS = 20
WEBHOOK_RETENTION = timedelta(days=30)
WEBHOOK_OVERDUE_AFTER = timedelta(minutes=5)
MAX_DELIVERY_ATTEMPTS = 5
RETRY_BACKOFFS: tuple[timedelta, ...] = (
    timedelta(seconds=30),
    timedelta(seconds=120),
    timedelta(seconds=600),
    timedelta(seconds=3600),
)
TEST_EVENT = "webhook.test"


class WebhookEvent(StrEnum):
    """Eventos públicos assinados por webhook (ADR 076)."""

    RUN_SUCCEEDED = "run.succeeded"
    RUN_FAILED = "run.failed"
    RUN_CANCELED = "run.canceled"


class WebhookDeliveryStatus(StrEnum):
    """Estados da entrega na outbox PostgreSQL."""

    PENDING = "pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    CANCELED = "canceled"


class ActiveWebhookLimitError(Exception):
    """A conta já atingiu `MAX_ACTIVE_ENDPOINTS` webhooks ativos."""


class StoredWebhookLimitError(Exception):
    """A conta já atingiu `MAX_STORED_ENDPOINTS` webhooks guardados (incluindo excluídos)."""


class WebhookAlreadyCreatedError(Exception):
    """A `Idempotency-Key` já criou um endpoint nesta conta."""

    def __init__(self, endpoint_id: UUID) -> None:
        super().__init__(f"a Idempotency-Key já criou o webhook {endpoint_id}")
        self.endpoint_id = endpoint_id


class WebhookNotFoundError(LookupError):
    """Endpoint inexistente, já excluído ou pertencente a outra conta."""


class WebhookDisabledError(Exception):
    """Não é possível disparar entrega de teste para um endpoint pausado."""


class WebhookUpdateEmptyError(ValueError):
    """Atualização sem nenhum campo modificável (`enabled` ou `events`)."""


@dataclass(frozen=True)
class WebhookDeliverySummary:
    """Metadados de uma tentativa/entrega de webhook; nunca inclui segredo nem corpo externo."""

    id: UUID
    event_type: str
    status: str
    attempt_count: int
    http_status: int | None
    error_code: str | None
    latency_ms: int | None
    run_id: UUID | None
    created_at: datetime
    delivered_at: datetime | None


@dataclass(frozen=True)
class WebhookEndpointSummary:
    """Visão pública de um endpoint de webhook sem o segredo cifrado."""

    id: UUID
    url: str
    events: tuple[WebhookEvent, ...]
    enabled: bool
    secret_prefix: str
    created_at: datetime
    last_delivery: WebhookDeliverySummary | None


@dataclass(frozen=True)
class CreatedWebhookEndpoint:
    """Resultado único da criação de um endpoint com o `signing_secret` em claro."""

    endpoint: WebhookEndpointSummary
    signing_secret: str = field(repr=False)


@dataclass(frozen=True)
class RotatedSecretResult:
    """Resultado único da rotação de segredo com o novo `signing_secret` em claro."""

    id: UUID
    secret_prefix: str
    signing_secret: str = field(repr=False)


_RUN_STATUS_TO_EVENT: dict[str, WebhookEvent] = {
    "succeeded": WebhookEvent.RUN_SUCCEEDED,
    "succeeded_with_warnings": WebhookEvent.RUN_SUCCEEDED,
    "failed": WebhookEvent.RUN_FAILED,
    "canceled": WebhookEvent.RUN_CANCELED,
}

_DELIVERY_COLUMNS = (
    webhook_delivery.c.id,
    webhook_delivery.c.event_type,
    webhook_delivery.c.status,
    webhook_delivery.c.attempt_count,
    webhook_delivery.c.last_http_status,
    webhook_delivery.c.last_error_code,
    webhook_delivery.c.last_latency_ms,
    webhook_delivery.c.run_id,
    webhook_delivery.c.created_at,
    webhook_delivery.c.delivered_at,
)


def create_endpoint(
    session: Session,
    *,
    owner_id: UUID,
    url: str,
    events: Iterable[WebhookEvent],
    encryption_key: bytes,
    now: datetime,
    idem_key: str | None = None,
) -> CreatedWebhookEndpoint:
    """Cria um endpoint sob trava na linha da conta, validando idempotência e limites."""
    normalized_url = validate_webhook_url(url)
    normalized_events = _normalize_events(events)
    _lock_active_account(session, owner_id)

    if idem_key is not None:
        previous = session.execute(
            select(webhook_endpoint.c.id).where(
                webhook_endpoint.c.owner_id == owner_id,
                webhook_endpoint.c.idempotency_key == idem_key,
            )
        ).scalar_one_or_none()
        if previous is not None:
            raise WebhookAlreadyCreatedError(previous)

    active, stored = session.execute(
        select(
            func.count().filter(webhook_endpoint.c.deleted_at.is_(None)),
            func.count(),
        )
        .select_from(webhook_endpoint)
        .where(webhook_endpoint.c.owner_id == owner_id)
    ).one()
    if active >= MAX_ACTIVE_ENDPOINTS:
        raise ActiveWebhookLimitError(f"a conta já tem {MAX_ACTIVE_ENDPOINTS} webhooks ativos")
    if stored >= MAX_STORED_ENDPOINTS:
        raise StoredWebhookLimitError(f"a conta já guarda {MAX_STORED_ENDPOINTS} webhooks")

    endpoint_id = uuid7()
    signing_secret, secret_prefix = generate_signing_secret()
    ciphertext, nonce = encrypt_secret(
        signing_secret, encryption_key, owner_id=owner_id, endpoint_id=endpoint_id
    )
    session.execute(
        insert(webhook_endpoint).values(
            id=endpoint_id,
            owner_id=owner_id,
            url=normalized_url,
            events=_encode_events(normalized_events),
            enabled=True,
            secret_ciphertext=ciphertext,
            secret_nonce=nonce,
            secret_prefix=secret_prefix,
            idempotency_key=idem_key,
            created_at=now,
            updated_at=now,
        )
    )
    return CreatedWebhookEndpoint(
        endpoint=WebhookEndpointSummary(
            id=endpoint_id,
            url=normalized_url,
            events=normalized_events,
            enabled=True,
            secret_prefix=secret_prefix,
            created_at=now,
            last_delivery=None,
        ),
        signing_secret=signing_secret,
    )


def list_endpoints(session: Session, owner_id: UUID) -> list[WebhookEndpointSummary]:
    """Lista endpoints ativos da conta (mais novos primeiro) já com a última entrega sem N+1."""
    rows = session.execute(
        select(
            webhook_endpoint.c.id,
            webhook_endpoint.c.url,
            webhook_endpoint.c.events,
            webhook_endpoint.c.enabled,
            webhook_endpoint.c.secret_prefix,
            webhook_endpoint.c.created_at,
        )
        .where(
            webhook_endpoint.c.owner_id == owner_id,
            webhook_endpoint.c.deleted_at.is_(None),
        )
        .order_by(webhook_endpoint.c.created_at.desc(), webhook_endpoint.c.id.desc())
    ).all()
    if not rows:
        return []
    last_by_endpoint = _latest_deliveries(session, [row.id for row in rows])
    return [
        WebhookEndpointSummary(
            id=row.id,
            url=row.url,
            events=_decode_events(row.events),
            enabled=row.enabled,
            secret_prefix=row.secret_prefix,
            created_at=row.created_at,
            last_delivery=last_by_endpoint.get(row.id),
        )
        for row in rows
    ]


def update_endpoint(
    session: Session,
    *,
    owner_id: UUID,
    webhook_id: UUID,
    enabled: bool | None = None,
    events: Iterable[WebhookEvent] | None = None,
    now: datetime,
) -> WebhookEndpointSummary:
    """Atualiza `enabled` e/ou `events` de um endpoint ativo da conta."""
    if enabled is None and events is None:
        raise WebhookUpdateEmptyError("informe enabled ou events")
    values: dict[str, object] = {"updated_at": now}
    if enabled is not None:
        values["enabled"] = enabled
    if events is not None:
        values["events"] = _encode_events(_normalize_events(events))

    row = session.execute(
        update(webhook_endpoint)
        .where(
            webhook_endpoint.c.id == webhook_id,
            webhook_endpoint.c.owner_id == owner_id,
            webhook_endpoint.c.deleted_at.is_(None),
        )
        .values(**values)
        .returning(
            webhook_endpoint.c.id,
            webhook_endpoint.c.url,
            webhook_endpoint.c.events,
            webhook_endpoint.c.enabled,
            webhook_endpoint.c.secret_prefix,
            webhook_endpoint.c.created_at,
        )
    ).one_or_none()
    if row is None:
        raise WebhookNotFoundError(f"webhook {webhook_id} não encontrado")
    last_by_endpoint = _latest_deliveries(session, [row.id])
    return WebhookEndpointSummary(
        id=row.id,
        url=row.url,
        events=_decode_events(row.events),
        enabled=row.enabled,
        secret_prefix=row.secret_prefix,
        created_at=row.created_at,
        last_delivery=last_by_endpoint.get(row.id),
    )


def soft_delete_endpoint(session: Session, owner_id: UUID, webhook_id: UUID, now: datetime) -> bool:
    """Exclui logicamente o endpoint e cancela entregas pendentes dele."""
    deleted = session.execute(
        update(webhook_endpoint)
        .where(
            webhook_endpoint.c.id == webhook_id,
            webhook_endpoint.c.owner_id == owner_id,
            webhook_endpoint.c.deleted_at.is_(None),
        )
        .values(deleted_at=now, updated_at=now, enabled=False)
        .returning(webhook_endpoint.c.id)
    ).scalar_one_or_none()
    if deleted is None:
        return False
    session.execute(
        update(webhook_delivery)
        .where(
            webhook_delivery.c.endpoint_id == webhook_id,
            webhook_delivery.c.owner_id == owner_id,
            webhook_delivery.c.status == WebhookDeliveryStatus.PENDING,
        )
        .values(status=WebhookDeliveryStatus.CANCELED, next_attempt_at=None)
    )
    return True


def rotate_endpoint_secret(
    session: Session,
    *,
    owner_id: UUID,
    webhook_id: UUID,
    encryption_key: bytes,
    now: datetime,
) -> RotatedSecretResult:
    """Gera e persiste um novo segredo cifrado para o endpoint ativo."""
    found = session.execute(
        select(webhook_endpoint.c.id)
        .where(
            webhook_endpoint.c.id == webhook_id,
            webhook_endpoint.c.owner_id == owner_id,
            webhook_endpoint.c.deleted_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if found is None:
        raise WebhookNotFoundError(f"webhook {webhook_id} não encontrado")

    signing_secret, secret_prefix = generate_signing_secret()
    ciphertext, nonce = encrypt_secret(
        signing_secret, encryption_key, owner_id=owner_id, endpoint_id=webhook_id
    )
    session.execute(
        update(webhook_endpoint)
        .where(webhook_endpoint.c.id == webhook_id)
        .values(
            secret_ciphertext=ciphertext,
            secret_nonce=nonce,
            secret_prefix=secret_prefix,
            updated_at=now,
        )
    )
    return RotatedSecretResult(
        id=webhook_id, secret_prefix=secret_prefix, signing_secret=signing_secret
    )


def enqueue_test_delivery(
    session: Session,
    *,
    owner_id: UUID,
    webhook_id: UUID,
    now: datetime,
) -> WebhookDeliverySummary:
    """Enfileira uma entrega sintética `webhook.test` se o endpoint existir e estiver habilitado."""
    row = session.execute(
        select(webhook_endpoint.c.enabled)
        .where(
            webhook_endpoint.c.id == webhook_id,
            webhook_endpoint.c.owner_id == owner_id,
            webhook_endpoint.c.deleted_at.is_(None),
        )
        .with_for_update(read=True)
    ).one_or_none()
    if row is None:
        raise WebhookNotFoundError(f"webhook {webhook_id} não encontrado")
    if not row.enabled:
        raise WebhookDisabledError(f"webhook {webhook_id} está pausado")

    delivery_id = uuid7()
    payload = {
        "event_id": str(delivery_id),
        "event_type": TEST_EVENT,
        "occurred_at": _isoformat_utc(now),
        "data": {"endpoint_id": str(webhook_id), "ping": True},
    }
    session.execute(
        insert(webhook_delivery).values(
            id=delivery_id,
            endpoint_id=webhook_id,
            owner_id=owner_id,
            run_id=None,
            event_type=TEST_EVENT,
            payload_json=_canonical_json(payload),
            status=WebhookDeliveryStatus.PENDING,
            attempt_count=0,
            next_attempt_at=now,
            created_at=now,
        )
    )
    return WebhookDeliverySummary(
        id=delivery_id,
        event_type=TEST_EVENT,
        status=WebhookDeliveryStatus.PENDING,
        attempt_count=0,
        http_status=None,
        error_code=None,
        latency_ms=None,
        run_id=None,
        created_at=now,
        delivered_at=None,
    )


def list_deliveries(
    session: Session, *, owner_id: UUID, webhook_id: UUID, limit: int = 20
) -> list[WebhookDeliverySummary]:
    """Lista as entregas mais recentes de um endpoint ativo da conta."""
    exists_row = session.execute(
        select(webhook_endpoint.c.id).where(
            webhook_endpoint.c.id == webhook_id,
            webhook_endpoint.c.owner_id == owner_id,
            webhook_endpoint.c.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if exists_row is None:
        raise WebhookNotFoundError(f"webhook {webhook_id} não encontrado")

    rows = session.execute(
        select(*_DELIVERY_COLUMNS)
        .where(
            webhook_delivery.c.endpoint_id == webhook_id,
            webhook_delivery.c.owner_id == owner_id,
        )
        .order_by(webhook_delivery.c.created_at.desc(), webhook_delivery.c.id.desc())
        .limit(limit)
    ).all()
    return [_delivery_summary(row) for row in rows]


def enqueue_for_terminal_run(
    session: Session,
    *,
    run_id: UUID,
    owner_id: UUID,
    status: str,
    summary: Mapping[str, object] | None,
    now: datetime,
) -> int:
    """Enfileira entregas na outbox para uma Run recém-chegada a estado terminal."""
    event = _RUN_STATUS_TO_EVENT.get(status)
    if event is None:
        return 0

    deletion_requested_at = session.execute(
        select(app_user.c.deletion_requested_at).where(app_user.c.id == owner_id)
    ).scalar_one_or_none()
    if deletion_requested_at is not None:
        return 0

    endpoints = session.execute(
        select(webhook_endpoint.c.id, webhook_endpoint.c.events)
        .where(
            webhook_endpoint.c.owner_id == owner_id,
            webhook_endpoint.c.deleted_at.is_(None),
            webhook_endpoint.c.enabled.is_(True),
        )
        .order_by(webhook_endpoint.c.created_at, webhook_endpoint.c.id)
    ).all()
    matching_ids = [row.id for row in endpoints if event in _decode_events(row.events)]
    if not matching_ids:
        return 0

    run_row = session.execute(
        select(run.c.recipe_id, run.c.recipe_version, run.c.summary).where(
            run.c.id == run_id, run.c.owner_id == owner_id
        )
    ).one_or_none()
    if run_row is None:
        return 0

    output_count, rejected_count = _run_counts(session, run_id, summary, run_row.summary)
    occurred_at = _isoformat_utc(now)
    rows_to_insert: list[dict[str, object]] = []
    for endpoint_id in matching_ids:
        delivery_id = uuid7()
        payload = {
            "event_id": str(delivery_id),
            "event_type": event.value,
            "occurred_at": occurred_at,
            "data": {
                "run_id": str(run_id),
                "recipe_id": run_row.recipe_id,
                "recipe_version": run_row.recipe_version,
                "status": status,
                "output_count": output_count,
                "rejected_count": rejected_count,
            },
        }
        rows_to_insert.append(
            {
                "id": delivery_id,
                "endpoint_id": endpoint_id,
                "owner_id": owner_id,
                "run_id": run_id,
                "event_type": event.value,
                "payload_json": _canonical_json(payload),
                "status": WebhookDeliveryStatus.PENDING,
                "attempt_count": 0,
                "next_attempt_at": now,
                "created_at": now,
            }
        )
    session.execute(insert(webhook_delivery), rows_to_insert)
    return len(rows_to_insert)


def on_run_terminal(
    session: Session,
    loaded: LoadedRun,
    new_state: RunState,
    summary: Mapping[str, object] | None,
) -> None:
    """Adaptador de `RunTerminalHook` (`runs.store`) para enfileirar webhooks na mesma transação."""
    enqueue_for_terminal_run(
        session,
        run_id=loaded.run_id,
        owner_id=loaded.owner_id,
        status=new_state.status.value,
        summary=summary,
        now=loaded.now,
    )


def cancel_pending_for_owner(session: Session, owner_id: UUID) -> int:
    """Cancela todas as entregas `pending` da conta (ex.: em `DELETE /me`)."""
    canceled = session.execute(
        update(webhook_delivery)
        .where(
            webhook_delivery.c.owner_id == owner_id,
            webhook_delivery.c.status == WebhookDeliveryStatus.PENDING,
        )
        .values(status=WebhookDeliveryStatus.CANCELED, next_attempt_at=None)
        .returning(webhook_delivery.c.id)
    ).all()
    return len(canceled)


def purge_expired(
    session: Session,
    now: datetime,
    *,
    retention: timedelta = WEBHOOK_RETENTION,
    limit: int = 100,
) -> int:
    """Apaga entregas vencidas e endpoints soft-deleted vencidos sem entregas restantes."""
    cutoff = now - retention
    chosen_deliveries = skip_locked_batch(
        select(webhook_delivery.c.id)
        .where(webhook_delivery.c.created_at <= cutoff)
        .order_by(webhook_delivery.c.created_at, webhook_delivery.c.id),
        limit,
        name="chosen_deliveries",
    )
    deleted_deliveries = session.execute(
        delete(webhook_delivery)
        .where(webhook_delivery.c.id.in_(select(chosen_deliveries.c.id)))
        .returning(webhook_delivery.c.id)
    ).all()

    has_deliveries = exists().where(webhook_delivery.c.endpoint_id == webhook_endpoint.c.id)
    chosen_endpoints = skip_locked_batch(
        select(webhook_endpoint.c.id)
        .where(
            webhook_endpoint.c.deleted_at.is_not(None),
            webhook_endpoint.c.deleted_at <= cutoff,
            ~has_deliveries,
        )
        .order_by(webhook_endpoint.c.deleted_at, webhook_endpoint.c.id),
        limit,
        name="chosen_endpoints",
    )
    deleted_endpoints = session.execute(
        delete(webhook_endpoint)
        .where(webhook_endpoint.c.id.in_(select(chosen_endpoints.c.id)))
        .returning(webhook_endpoint.c.id)
    ).all()
    return len(deleted_deliveries) + len(deleted_endpoints)


def purge_owner_batch(session: Session, owner_id: UUID, *, limit: int = 100) -> int:
    """Apaga entregas e depois endpoints da conta em exclusão; respeita FKs `RESTRICT`."""
    chosen_deliveries = skip_locked_batch(
        select(webhook_delivery.c.id)
        .where(webhook_delivery.c.owner_id == owner_id)
        .order_by(webhook_delivery.c.created_at, webhook_delivery.c.id),
        limit,
        name="chosen_deliveries",
    )
    deleted_deliveries = session.execute(
        delete(webhook_delivery)
        .where(webhook_delivery.c.id.in_(select(chosen_deliveries.c.id)))
        .returning(webhook_delivery.c.id)
    ).all()

    remaining_budget = limit - len(deleted_deliveries)
    if remaining_budget <= 0:
        return len(deleted_deliveries)

    has_deliveries = exists().where(webhook_delivery.c.endpoint_id == webhook_endpoint.c.id)
    chosen_endpoints = skip_locked_batch(
        select(webhook_endpoint.c.id)
        .where(webhook_endpoint.c.owner_id == owner_id, ~has_deliveries)
        .order_by(webhook_endpoint.c.created_at, webhook_endpoint.c.id),
        remaining_budget,
        name="chosen_endpoints",
    )
    deleted_endpoints = session.execute(
        delete(webhook_endpoint)
        .where(webhook_endpoint.c.id.in_(select(chosen_endpoints.c.id)))
        .returning(webhook_endpoint.c.id)
    ).all()
    return len(deleted_deliveries) + len(deleted_endpoints)


def count_delivery_backlog(session: Session, now: datetime) -> tuple[int, int]:
    """Conta entregas `pending` e atrasadas (`next_attempt_at <= now - WEBHOOK_OVERDUE_AFTER`)."""
    cutoff = now - WEBHOOK_OVERDUE_AFTER
    pending, overdue = session.execute(
        select(
            func.count(),
            func.count().filter(webhook_delivery.c.next_attempt_at <= cutoff),
        )
        .select_from(webhook_delivery)
        .where(webhook_delivery.c.status == WebhookDeliveryStatus.PENDING)
    ).one()
    return int(pending), int(overdue)


def owner_has_webhooks(session: Session, owner_id: UUID) -> bool:
    """Verdadeiro se a conta ainda possui entregas ou endpoints de webhook no banco."""
    has_delivery: bool = session.execute(
        select(exists().where(webhook_delivery.c.owner_id == owner_id))
    ).scalar_one()
    if has_delivery:
        return True
    has_endpoint: bool = session.execute(
        select(exists().where(webhook_endpoint.c.owner_id == owner_id))
    ).scalar_one()
    return has_endpoint


def _lock_active_account(session: Session, owner_id: UUID) -> None:
    account = session.execute(
        select(app_user.c.id)
        .where(
            app_user.c.id == owner_id,
            app_user.c.status == ACTIVE_STATUS,
            app_user.c.deletion_requested_at.is_(None),
        )
        .with_for_update(key_share=True)
    ).first()
    if account is None:
        raise UnknownAccountError(f"conta {owner_id} não existe ou não está ativa")


def _normalize_events(events: Iterable[WebhookEvent]) -> tuple[WebhookEvent, ...]:
    normalized = tuple(sorted({WebhookEvent(event) for event in events}, key=lambda e: e.value))
    if not normalized:
        raise ValueError("informe pelo menos um evento de webhook")
    return normalized


def _encode_events(events: tuple[WebhookEvent, ...]) -> str:
    return json.dumps([event.value for event in events], separators=(",", ":"))


def _decode_events(raw: str) -> tuple[WebhookEvent, ...]:
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        return ()
    return tuple(WebhookEvent(item) for item in parsed)


def _canonical_json(payload: Mapping[str, object]) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def _isoformat_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _latest_deliveries(
    session: Session, endpoint_ids: list[UUID]
) -> dict[UUID, WebhookDeliverySummary]:
    if not endpoint_ids:
        return {}
    ranked = (
        select(
            webhook_delivery.c.endpoint_id,
            *_DELIVERY_COLUMNS,
            func.row_number()
            .over(
                partition_by=webhook_delivery.c.endpoint_id,
                order_by=(webhook_delivery.c.created_at.desc(), webhook_delivery.c.id.desc()),
            )
            .label("rn"),
        )
        .where(webhook_delivery.c.endpoint_id.in_(endpoint_ids))
        .subquery()
    )
    rows = session.execute(select(ranked).where(ranked.c.rn == 1)).all()
    return {row.endpoint_id: _delivery_summary(row) for row in rows}


def _delivery_summary(row: Any) -> WebhookDeliverySummary:
    return WebhookDeliverySummary(
        id=row.id,
        event_type=row.event_type,
        status=row.status,
        attempt_count=row.attempt_count,
        http_status=row.last_http_status,
        error_code=row.last_error_code,
        latency_ms=row.last_latency_ms,
        run_id=row.run_id,
        created_at=row.created_at,
        delivered_at=row.delivered_at,
    )


def _run_counts(
    session: Session,
    run_id: UUID,
    summary: Mapping[str, object] | None,
    stored_summary: object,
) -> tuple[int, int]:
    source = (
        summary
        if summary is not None
        else (stored_summary if isinstance(stored_summary, Mapping) else None)
    )
    output_count = _extract_non_negative_int(source.get("outputs")) if source is not None else None
    if output_count is None:
        output_count = session.execute(
            select(func.count()).select_from(run_output).where(run_output.c.run_id == run_id)
        ).scalar_one()
    rejected_count = (
        _extract_non_negative_int(source.get("rejected")) if source is not None else None
    )
    return output_count, rejected_count if rejected_count is not None else 0


def _extract_non_negative_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None
