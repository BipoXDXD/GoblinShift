"""Última etapa da purga de uma conta com exclusão pedida (docs/GoblinShiftPlan.md, 1.8; Frente C).

Roda depois que `files` e `runs` apagaram tudo o que é da conta: remove chaves, sessões, o pool
de capacidade (`capacity.purge_owner`) e a própria `app_user`. A auditoria fica (ADR 026).

Também a retenção do que a identidade acumula: estado de login vencido, sessões encerradas há
mais de 7 dias, chaves de API revogadas ou vencidas há mais de 30 dias e eventos de auditoria com
mais de 90 dias, sempre em lotes, e as contagens do atraso e do tamanho da auditoria.
"""

from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, Table, delete, func, select, text, update
from sqlalchemy.orm import Session

from goblinshift import capacity
from goblinshift.identity.accounts import KEY_RETENTION, request_account_deletion
from goblinshift.identity.audit import AuditActor, AuditEventType, AuditOutcome
from goblinshift.identity.audit import record as record_audit_event
from goblinshift.identity.tables import api_key, app_user, audit_event, login_state, web_session
from goblinshift.platform.sql import skip_locked_batch

# Prazo da purga é 24 h (1.8); o alerta da fatia 8 dispara antes, com margem para agir.
DELETION_OVERDUE_AFTER = timedelta(hours=20)
WEB_SESSION_RETENTION = timedelta(days=7)
AUDIT_RETENTION = timedelta(days=90)
PENDING_RETENTION: Final = timedelta(days=90)
# Folga da retenção da auditoria antes do alerta: a manutenção roda a cada 30 s, então um dia de
# atraso só acontece se a entrada passar do que o laço apaga no prazo de cada ciclo.
AUDIT_OVERDUE_AFTER = AUDIT_RETENTION + timedelta(days=1)


class AccountNotMarkedForDeletionError(Exception):
    """Purga pedida para conta sem `DELETE /me`: defeito de quem chamou, nunca se apaga."""


def purge_owner(session: Session, owner_id: UUID) -> None:
    """Apaga chaves, sessões, capacidade e a conta; conta que já não existe é sucesso.

    A FK RESTRICT de `run`, `stored_object` e `transfer_slot` impede apagar a conta antes da
    purga de `runs` e `files`: a ordem errada falha em vez de deixar dado sem dono.
    """
    account = session.execute(
        select(app_user.c.deletion_requested_at).where(app_user.c.id == owner_id).with_for_update()
    ).first()
    if account is None:
        return
    if account.deletion_requested_at is None:
        raise AccountNotMarkedForDeletionError(f"conta {owner_id} não pediu exclusão")
    session.execute(delete(api_key).where(api_key.c.owner_id == owner_id))
    session.execute(delete(web_session).where(web_session.c.user_id == owner_id))
    capacity.purge_owner(session, owner_id)
    session.execute(delete(app_user).where(app_user.c.id == owner_id))


def claim_accounts_for_purge(session: Session, limit: int) -> list[UUID]:
    """Escolhe até `limit` contas com exclusão pedida e marca a tentativa em cada uma.

    Primeiro as nunca tentadas, das mais antigas para as mais novas; depois as tentadas há mais
    tempo. A marca é gravada antes da purga e numa transação própria: a conta que falha sempre,
    ou que espera uma Run não terminal, vai para o fim da fila mesmo quando a purga lança (#442).
    `SKIP LOCKED` só evita que duas manutenções escolham a mesma conta no mesmo instante: a
    escolha commita antes da purga, e outra réplica pode pegar a conta em seguida. Purgar o mesmo
    dono duas vezes é seguro, porque os lotes são `DELETE` e `purge_owner` aceita a conta que já
    sumiu.
    """
    chosen = skip_locked_batch(
        select(app_user.c.id)
        .where(app_user.c.deletion_requested_at.is_not(None))
        .order_by(
            app_user.c.purge_attempted_at.asc().nulls_first(),
            app_user.c.deletion_requested_at,
            app_user.c.id,
        ),
        limit,
    )
    claimed = session.execute(
        update(app_user)
        .where(app_user.c.id.in_(select(chosen.c.id)))
        .values(purge_attempted_at=func.now())
        .returning(app_user.c.id, app_user.c.deletion_requested_at)
    ).all()
    # `RETURNING` não garante ordem: dentro do lote, as mais antigas primeiro.
    return [row.id for row in sorted(claimed, key=lambda row: (row.deletion_requested_at, row.id))]


def count_overdue_deletions(session: Session, now: datetime) -> int:
    """Contas com exclusão pedida há `DELETION_OVERDUE_AFTER` ou mais (métrica para o alerta)."""
    count: int = session.execute(
        select(func.count())
        .select_from(app_user)
        .where(app_user.c.deletion_requested_at <= now - DELETION_OVERDUE_AFTER)
    ).scalar_one()
    return count


def delete_expired_login_states(session: Session, now: datetime, limit: int) -> int:
    return _delete_batch(
        session, login_state, login_state.c.key, login_state.c.expires_at <= now, limit
    )


def delete_ended_web_sessions(session: Session, now: datetime, limit: int) -> int:
    """Sessões cujo fim (revogação, inatividade ou teto, o primeiro) passou há mais de 7 dias."""
    ended_at = func.least(
        web_session.c.revoked_at, web_session.c.idle_expires_at, web_session.c.absolute_expires_at
    )
    return _delete_batch(
        session, web_session, web_session.c.id, ended_at < now - WEB_SESSION_RETENTION, limit
    )


def delete_inactive_api_keys(session: Session, now: datetime, limit: int) -> int:
    """Chaves cujo fim (revogação ou vencimento, o primeiro) passou há mais de `KEY_RETENTION`.

    A ativa nunca entra: sem revogação, o fim é o vencimento, que ainda está no futuro.
    """
    ended_at = func.least(api_key.c.revoked_at, api_key.c.expires_at)
    return _delete_batch(session, api_key, api_key.c.id, ended_at < now - KEY_RETENTION, limit)


def delete_old_audit_events(session: Session, now: datetime, limit: int) -> int:
    """Apaga até `limit` eventos além da retenção, sem travar as linhas antes.

    O papel da manutenção não tem UPDATE no `audit_event` (ADR 055), e `FOR UPDATE` exige UPDATE.
    Sem a trava não há o que pular: ninguém altera um evento, e duas manutenções simultâneas só
    disputam o mesmo `DELETE`, que a segunda encontra já feito. A CTE fica materializada para o
    teto do lote valer, como em `skip_locked_batch`.
    """
    expired = audit_event.c.occurred_at < now - AUDIT_RETENTION
    chosen = select(audit_event.c.id).where(expired).limit(limit).cte("chosen")
    chosen = chosen.prefix_with("MATERIALIZED")
    deleted = session.execute(
        delete(audit_event)
        .where(audit_event.c.id.in_(select(chosen.c.id)))
        .returning(audit_event.c.id)
    )
    return len(deleted.all())


def count_overdue_audit_events(session: Session, now: datetime) -> int:
    """Eventos com mais de `AUDIT_OVERDUE_AFTER` (métrica para o alerta), pelo índice da data."""
    count: int = session.execute(
        select(func.count())
        .select_from(audit_event)
        .where(audit_event.c.occurred_at < now - AUDIT_OVERDUE_AFTER)
    ).scalar_one()
    return count


def estimate_audit_events(session: Session) -> int:
    """Tamanho estimado do `audit_event` pelas estatísticas do `pg_class`, sem varrer a tabela.

    Antes do primeiro ANALYZE o PostgreSQL guarda -1 ("desconhecido"), que vira 0.
    """
    reltuples: float = session.execute(
        select(text("reltuples"))
        .select_from(text("pg_class"))
        .where(text("oid = CAST(:table AS regclass)"))
        .params(table=audit_event.fullname)
    ).scalar_one()
    return max(round(reltuples), 0)


def _delete_batch(
    session: Session,
    table: Table,
    key: ColumnElement[object],
    condition: ColumnElement[bool],
    limit: int,
) -> int:
    """Apaga até `limit` linhas que atendem `condition`, pulando as travadas por outra transação."""
    chosen = skip_locked_batch(select(key).where(condition), limit)
    deleted = session.execute(delete(table).where(key.in_(select(chosen.c[0]))).returning(key))
    return len(deleted.all())


def request_deletion_of_stale_pending(session: Session, now: datetime, limit: int) -> int:
    """Pede a exclusão automática das contas pendentes sem aprovação há `PENDING_RETENTION`."""
    owner_ids = list(
        session.execute(
            select(app_user.c.id)
            .where(
                app_user.c.awaiting_approval.is_(True),
                app_user.c.status == "blocked",
                app_user.c.deletion_requested_at.is_(None),
                app_user.c.created_at <= now - PENDING_RETENTION,
            )
            .order_by(app_user.c.created_at, app_user.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    for owner_id in owner_ids:
        request_account_deletion(session, owner_id, now)
        record_audit_event(
            session,
            event=AuditEventType.ACCOUNT_DELETION_REQUESTED,
            user_id=owner_id,
            ip=None,
            outcome=AuditOutcome.SUCCESS,
            now=now,
            actor=AuditActor.SYSTEM,
        )
    return len(owner_ids)
