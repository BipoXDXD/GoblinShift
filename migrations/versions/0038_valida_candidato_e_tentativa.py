"""Valida o par candidato/tentativa sem UPDATE; legado inválido interrompe o upgrade.

Cauda incremental503, após histórico aplicado; IDs locais dependem da base final.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0038"
down_revision: str | Sequence[str] | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ATTEMPT_FK = "stored_object_attempt_id_fkey"
_PAIR_CHECK = "stored_object_attempt_generation_check"


def upgrade() -> None:
    # Na FK, também ROW SHARE em attempt, que tampouco bloqueia escrita.
    # lock-ok: VALIDATE toma SHARE UPDATE EXCLUSIVE, que não bloqueia leitura nem escrita
    op.execute("ALTER TABLE stored_object VALIDATE CONSTRAINT stored_object_attempt_id_fkey")
    # lock-ok: VALIDATE toma SHARE UPDATE EXCLUSIVE, que não bloqueia leitura nem escrita
    op.execute(
        "ALTER TABLE stored_object VALIDATE CONSTRAINT stored_object_attempt_generation_check"
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_PAIR_CHECK), "stored_object", type_="check")
    op.create_check_constraint(
        op.f(_PAIR_CHECK),
        "stored_object",
        "(attempt_id IS NULL) = (generation IS NULL)",
        postgresql_not_valid=True,
    )
    op.drop_constraint(op.f(_ATTEMPT_FK), "stored_object", type_="foreignkey")
    op.create_foreign_key(
        op.f(_ATTEMPT_FK),
        "stored_object",
        "attempt",
        ["attempt_id", "generation"],
        ["id", "generation"],
        ondelete="SET NULL",
        postgresql_not_valid=True,
    )
