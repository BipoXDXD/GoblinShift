"""Valida em transação própria a CHECK de `audit_event` alargada na 0049 (ADR 057).

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0050"
down_revision: str | Sequence[str] | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TYPE_CHECK = "audit_event_event_type_check"
_TYPES_0049 = (
    "'LOGIN_SUCCEEDED', 'LOGIN_FAILED', 'LOGOUT', 'LOGOUT_ALL', 'KEY_ISSUED', 'KEY_REVOKED', "
    "'REAUTH_REQUIRED', 'CSRF_FAILED', 'ACCESS_DENIED', 'ACCOUNT_DELETION_REQUESTED', "
    "'ACCOUNT_BLOCKED', 'ACCOUNT_UNBLOCKED', 'TERMS_ACCEPTED', 'ACCOUNT_LIMITS_CHANGED', "
    "'ACCOUNT_CREATED', 'ACCOUNT_LOOKED_UP', 'ACCOUNT_APPROVED', "
    "'WEBHOOK_CREATED', 'WEBHOOK_SECRET_ROTATED', 'WEBHOOK_DELETED'"
)


def upgrade() -> None:
    # lock-ok: VALIDATE usa SHARE UPDATE EXCLUSIVE, compatível com leitura e escrita da API
    op.execute("ALTER TABLE audit_event VALIDATE CONSTRAINT audit_event_event_type_check")


def downgrade() -> None:
    op.drop_constraint(op.f(_TYPE_CHECK), "audit_event", type_="check")
    op.create_check_constraint(
        op.f(_TYPE_CHECK),
        "audit_event",
        f"event_type IN ({_TYPES_0049})",
        postgresql_not_valid=True,
    )
