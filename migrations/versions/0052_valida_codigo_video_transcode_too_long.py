"""Valida a CHECK `run_input_error_code_check` criada `NOT VALID` na 0051 (ADR 078).

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-07 11:00:00.000000

Expand/contract (docs/GoblinShiftPlan.md, 3.8): `VALIDATE CONSTRAINT` roda numa transação própria
sob `SHARE UPDATE EXCLUSIVE`, sem bloquear leitura nem escrita da API (ADR 057; mesmo padrão da
0044).

O downgrade volta a constraint ao estado `NOT VALID` da 0051, sem alterar dados.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0052"
down_revision: str | Sequence[str] | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_ITEM_REJECTION_CODES = (
    "error_code IN ('UNSUPPORTED_FORMAT', 'UNSUPPORTED_BIT_DEPTH', 'UNSUPPORTED_COLOR_PROFILE', "
    "'IMAGE_TOO_LARGE', 'CSV_STRUCTURE_INVALID', 'FIELD_LIMIT_EXCEEDED', 'MEDIA_TOO_LARGE', "
    "'AUDIO_LIMIT_EXCEEDED', 'AUDIO_STREAM_NOT_FOUND', 'TRIM_OUT_OF_RANGE', "
    "'VIDEO_TRANSCODE_TOO_LONG')"
)


def upgrade() -> None:
    # lock-ok: VALIDATE toma SHARE UPDATE EXCLUSIVE, que não bloqueia leitura nem escrita
    op.execute("ALTER TABLE run_input VALIDATE CONSTRAINT run_input_error_code_check")


def downgrade() -> None:
    op.drop_constraint(op.f("run_input_error_code_check"), "run_input", type_="check")
    op.create_check_constraint(
        op.f("run_input_error_code_check"),
        "run_input",
        _NEW_ITEM_REJECTION_CODES,
        postgresql_not_valid=True,
    )
