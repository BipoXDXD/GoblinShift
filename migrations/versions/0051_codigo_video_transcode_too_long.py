"""Inclui `VIDEO_TRANSCODE_TOO_LONG` na CHECK de `run_input.error_code` (ADR 078).

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-07 11:00:00.000000

Expand/contract (docs/GoblinShiftPlan.md, 3.8): o Media Mill v3 acrescenta o código de rejeição
por item `VIDEO_TRANSCODE_TOO_LONG` (`processing/recipe.py`, `ItemRejectionCode`). A troca da CHECK
alarga a lista de 10 para 11 códigos; o código anterior continua escrevendo só os 10 anteriores, que
seguem aceitos em caso de rollback.

A constraint entra `NOT VALID` (ADR 057; mesmo padrão da 0043): altera só o catálogo, sem varrer
`run_input` sob `ACCESS EXCLUSIVE`. A validação fica na 0052, sob `SHARE UPDATE EXCLUSIVE`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0051"
down_revision: str | Sequence[str] | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_ITEM_REJECTION_CODES = (
    "error_code IN ('UNSUPPORTED_FORMAT', 'UNSUPPORTED_BIT_DEPTH', 'UNSUPPORTED_COLOR_PROFILE', "
    "'IMAGE_TOO_LARGE', 'CSV_STRUCTURE_INVALID', 'FIELD_LIMIT_EXCEEDED', 'MEDIA_TOO_LARGE', "
    "'AUDIO_LIMIT_EXCEEDED', 'AUDIO_STREAM_NOT_FOUND', 'TRIM_OUT_OF_RANGE')"
)
_NEW_ITEM_REJECTION_CODES = (
    "error_code IN ('UNSUPPORTED_FORMAT', 'UNSUPPORTED_BIT_DEPTH', 'UNSUPPORTED_COLOR_PROFILE', "
    "'IMAGE_TOO_LARGE', 'CSV_STRUCTURE_INVALID', 'FIELD_LIMIT_EXCEEDED', 'MEDIA_TOO_LARGE', "
    "'AUDIO_LIMIT_EXCEEDED', 'AUDIO_STREAM_NOT_FOUND', 'TRIM_OUT_OF_RANGE', "
    "'VIDEO_TRANSCODE_TOO_LONG')"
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
