"""Cria tabelas de webhooks e expande CHECK de `audit_event` (ADR 057 e ADR 076).

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-06
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049"
down_revision: str | Sequence[str] | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TYPE_CHECK = "audit_event_event_type_check"
_TYPES_0033 = (
    "'LOGIN_SUCCEEDED', 'LOGIN_FAILED', 'LOGOUT', 'LOGOUT_ALL', 'KEY_ISSUED', 'KEY_REVOKED', "
    "'REAUTH_REQUIRED', 'CSRF_FAILED', 'ACCESS_DENIED', 'ACCOUNT_DELETION_REQUESTED', "
    "'ACCOUNT_BLOCKED', 'ACCOUNT_UNBLOCKED', 'TERMS_ACCEPTED', 'ACCOUNT_LIMITS_CHANGED', "
    "'ACCOUNT_CREATED', 'ACCOUNT_LOOKED_UP', 'ACCOUNT_APPROVED'"
)
_NEW_WEBHOOK_TYPES = "'WEBHOOK_CREATED', 'WEBHOOK_SECRET_ROTATED', 'WEBHOOK_DELETED'"
_TYPES_0049 = f"{_TYPES_0033}, {_NEW_WEBHOOK_TYPES}"


def upgrade() -> None:
    # lock-ok: tabela nova e vazia; apenas registra FK em app_user
    op.create_table(
        "webhook_endpoint",
        sa.Column("id", sa.Uuid(), nullable=False, server_default=sa.func.uuidv7()),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("events", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("secret_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("secret_prefix", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "char_length(url) BETWEEN 10 AND 512",
            name=op.f("webhook_endpoint_url_check"),
        ),
        sa.CheckConstraint(
            "octet_length(secret_nonce) = 12",
            name=op.f("webhook_endpoint_secret_nonce_check"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["app_user.id"],
            name=op.f("webhook_endpoint_owner_id_fkey"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("webhook_endpoint_pkey")),
    )
    # lock-ok: índice em tabela nova e vazia
    op.create_index(
        "webhook_endpoint_owner_id_idempotency_key_idx",
        "webhook_endpoint",
        ["owner_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    # lock-ok: índice em tabela nova e vazia
    op.create_index(
        "webhook_endpoint_owner_id_idx",
        "webhook_endpoint",
        ["owner_id"],
        unique=False,
    )
    # lock-ok: índice em tabela nova e vazia
    op.create_index(
        "webhook_endpoint_owner_active_idx",
        "webhook_endpoint",
        ["owner_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # lock-ok: tabela nova e vazia; apenas registra FKs em webhook_endpoint, app_user e run
    op.create_table(
        "webhook_delivery",
        sa.Column("id", sa.Uuid(), nullable=False, server_default=sa.func.uuidv7()),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("last_latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'failed', 'canceled')",
            name=op.f("webhook_delivery_status_check"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND attempt_count <= 5",
            name=op.f("webhook_delivery_attempt_count_check"),
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["webhook_endpoint.id"],
            name=op.f("webhook_delivery_endpoint_id_fkey"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["app_user.id"],
            name=op.f("webhook_delivery_owner_id_fkey"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["run.id"],
            name=op.f("webhook_delivery_run_id_fkey"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("webhook_delivery_pkey")),
    )
    # lock-ok: índice em tabela nova e vazia
    op.create_index(
        "webhook_delivery_endpoint_created_idx",
        "webhook_delivery",
        ["endpoint_id", "created_at"],
        unique=False,
    )
    # lock-ok: índice em tabela nova e vazia
    op.create_index(
        "webhook_delivery_owner_id_idx",
        "webhook_delivery",
        ["owner_id"],
        unique=False,
    )
    # lock-ok: índice em tabela nova e vazia
    op.create_index(
        "webhook_delivery_run_id_idx",
        "webhook_delivery",
        ["run_id"],
        unique=False,
        postgresql_where=sa.text("run_id IS NOT NULL"),
    )
    # lock-ok: índice em tabela nova e vazia
    op.create_index(
        "webhook_delivery_pending_due_idx",
        "webhook_delivery",
        ["next_attempt_at", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )

    # lock-ok: DROP CHECK altera só o catálogo; a CHECK alargada volta na mesma transação
    op.drop_constraint(op.f(_TYPE_CHECK), "audit_event", type_="check")
    # lock-ok: CHECK NOT VALID altera o catálogo sem varrer `audit_event`
    op.create_check_constraint(
        op.f(_TYPE_CHECK),
        "audit_event",
        f"event_type IN ({_TYPES_0049})",
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    if os.environ.get("GS_ALLOW_LOSSY_DOWNGRADE") != "1":
        op.execute(
            "DO $$ BEGIN IF EXISTS (SELECT FROM webhook_delivery) "
            "OR EXISTS (SELECT FROM webhook_endpoint) THEN "
            "RAISE EXCEPTION 'o downgrade da 0049 apagaria webhooks e entregas; "
            "GS_ALLOW_LOSSY_DOWNGRADE=1 aceita a perda'; END IF; END $$"
        )
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT FROM audit_event WHERE event_type IN "
            f"({_NEW_WEBHOOK_TYPES})) THEN "
            "RAISE EXCEPTION 'o downgrade da 0049 apagaria eventos de auditoria de webhook; "
            "GS_ALLOW_LOSSY_DOWNGRADE=1 aceita a perda'; END IF; END $$"
        )
    # _NEW_WEBHOOK_TYPES é constante do módulo, sem entrada externa.
    op.execute(f"DELETE FROM audit_event WHERE event_type IN ({_NEW_WEBHOOK_TYPES})")  # noqa: S608
    op.drop_constraint(op.f(_TYPE_CHECK), "audit_event", type_="check")
    op.create_check_constraint(
        op.f(_TYPE_CHECK),
        "audit_event",
        f"event_type IN ({_TYPES_0033})",
    )
    op.drop_index("webhook_delivery_pending_due_idx", table_name="webhook_delivery")
    op.drop_index("webhook_delivery_run_id_idx", table_name="webhook_delivery")
    op.drop_index("webhook_delivery_owner_id_idx", table_name="webhook_delivery")
    op.drop_index("webhook_delivery_endpoint_created_idx", table_name="webhook_delivery")
    op.drop_table("webhook_delivery")
    op.drop_index("webhook_endpoint_owner_active_idx", table_name="webhook_endpoint")
    op.drop_index("webhook_endpoint_owner_id_idx", table_name="webhook_endpoint")
    op.drop_index("webhook_endpoint_owner_id_idempotency_key_idx", table_name="webhook_endpoint")
    op.drop_table("webhook_endpoint")
