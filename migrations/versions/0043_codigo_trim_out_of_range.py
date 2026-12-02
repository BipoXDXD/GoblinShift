"""Inclui `TRIM_OUT_OF_RANGE` na CHECK de `run_input.error_code` (#564, #442).

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-02 20:20:00.000000

Lembrete (docs/GoblinShiftPlan.md, 3.8): expand/contract. O Media Mill v2 acrescenta o código
de rejeição por item `TRIM_OUT_OF_RANGE` (`processing/recipe.py`, `ItemRejectionCode`). A troca
da CHECK alarga a lista de 9 para 10 códigos: o código anterior continua escrevendo só os 9
anteriores, que seguem aceitos em caso de rollback.

A constraint entra `NOT VALID` (ADR 057; mesmo padrão da 0036): altera só o catálogo, sem
varrer `run_input` sob `ACCESS EXCLUSIVE`. A validação fica na 0044, sob `SHARE UPDATE EXCLUSIVE`.

O downgrade restaura a lista de 9 códigos já validada (como após a 0039): em banco com alguma
linha gravada com `TRIM_OUT_OF_RANGE`, o PostgreSQL recusa recriar a CHECK anterior sem perder
dado.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0043"
down_revision: str | Sequence[str] | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_ITEM_REJECTION_CODES = (
    "error_code IN ('UNSUPPORTED_FORMAT', 'UNSUPPORTED_BIT_DEPTH', 'UNSUPPORTED_COLOR_PROFILE', "
    "'IMAGE_TOO_LARGE', 'CSV_STRUCTURE_INVALID', 'FIELD_LIMIT_EXCEEDED', 'MEDIA_TOO_LARGE', "
    "'AUDIO_LIMIT_EXCEEDED', 'AUDIO_STREAM_NOT_FOUND')"
)
_NEW_ITEM_REJECTION_CODES = (
    "error_code IN ('UNSUPPORTED_FORMAT', 'UNSUPPORTED_BIT_DEPTH', 'UNSUPPORTED_COLOR_PROFILE', "
    "'IMAGE_TOO_LARGE', 'CSV_STRUCTURE_INVALID', 'FIELD_LIMIT_EXCEEDED', 'MEDIA_TOO_LARGE', "
    "'AUDIO_LIMIT_EXCEEDED', 'AUDIO_STREAM_NOT_FOUND', 'TRIM_OUT_OF_RANGE')"
)


def upgrade() -> None:
    # lock-ok: DROP CHECK só altera catálogo; a constraint volta logo abaixo como NOT VALID
    op.drop_constraint(op.f("run_input_error_code_check"), "run_input", type_="check")
    # lock-ok: CHECK NOT VALID só grava no catálogo, sem varrer run_input
    op.create_check_constraint(
        op.f("run_input_error_code_check"),
        "run_input",
        _NEW_ITEM_REJECTION_CODES,
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    op.drop_constraint(op.f("run_input_error_code_check"), "run_input", type_="check")
    op.create_check_constraint(
        op.f("run_input_error_code_check"),
        "run_input",
        _OLD_ITEM_REJECTION_CODES,
    )
