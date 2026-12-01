"""Associa o índice e instala FK/CHECK NOT VALID, sem reparar valores.

Cauda incremental503, após histórico aplicado; IDs locais dependem da base final.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0035"
down_revision: str | Sequence[str] | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ATTEMPT_FK = "stored_object_attempt_id_fkey"
_PAIR_CHECK = "stored_object_attempt_generation_check"


def upgrade() -> None:
    # lock-ok: USING INDEX só grava no catálogo; ACCESS EXCLUSIVE de um instante em attempt
    op.execute(
        "ALTER TABLE attempt ADD CONSTRAINT attempt_id_generation_key "
        "UNIQUE USING INDEX attempt_id_generation_key"
    )
    # SHARE ROW EXCLUSIVE breve em stored_object e attempt, sob o lock_timeout do ADR 057.
    # lock-ok: FK NOT VALID só grava no catálogo, sem varrer stored_object
    op.create_foreign_key(
        op.f(_ATTEMPT_FK),
        "stored_object",
        "attempt",
        ["attempt_id", "generation"],
        ["id", "generation"],
        ondelete="SET NULL",
        postgresql_not_valid=True,
    )
    # ACCESS EXCLUSIVE de um instante em stored_object, sob o lock_timeout do ADR 057.
    # lock-ok: CHECK NOT VALID só grava no catálogo, sem varrer stored_object
    op.create_check_constraint(
        op.f(_PAIR_CHECK),
        "stored_object",
        "(attempt_id IS NULL) = (generation IS NULL)",
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    # Retomável depois de falha na reconstrução concorrente: nenhuma linha é alterada.
    op.execute(
        "ALTER TABLE stored_object DROP CONSTRAINT IF EXISTS stored_object_attempt_generation_check"
    )
    op.execute("ALTER TABLE stored_object DROP CONSTRAINT IF EXISTS stored_object_attempt_id_fkey")
    op.execute("ALTER TABLE attempt DROP CONSTRAINT IF EXISTS attempt_id_generation_key")
    # DROP UNIQUE remove o índice de0034. Recriá-lo restaura o snapshot anterior a0035.
    # O bloco comita os DROP antes do CREATE: não há promessa de atomicidade no downgrade.
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS attempt_id_generation_key")
        op.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY attempt_id_generation_key ON attempt (id, generation)"
        )
