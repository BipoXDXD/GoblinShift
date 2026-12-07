"""Testes do store de endpoints e outbox de webhooks contra PostgreSQL real."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, event, func, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.identity import UnknownAccountError, request_account_deletion
from goblinshift.platform.db import unit_of_work
from goblinshift.webhooks.crypto import SECRET_PREFIX_LEN, decrypt_secret
from goblinshift.webhooks.store import (
    MAX_ACTIVE_ENDPOINTS,
    MAX_STORED_ENDPOINTS,
    TEST_EVENT,
    WEBHOOK_OVERDUE_AFTER,
    WEBHOOK_RETENTION,
    ActiveWebhookLimitError,
    StoredWebhookLimitError,
    WebhookAlreadyCreatedError,
    WebhookDeliveryStatus,
    WebhookDisabledError,
    WebhookEvent,
    WebhookNotFoundError,
    WebhookUpdateEmptyError,
    cancel_pending_for_owner,
    count_delivery_backlog,
    create_endpoint,
    enqueue_test_delivery,
    list_deliveries,
    list_endpoints,
    owner_has_webhooks,
    purge_expired,
    purge_owner_batch,
    rotate_endpoint_secret,
    soft_delete_endpoint,
    update_endpoint,
)
from goblinshift.webhooks.tables import webhook_delivery, webhook_endpoint
from tests.identity.support import new_user

pytestmark = pytest.mark.integration

KEY = hashlib.sha256(b"chave-mestra-webhooks-teste").digest()
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def test_create_endpoint_deduplica_ordena_cifra_e_isola_por_conta(
    factory: sessionmaker[Session],
) -> None:
    owner = new_user(factory)
    other = new_user(factory)

    with unit_of_work(factory) as session:
        created = create_endpoint(
            session,
            owner_id=owner,
            url="HTTPS://Hooks.Example.COM:443/v1/hook",
            events=[
                WebhookEvent.RUN_SUCCEEDED,
                WebhookEvent.RUN_CANCELED,
                WebhookEvent.RUN_SUCCEEDED,
            ],
            encryption_key=KEY,
            now=NOW,
        )

    assert created.signing_secret.startswith("whsec_")
    assert created.endpoint.secret_prefix == created.signing_secret[:SECRET_PREFIX_LEN]
    assert created.endpoint.url == "https://hooks.example.com/v1/hook"
    assert created.endpoint.events == (WebhookEvent.RUN_CANCELED, WebhookEvent.RUN_SUCCEEDED)
    assert created.endpoint.enabled is True
    assert created.endpoint.last_delivery is None

    with factory() as session:
        row = session.execute(
            select(
                webhook_endpoint.c.secret_ciphertext,
                webhook_endpoint.c.secret_nonce,
            ).where(webhook_endpoint.c.id == created.endpoint.id)
        ).one()
        assert (
            decrypt_secret(
                row.secret_ciphertext,
                row.secret_nonce,
                [KEY],
                owner_id=owner,
                endpoint_id=created.endpoint.id,
            )
            == created.signing_secret
        )
        assert list_endpoints(session, other) == []


def test_create_endpoint_rejeita_conta_bloqueada_ou_em_exclusao(
    factory: sessionmaker[Session],
) -> None:
    blocked = new_user(factory, blocked=True)
    deleting = new_user(factory)
    with unit_of_work(factory) as session:
        request_account_deletion(session, deleting, NOW)

    for account_id in (blocked, deleting, uuid.uuid4()):
        with (
            pytest.raises(UnknownAccountError),
            unit_of_work(factory) as session,
        ):
            create_endpoint(
                session,
                owner_id=account_id,
                url="https://hooks.example.com/blocked",
                events=[WebhookEvent.RUN_SUCCEEDED],
                encryption_key=KEY,
                now=NOW,
            )


def test_create_endpoint_idempotencia_e_limites_ativo_e_guardado(
    factory: sessionmaker[Session],
) -> None:
    owner = new_user(factory)
    idem = "idem-webhook-12345678"

    with unit_of_work(factory) as session:
        first = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/1",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
            idem_key=idem,
        )

    with (
        pytest.raises(WebhookAlreadyCreatedError) as exc_info,
        unit_of_work(factory) as session,
    ):
        create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/1",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
            idem_key=idem,
        )
    assert exc_info.value.endpoint_id == first.endpoint.id

    # Preenche até MAX_ACTIVE_ENDPOINTS (5)
    created_ids = [first.endpoint.id]
    with unit_of_work(factory) as session:
        for index in range(2, MAX_ACTIVE_ENDPOINTS + 1):
            created = create_endpoint(
                session,
                owner_id=owner,
                url=f"https://hooks.example.com/{index}",
                events=[WebhookEvent.RUN_FAILED],
                encryption_key=KEY,
                now=NOW + timedelta(seconds=index),
            )
            created_ids.append(created.endpoint.id)

    with (
        pytest.raises(ActiveWebhookLimitError),
        unit_of_work(factory) as session,
    ):
        create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/overflow",
            events=[WebhookEvent.RUN_FAILED],
            encryption_key=KEY,
            now=NOW,
        )

    # Soft-delete libera vaga ativa, até atingir MAX_STORED_ENDPOINTS (20)
    with unit_of_work(factory) as session:
        assert soft_delete_endpoint(session, owner, created_ids[0], NOW) is True

    with unit_of_work(factory) as session:
        for index in range(MAX_ACTIVE_ENDPOINTS + 1, MAX_STORED_ENDPOINTS + 1):
            created = create_endpoint(
                session,
                owner_id=owner,
                url=f"https://hooks.example.com/stored-{index}",
                events=[WebhookEvent.RUN_CANCELED],
                encryption_key=KEY,
                now=NOW + timedelta(seconds=index),
            )
            assert soft_delete_endpoint(session, owner, created.endpoint.id, NOW) is True

    with (
        pytest.raises(StoredWebhookLimitError),
        unit_of_work(factory) as session,
    ):
        create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/stored-overflow",
            events=[WebhookEvent.RUN_CANCELED],
            encryption_key=KEY,
            now=NOW,
        )


def test_list_endpoints_sem_n_plus_1_e_ordem_mais_novo_primeiro(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    owner = new_user(factory)
    endpoints = []
    with unit_of_work(factory) as session:
        for idx in range(4):
            created = create_endpoint(
                session,
                owner_id=owner,
                url=f"https://hooks.example.com/ep-{idx}",
                events=[WebhookEvent.RUN_SUCCEEDED],
                encryption_key=KEY,
                now=NOW + timedelta(minutes=idx),
            )
            endpoints.append(created.endpoint)
            for d_idx in range(3):
                enqueue_test_delivery(
                    session,
                    owner_id=owner,
                    webhook_id=created.endpoint.id,
                    now=NOW + timedelta(minutes=idx, seconds=d_idx + 1),
                )

    queries = 0

    def count_queries(*_args: object) -> None:
        nonlocal queries
        queries += 1

    event.listen(engine, "before_cursor_execute", count_queries)
    try:
        with factory() as session:
            listed = list_endpoints(session, owner)
    finally:
        event.remove(engine, "before_cursor_execute", count_queries)

    assert queries == 2
    assert [ep.id for ep in listed] == [ep.id for ep in reversed(endpoints)]
    for idx, ep in enumerate(listed):
        assert ep.last_delivery is not None
        expected_created = NOW + timedelta(minutes=3 - idx, seconds=3)
        assert ep.last_delivery.created_at == expected_created


def test_update_rotate_test_delete_e_list_deliveries(
    factory: sessionmaker[Session],
) -> None:
    owner = new_user(factory)
    other = new_user(factory)
    with unit_of_work(factory) as session:
        created = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/main",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
        )
        ep_id = created.endpoint.id

    with (
        pytest.raises(WebhookUpdateEmptyError),
        unit_of_work(factory) as session,
    ):
        update_endpoint(session, owner_id=owner, webhook_id=ep_id, now=NOW)

    with (
        pytest.raises(WebhookNotFoundError),
        unit_of_work(factory) as session,
    ):
        update_endpoint(session, owner_id=other, webhook_id=ep_id, enabled=False, now=NOW)

    with unit_of_work(factory) as session:
        paused = update_endpoint(
            session,
            owner_id=owner,
            webhook_id=ep_id,
            enabled=False,
            events=[WebhookEvent.RUN_FAILED, WebhookEvent.RUN_CANCELED],
            now=NOW + timedelta(seconds=10),
        )
    assert paused.enabled is False
    assert paused.events == (WebhookEvent.RUN_CANCELED, WebhookEvent.RUN_FAILED)

    with (
        pytest.raises(WebhookDisabledError),
        unit_of_work(factory) as session,
    ):
        enqueue_test_delivery(session, owner_id=owner, webhook_id=ep_id, now=NOW)

    with unit_of_work(factory) as session:
        update_endpoint(session, owner_id=owner, webhook_id=ep_id, enabled=True, now=NOW)
        rotated = rotate_endpoint_secret(
            session, owner_id=owner, webhook_id=ep_id, encryption_key=KEY, now=NOW
        )
    assert rotated.id == ep_id
    assert rotated.signing_secret != created.signing_secret
    assert rotated.secret_prefix == rotated.signing_secret[:SECRET_PREFIX_LEN]

    with unit_of_work(factory) as session:
        delivery = enqueue_test_delivery(
            session, owner_id=owner, webhook_id=ep_id, now=NOW + timedelta(seconds=20)
        )
        assert delivery.event_type == TEST_EVENT
        assert delivery.status == WebhookDeliveryStatus.PENDING
        deliveries = list_deliveries(session, owner_id=owner, webhook_id=ep_id)
        assert [d.id for d in deliveries] == [delivery.id]

    with factory() as session:
        raw_payload = session.execute(
            select(webhook_delivery.c.payload_json).where(webhook_delivery.c.id == delivery.id)
        ).scalar_one()
        parsed = json.loads(raw_payload)
        assert parsed == {
            "event_id": str(delivery.id),
            "event_type": TEST_EVENT,
            "occurred_at": (NOW + timedelta(seconds=20)).isoformat(),
            "data": {"endpoint_id": str(ep_id), "ping": True},
        }

    with unit_of_work(factory) as session:
        assert soft_delete_endpoint(session, other, ep_id, NOW) is False
        assert soft_delete_endpoint(session, owner, ep_id, NOW + timedelta(seconds=30)) is True
        assert soft_delete_endpoint(session, owner, ep_id, NOW + timedelta(seconds=40)) is False

    with factory() as session:
        status = session.execute(
            select(webhook_delivery.c.status).where(webhook_delivery.c.id == delivery.id)
        ).scalar_one()
        assert status == WebhookDeliveryStatus.CANCELED
        assert list_endpoints(session, owner) == []

    for fn in (
        lambda s: rotate_endpoint_secret(
            s, owner_id=owner, webhook_id=ep_id, encryption_key=KEY, now=NOW
        ),
        lambda s: enqueue_test_delivery(s, owner_id=owner, webhook_id=ep_id, now=NOW),
        lambda s: list_deliveries(s, owner_id=owner, webhook_id=ep_id),
    ):
        with (
            pytest.raises(WebhookNotFoundError),
            unit_of_work(factory) as session,
        ):
            fn(session)


def test_cancel_pending_purge_expired_e_purge_owner_batch(
    factory: sessionmaker[Session],
) -> None:
    owner = new_user(factory)
    other = new_user(factory)

    with unit_of_work(factory) as session:
        ep_deleted = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/old",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW - timedelta(days=40),
        ).endpoint.id
        ep_active = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/active",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW - timedelta(days=40),
        ).endpoint.id
        ep_other = create_endpoint(
            session,
            owner_id=other,
            url="https://hooks.example.com/other",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
        ).endpoint.id

        old_d = enqueue_test_delivery(
            session, owner_id=owner, webhook_id=ep_deleted, now=NOW - timedelta(days=35)
        )
        enqueue_test_delivery(
            session, owner_id=owner, webhook_id=ep_deleted, now=NOW - timedelta(days=5)
        )
        active_pending = enqueue_test_delivery(
            session, owner_id=owner, webhook_id=ep_active, now=NOW
        )
        other_pending = enqueue_test_delivery(session, owner_id=other, webhook_id=ep_other, now=NOW)
        # Soft-delete ep_deleted há 35 dias, mas a entrega recente ainda está dentro da retenção
        assert soft_delete_endpoint(session, owner, ep_deleted, NOW - timedelta(days=35)) is True

    # `purge_expired` apaga old_d, mas preserva ep_deleted pela entrega recente
    with unit_of_work(factory) as session:
        removed = purge_expired(session, NOW, retention=WEBHOOK_RETENTION, limit=100)
    assert removed == 1

    with factory() as session:
        assert (
            session.execute(
                select(func.count())
                .select_from(webhook_delivery)
                .where(webhook_delivery.c.id == old_d.id)
            ).scalar_one()
            == 0
        )
        assert (
            session.execute(
                select(func.count())
                .select_from(webhook_endpoint)
                .where(webhook_endpoint.c.id == ep_deleted)
            ).scalar_one()
            == 1
        )

    # Avançando 30 dias após fresh_d, purge_expired remove fresh_d e ep_deleted, mantendo ep_active
    with unit_of_work(factory) as session:
        removed_later = purge_expired(
            session, NOW + timedelta(days=26), retention=WEBHOOK_RETENTION, limit=100
        )
    assert removed_later == 2
    with factory() as session:
        remaining_eps = list(
            session.execute(
                select(webhook_endpoint.c.id).where(webhook_endpoint.c.owner_id == owner)
            ).scalars()
        )
        assert remaining_eps == [ep_active]

    # cancel_pending_for_owner cancela só entregas pendentes do owner
    with unit_of_work(factory) as session:
        canceled = cancel_pending_for_owner(session, owner)
        assert canceled == 1
    with factory() as session:
        assert (
            session.execute(
                select(webhook_delivery.c.status).where(webhook_delivery.c.id == active_pending.id)
            ).scalar_one()
            == WebhookDeliveryStatus.CANCELED
        )
        assert (
            session.execute(
                select(webhook_delivery.c.status).where(webhook_delivery.c.id == other_pending.id)
            ).scalar_one()
            == WebhookDeliveryStatus.PENDING
        )

    # purge_owner_batch respeita limite e FKs RESTRICT, sem tocar outra conta
    with unit_of_work(factory) as session:
        # Insere mais uma entrega para testar lote parcial
        session.execute(
            insert(webhook_delivery).values(
                id=uuid.uuid7(),
                endpoint_id=ep_active,
                owner_id=owner,
                event_type=TEST_EVENT,
                payload_json="{}",
                status=WebhookDeliveryStatus.DELIVERED,
                attempt_count=1,
                created_at=NOW,
            )
        )
    with unit_of_work(factory) as session:
        assert purge_owner_batch(session, owner, limit=1) == 1
        assert owner_has_webhooks(session, owner) is True
    with unit_of_work(factory) as session:
        assert purge_owner_batch(session, owner, limit=10) == 2
        assert owner_has_webhooks(session, owner) is False
        assert owner_has_webhooks(session, other) is True


def test_count_delivery_backlog_conta_pendentes_e_atrasadas_acima_de_5_min(
    factory: sessionmaker[Session],
) -> None:
    assert timedelta(minutes=5) == WEBHOOK_OVERDUE_AFTER

    with factory() as session:
        assert count_delivery_backlog(session, NOW) == (0, 0)

    owner = new_user(factory)
    with unit_of_work(factory) as session:
        ep_id = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/backlog",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
        ).endpoint.id
        d_overdue_old = enqueue_test_delivery(session, owner_id=owner, webhook_id=ep_id, now=NOW).id
        d_overdue_exact = enqueue_test_delivery(
            session, owner_id=owner, webhook_id=ep_id, now=NOW
        ).id
        d_pending_recent = enqueue_test_delivery(
            session, owner_id=owner, webhook_id=ep_id, now=NOW
        ).id
        d_pending_future = enqueue_test_delivery(
            session, owner_id=owner, webhook_id=ep_id, now=NOW
        ).id
        d_delivered = enqueue_test_delivery(session, owner_id=owner, webhook_id=ep_id, now=NOW).id
        d_failed = enqueue_test_delivery(session, owner_id=owner, webhook_id=ep_id, now=NOW).id
        d_canceled = enqueue_test_delivery(session, owner_id=owner, webhook_id=ep_id, now=NOW).id

        session.execute(
            update(webhook_delivery)
            .where(webhook_delivery.c.id == d_overdue_old)
            .values(next_attempt_at=NOW - WEBHOOK_OVERDUE_AFTER - timedelta(seconds=1))
        )
        session.execute(
            update(webhook_delivery)
            .where(webhook_delivery.c.id == d_overdue_exact)
            .values(next_attempt_at=NOW - WEBHOOK_OVERDUE_AFTER)
        )
        session.execute(
            update(webhook_delivery)
            .where(webhook_delivery.c.id == d_pending_recent)
            .values(next_attempt_at=NOW - WEBHOOK_OVERDUE_AFTER + timedelta(seconds=1))
        )
        session.execute(
            update(webhook_delivery)
            .where(webhook_delivery.c.id == d_pending_future)
            .values(next_attempt_at=NOW + timedelta(minutes=10))
        )
        for delivery_id, status in (
            (d_delivered, WebhookDeliveryStatus.DELIVERED),
            (d_failed, WebhookDeliveryStatus.FAILED),
            (d_canceled, WebhookDeliveryStatus.CANCELED),
        ):
            session.execute(
                update(webhook_delivery)
                .where(webhook_delivery.c.id == delivery_id)
                .values(status=status, next_attempt_at=NOW - timedelta(hours=1))
            )

    with factory() as session:
        assert count_delivery_backlog(session, NOW) == (4, 2)
