"""Expande `artifact.role` para `source_preview` e permite reuso em `upload.object_id` (ADR 057).

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-06

Expand compatível:
- `artifact_role_check` e `artifact_preview_source_check` entram `NOT VALID` sem varrer a tabela.
- `upload_object_id_idx` (não-único) nasce antes de remover `upload_object_id_key`, mantendo a FK
  `(owner_id, object_id)` coberta em todo o processo. `upload` guarda apenas os uploads da janela
  de retenção (como nas migrações 0025 e 0026).

Downgrade não apaga dados: uma linha `source_preview` ou `object_id` repetido em `upload` faz o
PostgreSQL recusar recriar as constraints anteriores sem perda silenciosa.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0047"
down_revision: str | Sequence[str] | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_ROLES = "role IN ('output', 'report', 'manifest', 'package', 'preview')"
_NEW_ROLES = "role IN ('output', 'report', 'manifest', 'package', 'preview', 'source_preview')"
_OLD_PREVIEW_SOURCE = "(role = 'preview') = (source_artifact_id IS NOT NULL)"
_NEW_PREVIEW_SOURCE = "(role IN ('preview', 'source_preview')) = (source_artifact_id IS NOT NULL)"


def upgrade() -> None:
    # lock-ok: DROP CHECK altera só o catálogo; a CHECK alargada volta na mesma transação
    op.drop_constraint(op.f("artifact_preview_source_check"), "artifact", type_="check")
    # lock-ok: DROP CHECK altera só o catálogo; a CHECK alargada volta na mesma transação
    op.drop_constraint(op.f("artifact_role_check"), "artifact", type_="check")
    # lock-ok: CHECK NOT VALID altera o catálogo sem varrer `artifact`
    op.create_check_constraint(
        op.f("artifact_role_check"),
        "artifact",
        _NEW_ROLES,
        postgresql_not_valid=True,
    )
    # lock-ok: CHECK NOT VALID altera o catálogo sem varrer `artifact`
    op.create_check_constraint(
        op.f("artifact_preview_source_check"),
        "artifact",
        _NEW_PREVIEW_SOURCE,
        postgresql_not_valid=True,
    )
    # `upload` guarda só os uploads da retenção (como na 0025 e 0026); cria o índice não-único
    # antes de remover `upload_object_id_key` para manter a FK composta coberta.
    # lock-ok: upload guarda só a retenção; cria índice antes de dropar a UNIQUE da FK
    op.create_index("upload_object_id_idx", "upload", ["object_id"], unique=False)
    # lock-ok: DROP CONSTRAINT altera o catálogo; `upload_object_id_idx` já cobre a FK
    op.drop_constraint(op.f("upload_object_id_key"), "upload", type_="unique")


def downgrade() -> None:
    op.create_unique_constraint(op.f("upload_object_id_key"), "upload", ["object_id"])
    op.drop_index("upload_object_id_idx", table_name="upload")
    op.drop_constraint(op.f("artifact_preview_source_check"), "artifact", type_="check")
    op.drop_constraint(op.f("artifact_role_check"), "artifact", type_="check")
    op.create_check_constraint(op.f("artifact_role_check"), "artifact", _OLD_ROLES)
    op.create_check_constraint(
        op.f("artifact_preview_source_check"), "artifact", _OLD_PREVIEW_SOURCE
    )
