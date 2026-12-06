"""Valida em transação própria as CHECKs alargadas na 0047 (ADR 057).

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0048"
down_revision: str | Sequence[str] | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_ROLES = "role IN ('output', 'report', 'manifest', 'package', 'preview', 'source_preview')"
_NEW_PREVIEW_SOURCE = "(role IN ('preview', 'source_preview')) = (source_artifact_id IS NOT NULL)"


def upgrade() -> None:
    # lock-ok: VALIDATE usa SHARE UPDATE EXCLUSIVE, compatível com leitura e escrita da API
    op.execute("ALTER TABLE artifact VALIDATE CONSTRAINT artifact_role_check")
    # lock-ok: VALIDATE usa SHARE UPDATE EXCLUSIVE, compatível com leitura e escrita da API
    op.execute("ALTER TABLE artifact VALIDATE CONSTRAINT artifact_preview_source_check")


def downgrade() -> None:
    op.drop_constraint(op.f("artifact_preview_source_check"), "artifact", type_="check")
    op.drop_constraint(op.f("artifact_role_check"), "artifact", type_="check")
    op.create_check_constraint(
        op.f("artifact_role_check"),
        "artifact",
        _NEW_ROLES,
        postgresql_not_valid=True,
    )
    op.create_check_constraint(
        op.f("artifact_preview_source_check"),
        "artifact",
        _NEW_PREVIEW_SOURCE,
        postgresql_not_valid=True,
    )
