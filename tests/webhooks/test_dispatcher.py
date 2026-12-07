"""Testes do WebhookDispatcher, backoff, telemetria, budget e integração com manutenção."""

import hashlib
import io
import json
import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import httpx2
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.entrypoints import maintenance as maintenance_entrypoint
from goblinshift.entrypoints.api.app import create_app
from goblinshift.entrypoints.api.dependencies import current_time
from goblinshift.entrypoints.maintenance import AccountJobs, serve
from goblinshift.entrypoints.shutdown import ShutdownFlag
from goblinshift.identity import request_account_deletion
from goblinshift.identity.tables import app_user
from goblinshift.platform.db import unit_of_work
from goblinshift.platform.settings import Settings
from goblinshift.platform.telemetry import (
    FORBIDDEN_SPAN_FIELDS,
    LOGGED_FIELDS,
    WIDE_EVENT_FIELDS,
    ServiceRole,
    WideEventKind,
)
from goblinshift.runs.maintenance import Maintenance
from goblinshift.webhooks.crypto import sign_payload
from goblinshift.webhooks.dispatcher import WebhookDispatcher
from goblinshift.webhooks.ssrf import (
    SsrfBlockedError,
    WebhookDeliveryResponse,
    WebhookUrlError,
)
from goblinshift.webhooks.store import (
    MAX_DELIVERY_ATTEMPTS,
    RETRY_BACKOFFS,
    WebhookDeliveryStatus,
    WebhookEvent,
    create_endpoint,
    enqueue_test_delivery,
    update_endpoint,
)
from goblinshift.webhooks.tables import webhook_delivery, webhook_endpoint
from tests.api.session_support import open_session, session_headers
from tests.identity.support import new_user, prepare_database
from tests.runs.maintenance_support import keep_run

pytestmark = pytest.mark.integration

KEY_CURRENT = hashlib.sha256(b"chave-atual-dispatcher").digest()
KEY_PREVIOUS = hashlib.sha256(b"chave-anterior-dispatcher").digest()
NOW = datetime(2026, 12, 6, 14, 0, tzinfo=UTC)


def _create_ep_and_delivery(
    factory: sessionmaker[Session],
    owner_id: uuid.UUID,
    *,
    key: bytes = KEY_CURRENT,
    url: str = "https://hooks.example.com/events",
    now: datetime = NOW,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    with unit_of_work(factory) as session:
        created = create_endpoint(
            session,
            owner_id=owner_id,
            url=url,
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=key,
            now=now,
        )
        delivery = enqueue_test_delivery(
            session, owner_id=owner_id, webhook_id=created.endpoint.id, now=now
        )
    return created.endpoint.id, delivery.id, created.signing_secret


def test_dispatcher_entrega_2xx_assina_hmac_e_suporta_rotacao_de_chave(
    factory: sessionmaker[Session],
    listen: Callable[[logging.Logger], io.StringIO],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = new_user(factory)
    _, delivery_id, secret = _create_ep_and_delivery(factory, owner, key=KEY_PREVIOUS)

    sent: list[tuple[str, bytes, dict[str, str]]] = []

    def fake_sender(
        url: str, body: bytes, headers: dict[str, str], **_kwargs: object
    ) -> WebhookDeliveryResponse:
        sent.append((url, body, dict(headers)))
        return WebhookDeliveryResponse(status_code=204, latency_ms=17)

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    dispatcher_logger = logging.getLogger("goblinshift.webhooks.dispatcher")
    monkeypatch.setattr(dispatcher_logger, "level", logging.INFO)
    stream = listen(dispatcher_logger)

    current_time = NOW + timedelta(seconds=1)
    dispatcher = WebhookDispatcher(
        factory,
        (KEY_CURRENT, KEY_PREVIOUS),
        sender=fake_sender,
        tracer=provider.get_tracer("test"),
        clock=lambda: current_time,
    )
    try:
        stats = dispatcher.dispatch_due()
    finally:
        provider.shutdown()

    assert stats.claimed == 1
    assert stats.delivered == 1
    assert stats.failed == 0
    assert stats.retried == 0
    assert stats.canceled == 0

    assert len(sent) == 1
    url, body, headers = sent[0]
    assert url == "https://hooks.example.com/events"
    assert headers["Content-Type"] == "application/json"
    assert headers["X-GoblinShift-Delivery"] == str(delivery_id)
    assert headers["X-GoblinShift-Event"] == "webhook.test"
    ts = int(headers["X-GoblinShift-Timestamp"])
    assert ts == int(current_time.timestamp())
    assert headers["X-GoblinShift-Signature"] == sign_payload(secret, ts, body)

    with factory() as session:
        row = session.execute(
            select(
                webhook_delivery.c.status,
                webhook_delivery.c.attempt_count,
                webhook_delivery.c.last_http_status,
                webhook_delivery.c.last_error_code,
                webhook_delivery.c.last_latency_ms,
                webhook_delivery.c.delivered_at,
                webhook_delivery.c.next_attempt_at,
            ).where(webhook_delivery.c.id == delivery_id)
        ).one()
    assert row.status == WebhookDeliveryStatus.DELIVERED
    assert row.attempt_count == 1
    assert row.last_http_status == 204
    assert row.last_error_code is None
    assert row.last_latency_ms == 17
    assert row.delivered_at == current_time
    assert row.next_attempt_at is None

    # Telemetria: span e log sem segredos nem owner_id, só allowlist
    [span] = [s for s in exporter.get_finished_spans() if s.name == "webhook.delivery"]
    attrs = dict(span.attributes or {})
    assert set(attrs) <= WIDE_EVENT_FIELDS
    assert set(attrs).isdisjoint(FORBIDDEN_SPAN_FIELDS)
    assert attrs["main"] is True
    assert attrs["event.kind"] == WideEventKind.WEBHOOK_DELIVERY.value
    assert attrs["service.role"] == ServiceRole.MAINTENANCE.value
    assert attrs["webhook.outcome"] == "delivered"
    assert attrs["webhook.http_status"] == 204
    assert attrs["webhook.attempt"] == 1
    assert attrs["webhook.duration_ms"] == 17
    assert "hooks.example.com" not in str(attrs)

    log_output = stream.getvalue()
    assert secret not in log_output
    assert str(owner) not in log_output
    [log_line] = log_output.splitlines()
    log_entry = json.loads(log_line)
    assert log_entry["webhook.outcome"] == "delivered"
    assert "dropped_fields" not in log_entry
    for field_name in (
        "webhook.event_type",
        "webhook.outcome",
        "webhook.attempt",
        "webhook.duration_ms",
    ):
        assert field_name in LOGGED_FIELDS


def test_dispatcher_cancela_exclusao_pausado_deletado_e_pula_travados(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    owner_del = new_user(factory)
    owner_ok = new_user(factory)

    _, d_deleting, _ = _create_ep_and_delivery(factory, owner_del)
    ep_paused, d_paused, _ = _create_ep_and_delivery(factory, owner_ok)
    _, d_locked, _ = _create_ep_and_delivery(factory, owner_ok)
    _, d_due, _ = _create_ep_and_delivery(factory, owner_ok)

    with unit_of_work(factory) as session:
        request_account_deletion(session, owner_del, NOW)
        update_endpoint(session, owner_id=owner_ok, webhook_id=ep_paused, enabled=False, now=NOW)
        # Entrega futura não deve ser pega
        session.execute(
            update(webhook_delivery)
            .where(webhook_delivery.c.id == d_due)
            .values(next_attempt_at=NOW + timedelta(minutes=5))
        )
        # Outro endpoint com entrega devida agora
        created_active = create_endpoint(
            session,
            owner_id=owner_ok,
            url="https://hooks.example.com/active-now",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY_CURRENT,
            now=NOW,
        )
        d_active = enqueue_test_delivery(
            session, owner_id=owner_ok, webhook_id=created_active.endpoint.id, now=NOW
        ).id

    calls: list[str] = []

    def fake_sender(url: str, *_args: object, **_kwargs: object) -> WebhookDeliveryResponse:
        calls.append(url)
        return WebhookDeliveryResponse(status_code=200, latency_ms=5)

    dispatcher = WebhookDispatcher(
        factory, (KEY_CURRENT,), sender=fake_sender, clock=lambda: NOW + timedelta(seconds=1)
    )

    with engine.connect() as locker:
        locker.execute(
            select(webhook_delivery.c.id).where(webhook_delivery.c.id == d_locked).with_for_update()
        )
        stats = dispatcher.dispatch_due()
        locker.rollback()

    assert stats.canceled == 2
    assert stats.delivered == 1
    assert calls == ["https://hooks.example.com/active-now"]

    with factory() as session:
        statuses = dict(
            session.execute(
                select(webhook_delivery.c.id, webhook_delivery.c.status).where(
                    webhook_delivery.c.id.in_([d_deleting, d_paused, d_locked, d_due, d_active])
                )
            ).all()
        )
    assert statuses[d_deleting] == WebhookDeliveryStatus.CANCELED
    assert statuses[d_paused] == WebhookDeliveryStatus.CANCELED
    assert statuses[d_locked] == WebhookDeliveryStatus.PENDING
    assert statuses[d_due] == WebhookDeliveryStatus.PENDING
    assert statuses[d_active] == WebhookDeliveryStatus.DELIVERED


@pytest.mark.parametrize(
    ("outcome_fn", "expected_code", "expected_http"),
    [
        (lambda: WebhookDeliveryResponse(status_code=404, latency_ms=12), "http_404", 404),
        (lambda: WebhookDeliveryResponse(status_code=410, latency_ms=9), "http_410", 410),
        (
            lambda: WebhookDeliveryResponse(
                status_code=302, latency_ms=6, error_code="redirect_blocked"
            ),
            "redirect_blocked",
            302,
        ),
        (
            lambda: (_ for _ in ()).throw(WebhookUrlError("CANARY_RAW_URL_ERR")),
            "invalid_webhook_url",
            None,
        ),
        (
            lambda: (_ for _ in ()).throw(SsrfBlockedError("CANARY_RAW_SSRF_ERR")),
            "ssrf_blocked",
            None,
        ),
    ],
    ids=["http-404", "http-410", "redirect-302", "url-error", "ssrf-blocked"],
)
def test_dispatcher_falha_permanente_imediata_sem_vazar_excecao_crua(
    factory: sessionmaker[Session],
    listen: Callable[[logging.Logger], io.StringIO],
    outcome_fn: Callable[[], WebhookDeliveryResponse],
    expected_code: str,
    expected_http: int | None,
) -> None:
    owner = new_user(factory)
    _, delivery_id, _ = _create_ep_and_delivery(factory, owner)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    stream = listen(logging.getLogger("goblinshift.webhooks.dispatcher"))

    dispatcher = WebhookDispatcher(
        factory,
        (KEY_CURRENT,),
        sender=lambda *_a, **_kw: outcome_fn(),
        tracer=provider.get_tracer("test"),
        clock=lambda: NOW,
    )
    try:
        stats = dispatcher.dispatch_due()
    finally:
        provider.shutdown()

    assert stats.failed == 1
    assert stats.retried == 0
    with factory() as session:
        row = session.execute(
            select(
                webhook_delivery.c.status,
                webhook_delivery.c.attempt_count,
                webhook_delivery.c.last_error_code,
                webhook_delivery.c.last_http_status,
                webhook_delivery.c.next_attempt_at,
            ).where(webhook_delivery.c.id == delivery_id)
        ).one()
    assert row.status == WebhookDeliveryStatus.FAILED
    assert row.attempt_count == 1
    assert row.last_error_code == expected_code
    assert row.last_http_status == expected_http
    assert row.next_attempt_at is None
    assert "CANARY_RAW" not in stream.getvalue()
    [span] = exporter.get_finished_spans()
    span_attrs = dict(span.attributes or {})
    assert span_attrs["main"] is True
    assert span_attrs["event.kind"] == WideEventKind.WEBHOOK_DELIVERY.value
    assert span_attrs["service.role"] == ServiceRole.MAINTENANCE.value
    assert "CANARY_RAW" not in str(span_attrs)
    assert "hooks.example.com" not in str(span_attrs)


def test_dispatcher_chave_invalida_falha_sem_retentativa(factory: sessionmaker[Session]) -> None:
    owner = new_user(factory)
    _, delivery_id, _ = _create_ep_and_delivery(factory, owner, key=KEY_PREVIOUS)
    called = 0

    def sender(*_a: object, **_kw: object) -> WebhookDeliveryResponse:
        nonlocal called
        called += 1
        return WebhookDeliveryResponse(status_code=200, latency_ms=1)

    stats = WebhookDispatcher(
        factory, (KEY_CURRENT,), sender=sender, clock=lambda: NOW
    ).dispatch_due()

    assert called == 0
    assert stats.failed == 1
    with factory() as session:
        row = session.execute(
            select(webhook_delivery.c.status, webhook_delivery.c.last_error_code).where(
                webhook_delivery.c.id == delivery_id
            )
        ).one()
    assert (row.status, row.last_error_code) == (
        WebhookDeliveryStatus.FAILED,
        "secret_decrypt_failed",
    )


def test_dispatcher_retries_backoff_e_falha_na_quinta_tentativa(
    factory: sessionmaker[Session],
) -> None:
    owner = new_user(factory)
    _, delivery_id, _ = _create_ep_and_delivery(factory, owner)

    responses: list[Callable[[], WebhookDeliveryResponse]] = [
        lambda: WebhookDeliveryResponse(status_code=503, latency_ms=20),
        lambda: WebhookDeliveryResponse(status_code=429, latency_ms=15),
        lambda: WebhookDeliveryResponse(status_code=408, latency_ms=10),
        lambda: (_ for _ in ()).throw(httpx2.ReadTimeout("timed out")),
        lambda: (_ for _ in ()).throw(httpx2.ConnectError("connection reset")),
    ]
    attempt_idx = 0
    current_clock = NOW

    def sender(*_a: object, **_kw: object) -> WebhookDeliveryResponse:
        nonlocal attempt_idx
        fn = responses[attempt_idx]
        attempt_idx += 1
        return fn()

    dispatcher = WebhookDispatcher(
        factory, (KEY_CURRENT,), sender=sender, clock=lambda: current_clock
    )

    for idx, expected_backoff in enumerate(RETRY_BACKOFFS, start=1):
        stats = dispatcher.dispatch_due()
        assert stats.retried == 1
        assert stats.failed == 0
        with factory() as session:
            row = session.execute(
                select(
                    webhook_delivery.c.status,
                    webhook_delivery.c.attempt_count,
                    webhook_delivery.c.next_attempt_at,
                ).where(webhook_delivery.c.id == delivery_id)
            ).one()
        assert row.status == WebhookDeliveryStatus.PENDING
        assert row.attempt_count == idx
        assert row.next_attempt_at == current_clock + expected_backoff
        # Antes do backoff vencer, não dispara
        current_clock = row.next_attempt_at - timedelta(seconds=1)
        assert dispatcher.dispatch_due().claimed == 0
        current_clock = row.next_attempt_at

    # Quinta tentativa esgota MAX_DELIVERY_ATTEMPTS -> failed
    final_stats = dispatcher.dispatch_due()
    assert final_stats.failed == 1
    assert final_stats.retried == 0
    with factory() as session:
        final_row = session.execute(
            select(
                webhook_delivery.c.status,
                webhook_delivery.c.attempt_count,
                webhook_delivery.c.last_error_code,
                webhook_delivery.c.next_attempt_at,
            ).where(webhook_delivery.c.id == delivery_id)
        ).one()
    assert final_row.status == WebhookDeliveryStatus.FAILED
    assert final_row.attempt_count == MAX_DELIVERY_ATTEMPTS
    assert final_row.last_error_code == "network_error"
    assert final_row.next_attempt_at is None


def test_dispatcher_respeita_batch_size_e_orcamento_do_tick(
    factory: sessionmaker[Session],
) -> None:
    owner = new_user(factory)
    with unit_of_work(factory) as session:
        ep_id = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/batch",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY_CURRENT,
            now=NOW,
        ).endpoint.id
        delivery_ids = [
            enqueue_test_delivery(
                session,
                owner_id=owner,
                webhook_id=ep_id,
                now=NOW - timedelta(milliseconds=20 - i),
            ).id
            for i in range(12)
        ]

    ticks = [0.0]

    def fake_sender(*_a: object, **_kw: object) -> WebhookDeliveryResponse:
        # Cada envio consome 5 s no relógio simulado; com budget=12 s, paramos após 3 envios
        ticks[0] += 5.0
        return WebhookDeliveryResponse(status_code=200, latency_ms=10)

    dispatcher = WebhookDispatcher(
        factory,
        (KEY_CURRENT,),
        sender=fake_sender,
        clock=lambda: NOW,
        monotonic=lambda: ticks[0],
        batch_size=10,
        tick_budget_s=12.0,
    )
    stats = dispatcher.dispatch_due()

    assert stats.claimed == 10
    assert stats.delivered == 3
    with factory() as session:
        pending_due = session.execute(
            select(webhook_delivery.c.id, webhook_delivery.c.next_attempt_at).where(
                webhook_delivery.c.id.in_(delivery_ids),
                webhook_delivery.c.status == WebhookDeliveryStatus.PENDING,
            )
        ).all()
    assert len(pending_due) == 9
    # As 7 reivindicadas e não enviadas voltam para `next_attempt_at <= NOW`
    assert all(row.next_attempt_at <= NOW for row in pending_due)


def test_account_jobs_purga_webhooks_da_conta_e_expirados(
    factory: sessionmaker[Session],
) -> None:
    owner = new_user(factory)
    other = new_user(factory)
    _create_ep_and_delivery(factory, owner, now=NOW)
    ep_other, d_other, _ = _create_ep_and_delivery(factory, other, now=NOW - timedelta(days=35))

    with unit_of_work(factory) as session:
        request_account_deletion(session, owner, NOW)
        # Soft-delete ep_other há 35 dias para ser coletado pelo passo de retenção
        session.execute(
            update(webhook_endpoint)
            .where(webhook_endpoint.c.id == ep_other)
            .values(deleted_at=NOW - timedelta(days=35), enabled=False)
        )

    jobs = AccountJobs(factory, cancel_active_run=keep_run, clock=lambda: NOW)
    counts = jobs.run_cycle()

    assert counts["accounts_purged"] == 1
    assert counts["accounts_purge_failed"] == 0
    assert counts["webhooks_expired_removed"] == 2
    with factory() as session:
        assert (
            session.execute(select(app_user.c.id).where(app_user.c.id == owner)).one_or_none()
            is None
        )
        assert (
            session.execute(
                select(webhook_delivery.c.id).where(webhook_delivery.c.id == d_other)
            ).one_or_none()
            is None
        )


def test_maintenance_serve_despacha_em_subciclos_entre_voltas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutdown = ShutdownFlag()
    dispatches = 0
    now_s = [0.0]

    class FakeDispatcher:
        def dispatch_due(self, **_kwargs: object) -> object:
            nonlocal dispatches
            dispatches += 1
            return None

    def fake_wait(timeout_s: float) -> bool:
        now_s[0] += timeout_s
        if dispatches >= 3:
            shutdown.request()
        return shutdown.is_set()

    monkeypatch.setattr(shutdown, "wait", fake_wait)
    monkeypatch.setattr(time, "monotonic", lambda: now_s[0])
    monkeypatch.setattr(Maintenance, "run_cycle", lambda *_a, **_kw: {})
    monkeypatch.setattr(AccountJobs, "run_cycle", lambda *_a, **_kw: {})
    monkeypatch.setattr(
        maintenance_entrypoint,
        "_build_webhook_dispatcher",
        lambda *_a, **_kw: FakeDispatcher(),
    )

    serve(
        Settings(
            environment="test",
            db_port=1,
            storage_root=tmp_path / "storage",
            maintenance_interval_s=10.0,
            webhook_dispatch_interval_s=2.0,
        ),
        Mock(),
        shutdown,
    )

    assert dispatches == 3


def test_delete_me_cancela_entregas_pendentes_na_transacao(
    db_settings: Settings, tmp_path: Path
) -> None:
    app = create_app(db_settings.model_copy(update={"storage_root": tmp_path / "storage"}))
    prepare_database(db_settings, app.state.engine)
    app_factory: sessionmaker[Session] = app.state.session_factory
    app.dependency_overrides[current_time] = lambda: NOW
    owner = new_user(app_factory)
    _, delivery_id, _ = _create_ep_and_delivery(app_factory, owner)
    headers = session_headers(app, open_session(app, owner, now=NOW))

    with TestClient(app) as client:
        response = client.delete("/api/v1/me", headers=headers)
        assert response.status_code == 202
        with app_factory() as session:
            status = session.execute(
                select(webhook_delivery.c.status).where(webhook_delivery.c.id == delivery_id)
            ).scalar_one()
    assert status == WebhookDeliveryStatus.CANCELED
