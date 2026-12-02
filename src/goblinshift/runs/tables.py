"""Tabelas de execuções (docs/GoblinShiftPlan.md, 3.3 a 3.5). A própria `run` é a fila."""

from collections.abc import Iterable
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from goblinshift.capacity.tables import BYTE_AMOUNT_CEILING
from goblinshift.files.tables import stored_object
from goblinshift.platform.db import metadata
from goblinshift.processing.recipe import ItemRejectionCode
from goblinshift.runs.lifecycle import ErrorCode

_ACTIVE = "status IN ('queued', 'running', 'stopping')"


def _sql_literal(value: str) -> str:
    """Literal SQL padrão: aspas simples do valor viram `''` (`O'Brien` → `'O''Brien'`)."""
    return "'" + value.replace("'", "''") + "'"


def _sql_in(column: str, values: Iterable[StrEnum]) -> str:
    """`<column> IN ('A', 'B', …)` na ordem do enum, para a CHECK de um catálogo fechado.

    A CHECK nasce do enum: um código novo muda o DDL do modelo, e o teste de drift do schema quebra
    até existir a migração que o acrescenta (as migrações congelam a lista como literal). Um
    apóstrofo no valor é escapado; sem isso o literal quebraria. Nos códigos atuais, sem aspas, o
    texto continua idêntico ao congelado nas migrações 0022 e 0023, e o PostgreSQL normaliza os
    dois do mesmo jeito em `pg_get_constraintdef`.
    """
    return f"{column} IN ({', '.join(_sql_literal(value) for value in values)})"


run = Table(
    "run",
    metadata,
    Column("id", Uuid, primary_key=True, server_default=func.uuidv7()),
    Column("owner_id", Uuid, ForeignKey("app_user.id", ondelete="RESTRICT"), nullable=False),
    Column("recipe_id", Text, nullable=False),
    Column("recipe_version", Integer, nullable=False),
    Column("executor_digest", Text, nullable=False),
    # Parâmetros com defaults aplicados e limites de 1.7, fixados na aceitação. Os parâmetros são
    # anulados 30 dias depois do término (1.7, "Retenção"; migração 0010).
    Column("parameters", JSONB),
    Column("limits", JSONB, nullable=False),
    Column("status", Text, nullable=False, server_default="queued"),
    Column("phase", Text),
    # Token de fencing: só muda no claim (3.4).
    Column("generation", Integer, nullable=False, server_default="0"),
    Column("claim_count", Integer, nullable=False, server_default="0"),
    Column("eligible_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("queue_expires_at", DateTime(timezone=True), nullable=False),
    Column("deadline_at", DateTime(timezone=True)),
    Column("cancel_requested_at", DateTime(timezone=True)),
    # Gravada na transição para `stopping` (migração 0032): a medição da Run presa conta dela.
    Column("stop_requested_at", DateTime(timezone=True)),
    # A primeira razão de parada persistida decide canceled/failed (3.5).
    Column("stop_reason", Text),
    Column("error_code", Text),
    Column("traceparent", Text),
    Column("summary", JSONB),
    # Preset de origem, só para o histórico: excluir o preset anula a coluna e não muda a Run.
    Column("preset_id", Uuid),
    # Revisão do preset cujos parâmetros a Run copiou; nula sem preset ou em Run anterior à 0033.
    # Fica mesmo se o preset for excluído: é a configuração usada, não um vínculo.
    Column("preset_revision", Integer),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    # Gravada por quem emitiu o `run.finished`; nula numa Run terminal, a manutenção reemite.
    Column("finished_reported_at", DateTime(timezone=True)),
    UniqueConstraint("owner_id", "id"),
    # FK composta com o dono: o banco impede apontar para preset de outra conta. Só `preset_id`
    # vira nulo na exclusão; `owner_id` continua (PostgreSQL 15+).
    ForeignKeyConstraint(
        ["owner_id", "preset_id"],
        ["preset.owner_id", "preset.id"],
        ondelete="SET NULL (preset_id)",
    ),
    Index("run_preset_id_idx", "preset_id", postgresql_where=text("preset_id IS NOT NULL")),
    Index("run_owner_history_idx", "owner_id", text("created_at DESC"), text("id DESC")),
    # Fila: só as linhas que um claim pode pegar, na ordem do claim.
    Index(
        "run_claimable_idx",
        "created_at",
        "id",
        postgresql_where=text("status = 'queued' OR phase = 'retry_wait'"),
    ),
    # Uma execução não terminal por conta (1.7), garantida pelo banco e não por "checa e insere".
    Index("run_one_active_per_owner_idx", "owner_id", unique=True, postgresql_where=text(_ACTIVE)),
    CheckConstraint(
        "status IN ('queued', 'running', 'stopping', 'succeeded', 'succeeded_with_warnings', "
        "'canceled', 'failed')",
        name="status",
    ),
    CheckConstraint(
        "phase IN ('inspecting', 'processing', 'packaging', 'finalizing', 'retry_wait')",
        name="phase",
    ),
    CheckConstraint("(status = 'running') = (phase IS NOT NULL)", name="phase_only_running"),
    CheckConstraint(
        "(status IN ('succeeded', 'succeeded_with_warnings', 'canceled', 'failed')) "
        "= (finished_at IS NOT NULL)",
        name="finished_at_terminal",
    ),
    CheckConstraint("status <> 'failed' OR error_code IS NOT NULL", name="failed_has_code"),
    # Código fora do catálogo derrubaria a leitura da Run (`store.py`); NULL passa (migração 0022).
    CheckConstraint(_sql_in("stop_reason", ErrorCode), name="stop_reason"),
    CheckConstraint(_sql_in("error_code", ErrorCode), name="error_code"),
    CheckConstraint("generation >= 0 AND claim_count >= 0", name="counters"),
    CheckConstraint(
        "parameters IS NOT NULL OR finished_at IS NOT NULL", name="parameters_until_finished"
    ),
    # Retenção (1.7): Runs terminadas ainda com parâmetros (anulação aos 30 dias) e todas as
    # terminadas (remoção aos 90).
    Index(
        "run_anonymize_idx",
        "finished_at",
        postgresql_where=text("parameters IS NOT NULL AND finished_at IS NOT NULL"),
    ),
    Index("run_finished_at_idx", "finished_at", postgresql_where=text("finished_at IS NOT NULL")),
    # Varredura do término não reportado (`run.finished` ao menos uma vez).
    Index(
        "run_finish_unreported_idx",
        "finished_at",
        postgresql_where=text("finished_at IS NOT NULL AND finished_reported_at IS NULL"),
    ),
)

run_input = Table(
    "run_input",
    metadata,
    Column("run_id", Uuid, nullable=False),
    Column("position", Integer, nullable=False),
    Column("owner_id", Uuid, nullable=False),
    Column("upload_id", Uuid, nullable=False),
    Column("outcome", Text),
    Column("error_code", Text),
    # Avisos (códigos), contagens, duplicata e comparação (ADR 059) do item, já conferidos pela
    # coleta; sem texto do arquivo. Anulado com os demais detalhes por item na retenção de 30 dias
    # (1.7).
    Column("details", JSONB),
    PrimaryKeyConstraint("run_id", "position"),
    UniqueConstraint("run_id", "upload_id"),
    ForeignKeyConstraint(["owner_id", "run_id"], ["run.owner_id", "run.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["owner_id", "upload_id"], ["upload.owner_id", "upload.id"], ondelete="RESTRICT"
    ),
    Index(None, "owner_id", "upload_id"),
    CheckConstraint("position >= 0", name="position"),
    CheckConstraint("outcome IN ('ok', 'rejected')", name="outcome"),
    CheckConstraint(_sql_in("error_code", ItemRejectionCode), name="error_code"),
    CheckConstraint("jsonb_typeof(details) = 'object'", name="details"),
)

attempt = Table(
    "attempt",
    metadata,
    Column("id", Uuid, primary_key=True, server_default=func.uuidv7()),
    Column("run_id", Uuid, ForeignKey("run.id", ondelete="CASCADE"), nullable=False),
    Column("number", Integer, nullable=False),
    Column("generation", Integer, nullable=False),
    Column("container_name", Text, nullable=False, unique=True),
    Column("lease_expires_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Só conta como tentativa física (no máximo 2) a que chegou a pôr o executor para trabalhar
    # e não foi cedida por parada graciosa do worker (`yielded_at IS NULL`); um claim cujo lease
    # venceu antes disso ou cuja tentativa foi cedida reagenda sem gastá-la (3.4, #442).
    Column("executor_started_at", DateTime(timezone=True)),
    Column("yielded_at", DateTime(timezone=True)),
    Column("ended_at", DateTime(timezone=True)),
    Column("error_code", Text),
    UniqueConstraint("run_id", "number"),
    UniqueConstraint("run_id", "generation"),
    # Trivialmente única (`id` é a PK): existe para a FK composta do candidato (migração 0020). O
    # índice dela é o próprio da constraint, criado CONCURRENTLY e promovido com USING INDEX.
    UniqueConstraint("id", "generation", name="attempt_id_generation_key"),
    # Nunca duas tentativas vivas por execução, mesmo diante de um bug (3.4).
    Index(
        "attempt_one_alive_per_run_idx",
        "run_id",
        unique=True,
        postgresql_where=text("ended_at IS NULL"),
    ),
    Index("attempt_lease_idx", "lease_expires_at", postgresql_where=text("ended_at IS NULL")),
    # Uma linha por claim; o quinto claim vira INFRA_POISON em vez de nova tentativa (3.4).
    CheckConstraint("number BETWEEN 1 AND 4", name="number"),
    CheckConstraint(_sql_in("error_code", ErrorCode), name="error_code"),
    CheckConstraint(
        "yielded_at IS NULL OR executor_started_at IS NOT NULL",
        name="yielded_after_start",
    ),
)

# Declarada aqui porque `files` não conhece `runs` (as camadas só descem). Composta porque o
# PostgreSQL só anula no `SET NULL` colunas da própria FK: a purga da Run apaga a tentativa e anula
# as duas colunas do candidato juntas, sem violar a CHECK do par em `files/tables.py`. De quebra, a
# geração do candidato é sempre a da tentativa (migrações 0020 e 0021).
stored_object.append_constraint(
    ForeignKeyConstraint(
        [stored_object.c.attempt_id, stored_object.c.generation],
        [attempt.c.id, attempt.c.generation],
        name="stored_object_attempt_id_fkey",
        ondelete="SET NULL",
    )
)

run_output = Table(
    "run_output",
    metadata,
    Column("run_id", Uuid, nullable=False),
    Column("position", Integer, nullable=False),
    Column("owner_id", Uuid, nullable=False),
    Column("artifact_id", Uuid, nullable=False, unique=True),
    # Anulado com `artifact.file_name` (1.7, "Retenção"; migração 0015). A UNIQUE fica com NULLS
    # DISTINCT de propósito: NULL é ausência de nome, e todas as saídas anuladas da Run convivem.
    Column("logical_name", Text),
    PrimaryKeyConstraint("run_id", "position"),
    UniqueConstraint("run_id", "logical_name"),
    # Saídas que a retenção ainda vai anular (1.7).
    Index("run_output_anonymize_idx", "run_id", postgresql_where=text("logical_name IS NOT NULL")),
    ForeignKeyConstraint(["owner_id", "run_id"], ["run.owner_id", "run.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["owner_id", "artifact_id"], ["artifact.owner_id", "artifact.id"], ondelete="RESTRICT"
    ),
    CheckConstraint("position >= 0", name="position"),
)

idempotency_record = Table(
    "idempotency_record",
    metadata,
    Column("owner_id", Uuid, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False),
    Column("operation", Text, nullable=False),
    Column("idem_key", Text, nullable=False),
    Column("command_hash", LargeBinary(32), nullable=False),
    Column("run_id", Uuid, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    PrimaryKeyConstraint("owner_id", "operation", "idem_key"),
    ForeignKeyConstraint(["owner_id", "run_id"], ["run.owner_id", "run.id"], ondelete="CASCADE"),
    Index(None, "expires_at"),
    Index(None, "owner_id", "run_id"),
    CheckConstraint("idem_key ~ '^[A-Za-z0-9_-]{16,64}$'", name="idem_key"),
    CheckConstraint("octet_length(command_hash) = 32", name="command_hash"),
)

# Override das cotas diárias de 1.7 por conta (`gs-admin set-limits`); NULL é "sem override", e
# vale o padrão das settings. CASCADE: é configuração da conta, sem histórico (migração 0011).
account_quota = Table(
    "account_quota",
    metadata,
    Column("owner_id", Uuid, ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True),
    Column("runs_per_24h", Integer),
    Column("input_bytes_per_24h", BigInteger),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("runs_per_24h > 0", name="runs_per_24h"),
    CheckConstraint("input_bytes_per_24h > 0", name="input_bytes_per_24h"),
    # Barreira contra o estouro do bigint (migrações 0032/0033); o teto de negócio é do código.
    CheckConstraint(
        f"input_bytes_per_24h <= {BYTE_AMOUNT_CEILING}", name="input_bytes_per_24h_ceiling"
    ),
)
