"""Testes do enfileiramento atômico de webhooks nas transições terminais da Run."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.files.storage import FileStorage
from goblinshift.identity import request_account_deletion
from goblinshift.platform.db import unit_of_work
from goblinshift.runs.cancellation import cancel_run
from goblinshift.runs.lifecycle import MIN_RETRY_JITTER, Status
from goblinshift.runs.maintenance import Maintenance, MaintenanceConfig
from goblinshift.runs.tables import run
from goblinshift.runs.worker.claim import claim_next
from goblinshift.runs.worker.coordinator import Coordinator
from goblinshift.webhooks.store import (
    WebhookDeliveryStatus,
    WebhookEvent,
    create_endpoint,
    on_run_terminal,
    soft_delete_endpoint,
    update_endpoint,
)
from goblinshift.webhooks.tables import webhook_delivery
from tests.runs.worker_support import (
    LEASE,
    VALID,
    coordinator_config,
    create_user,
    expire_lease,
    local_runner,
    make_eligible_now,
    queue_run,
)

pytestmark = pytest.mark.integration

KEY = hashlib.sha256(b"chave-mestra-run-enqueue").digest()
NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def _deliveries_for(
    factory: sessionmaker[Session], owner_id: uuid.UUID
) -> list[tuple[uuid.UUID, str, str]]:
    with factory() as session:
        rows = session.execute(
            select(
                webhook_delivery.c.endpoint_id,
                webhook_delivery.c.event_type,
                webhook_delivery.c.payload_json,
            )
            .where(webhook_delivery.c.owner_id == owner_id)
            .order_by(webhook_delivery.c.created_at, webhook_delivery.c.id)
        ).all()
    return [(row.endpoint_id, row.event_type, row.payload_json) for row in rows]


def test_publicacao_enfileira_run_succeeded_so_para_endpoints_ativos_e_inscritos(
    factory: sessionmaker[Session], storage: FileStorage, work_root: Path
) -> None:
    owner = create_user(factory)
    with unit_of_work(factory) as session:
        ep_match = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/match",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
        ).endpoint.id
        ep_paused = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/paused",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
        ).endpoint.id
        update_endpoint(session, owner_id=owner, webhook_id=ep_paused, enabled=False, now=NOW)
        ep_deleted = create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/deleted",
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=KEY,
            now=NOW,
        ).endpoint.id
        soft_delete_endpoint(session, owner, ep_deleted, NOW)
        create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/failed-only",
            events=[WebhookEvent.RUN_FAILED],
            encryption_key=KEY,
            now=NOW,
        )

    run_id = queue_run(factory, storage, owner, (("segredo-do-arquivo.csv", VALID),))
    claimed = claim_next(factory, storage, LEASE, on_terminal=on_run_terminal)
    assert claimed is not None
    # Claim não é terminal: nada enfileirado ainda
    assert _deliveries_for(factory, owner) == []

    applied = Coordinator(
        factory,
        storage,
        local_runner(work_root),
        coordinator_config(),
        on_terminal=on_run_terminal,
    ).run(claimed)
    assert applied is not None
    assert applied.state.status is Status.SUCCEEDED

    deliveries = _deliveries_for(factory, owner)
    assert len(deliveries) == 1
    ep_id, event_type, raw_payload = deliveries[0]
    assert ep_id == ep_match
    assert event_type == WebhookEvent.RUN_SUCCEEDED
    assert "segredo-do-arquivo" not in raw_payload

    payload = json.loads(raw_payload)
    assert payload["event_type"] == "run.succeeded"
    assert payload["data"] == {
        "run_id": str(run_id),
        "recipe_id": "csv-janitor",
        "recipe_version": 1,
        "status": "succeeded",
        "output_count": 1,
        "rejected_count": 0,
    }


def test_cancelamento_na_fila_e_expiracao_enfileiram_canceled_e_failed(
    factory: sessionmaker[Session], storage: FileStorage, work_root: Path
) -> None:
    owner = create_user(factory)
    with unit_of_work(factory) as session:
        create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/all",
            events=[WebhookEvent.RUN_CANCELED, WebhookEvent.RUN_FAILED],
            encryption_key=KEY,
            now=NOW,
        )

    run_cancel_id = queue_run(factory, storage, owner)
    result = cancel_run(factory, storage, owner, run_cancel_id, on_terminal=on_run_terminal)
    assert result.status is Status.CANCELED
    # Repetir cancelamento em Run já terminal não duplica entrega
    cancel_run(factory, storage, owner, run_cancel_id, on_terminal=on_run_terminal)

    run_expired_id = queue_run(factory, storage, owner)
    with unit_of_work(factory) as session:
        session.execute(
            update(run)
            .where(run.c.id == run_expired_id)
            .values(queue_expires_at=func.now() - timedelta(seconds=1))
        )
    janitor = Maintenance(
        factory,
        storage,
        local_runner(work_root),
        MaintenanceConfig(stop_grace=timedelta(seconds=2), jitter=lambda: MIN_RETRY_JITTER),
        on_terminal=on_run_terminal,
    )
    janitor.run_cycle()

    deliveries = _deliveries_for(factory, owner)
    assert [event for _, event, _ in deliveries] == [
        WebhookEvent.RUN_CANCELED,
        WebhookEvent.RUN_FAILED,
    ]
    assert json.loads(deliveries[0][2])["data"]["run_id"] == str(run_cancel_id)
    assert json.loads(deliveries[1][2])["data"]["run_id"] == str(run_expired_id)


def test_infra_poison_no_claim_enfileira_run_failed_e_conta_em_exclusao_pula(
    factory: sessionmaker[Session], storage: FileStorage, work_root: Path
) -> None:
    owner_ok = create_user(factory, "ana")
    owner_del = create_user(factory, "bia")
    for owner in (owner_ok, owner_del):
        with unit_of_work(factory) as session:
            create_endpoint(
                session,
                owner_id=owner,
                url="https://hooks.example.com/events",
                events=[WebhookEvent.RUN_FAILED, WebhookEvent.RUN_CANCELED],
                encryption_key=KEY,
                now=NOW,
            )

    run_poison = queue_run(factory, storage, owner_ok)
    janitor = Maintenance(
        factory,
        storage,
        local_runner(work_root),
        MaintenanceConfig(stop_grace=timedelta(seconds=2), jitter=lambda: MIN_RETRY_JITTER),
        on_terminal=on_run_terminal,
    )
    for _ in range(4):
        claim_next(factory, storage, LEASE, on_terminal=on_run_terminal)
        expire_lease(factory, run_poison)
        janitor.run_cycle()
        make_eligible_now(factory, run_poison)

    assert claim_next(factory, storage, LEASE, on_terminal=on_run_terminal) is None
    deliveries = _deliveries_for(factory, owner_ok)
    assert [event for _, event, _ in deliveries] == [WebhookEvent.RUN_FAILED]

    # Conta com exclusão pedida não enfileira webhook ao cancelar a Run
    run_del = queue_run(factory, storage, owner_del)
    with unit_of_work(factory) as session:
        request_account_deletion(session, owner_del, NOW)
    cancel_run(factory, storage, owner_del, run_del, on_terminal=on_run_terminal)
    assert _deliveries_for(factory, owner_del) == []


def test_rollback_da_transacao_terminal_desfaz_outbox(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory)
    with unit_of_work(factory) as session:
        create_endpoint(
            session,
            owner_id=owner,
            url="https://hooks.example.com/atomic",
            events=[WebhookEvent.RUN_CANCELED],
            encryption_key=KEY,
            now=NOW,
        )
    run_id = queue_run(factory, storage, owner)

    def failing_after_enqueue(
        session: Session, loaded: object, new_state: object, summary: object
    ) -> None:
        on_run_terminal(session, loaded, new_state, summary)  # type: ignore[arg-type]
        raise RuntimeError("falha simulada na mesma transação")

    with pytest.raises(RuntimeError, match="falha simulada"):
        cancel_run(factory, storage, owner, run_id, on_terminal=failing_after_enqueue)

    with factory() as session:
        status = session.execute(select(run.c.status).where(run.c.id == run_id)).scalar_one()
        count = session.execute(
            select(func.count())
            .select_from(webhook_delivery)
            .where(
                webhook_delivery.c.owner_id == owner,
                webhook_delivery.c.status == WebhookDeliveryStatus.PENDING,
            )
        ).scalar_one()
    assert status == Status.QUEUED
    assert count == 0
