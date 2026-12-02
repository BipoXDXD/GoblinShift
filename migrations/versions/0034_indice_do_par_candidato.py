"""Índice próprio para o par candidato/tentativa, separado do schema (ADR057).

Cauda incremental503, após histórico aplicado; IDs locais dependem da base final.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0034"
down_revision: str | Sequence[str] | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        # lock-ok: limpa somente o índice próprio de uma tentativa parcial (ADR057)
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS attempt_id_generation_key")
        op.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY attempt_id_generation_key ON attempt (id, generation)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS attempt_id_generation_key")
