"""Valida em transação própria as CHECKs alargadas na 0045 (ADR 057).

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0046"
down_revision: str | Sequence[str] | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CLASSES = "request_class IN ('read', 'command', 'run_create', 'telemetry')"


def upgrade() -> None:
    # lock-ok: VALIDATE usa SHARE UPDATE EXCLUSIVE, compatível com leitura e escrita da API
    op.execute(
        "ALTER TABLE channel_request_window "
        "VALIDATE CONSTRAINT channel_request_window_request_class_check"
    )
    # lock-ok: VALIDATE usa SHARE UPDATE EXCLUSIVE, compatível com leitura e escrita da API
    op.execute("ALTER TABLE request_window VALIDATE CONSTRAINT request_window_request_class_check")


def downgrade() -> None:
    # lock-ok: DROP CHECK altera só catálogo; a CHECK NOT VALID volta na mesma transação
    op.drop_constraint(op.f("channel_request_window_request_class_check"), "channel_request_window")
    # lock-ok: CHECK NOT VALID restaura estado de 0045 sem varrer a tabela
    op.create_check_constraint(
        op.f("channel_request_window_request_class_check"),
        "channel_request_window",
        _CLASSES,
        postgresql_not_valid=True,
    )
    # lock-ok: DROP CHECK altera só catálogo; a CHECK NOT VALID volta na mesma transação
    op.drop_constraint(op.f("request_window_request_class_check"), "request_window")
    # lock-ok: CHECK NOT VALID restaura estado de 0045 sem varrer a tabela
    op.create_check_constraint(
        op.f("request_window_request_class_check"),
        "request_window",
        _CLASSES,
        postgresql_not_valid=True,
    )
