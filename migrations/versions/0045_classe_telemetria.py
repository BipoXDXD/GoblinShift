"""Alarga as classes das duas janelas sem varredura sob ACCESS EXCLUSIVE (ADR 057).

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-04

Expand compatível: a réplica anterior continua escrevendo as três classes antigas.
Downgrade não apaga dados: uma linha telemetry faz a CHECK antiga recusar a transação.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0045"
down_revision: str | Sequence[str] | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_CLASSES = "request_class IN ('read', 'command', 'run_create')"
_NEW_CLASSES = "request_class IN ('read', 'command', 'run_create', 'telemetry')"


def upgrade() -> None:
    # lock-ok: DROP CHECK só altera catálogo; a CHECK alargada volta na mesma transação
    op.drop_constraint(op.f("channel_request_window_request_class_check"), "channel_request_window")
    # lock-ok: CHECK NOT VALID altera catálogo sem varrer as janelas existentes
    op.create_check_constraint(
        op.f("channel_request_window_request_class_check"),
        "channel_request_window",
        _NEW_CLASSES,
        postgresql_not_valid=True,
    )
    # lock-ok: DROP CHECK só altera catálogo; a CHECK alargada volta na mesma transação
    op.drop_constraint(op.f("request_window_request_class_check"), "request_window")
    # lock-ok: CHECK NOT VALID altera catálogo sem varrer as janelas existentes
    op.create_check_constraint(
        op.f("request_window_request_class_check"),
        "request_window",
        _NEW_CLASSES,
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    # lock-ok: DROP CHECK só altera catálogo e a restrição anterior volta na mesma transação
    op.drop_constraint(op.f("channel_request_window_request_class_check"), "channel_request_window")
    # lock-ok: downgrade valida tabela efêmera de janelas; telemetry aborta sem apagar linhas
    op.create_check_constraint(
        op.f("channel_request_window_request_class_check"), "channel_request_window", _OLD_CLASSES
    )
    # lock-ok: DROP CHECK só altera catálogo e a restrição anterior volta na mesma transação
    op.drop_constraint(op.f("request_window_request_class_check"), "request_window")
    # lock-ok: downgrade valida tabela efêmera de janelas; telemetry aborta sem apagar linhas
    op.create_check_constraint(
        op.f("request_window_request_class_check"), "request_window", _OLD_CLASSES
    )
