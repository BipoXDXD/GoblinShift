"""O banco migrado tem o mesmo DDL que o `metadata` dos `tables.py` (#442, 23d).

Compara o catálogo do PostgreSQL de dois schemas: `public`, criado pelas migrações, e `modelo`,
criado por `metadata.create_all`. Diferente do `compare_metadata`, vê CHECK, predicado de índice
parcial e `ON DELETE` das FKs. As migrações são o que produção tem: um drift se corrige no
`tables.py` ou com migração nova, nunca editando uma migração já aplicada.
"""

import pytest
from sqlalchemy import Engine

# Importar os módulos registra as tabelas no MetaData comum, como em `migrations/env.py`.
import goblinshift.capacity.tables
import goblinshift.files.tables
import goblinshift.identity.tables
import goblinshift.presets.tables
import goblinshift.runs.tables  # noqa: F401
from goblinshift.platform.db import metadata
from tests.schema_snapshot import schema_snapshot

pytestmark = pytest.mark.integration

# Primeira publicação (PR #557): exatamente estas oito constraints aguardam
# VALIDATE na publicação posterior do #503. Nenhuma outra diferença é admitida.
EXPANSION_NOT_VALID = {
    ("stored_object", "stored_object_attempt_id_fkey"),
    ("stored_object", "stored_object_attempt_generation_check"),
    ("run", "run_stop_reason_check"),
    ("run", "run_error_code_check"),
    ("attempt", "attempt_error_code_check"),
    ("run_input", "run_input_error_code_check"),
    ("account_quota", "account_quota_input_bytes_per_24h_ceiling_check"),
    ("capacity_pool", "capacity_pool_max_amount_ceiling_check"),
}


def test_banco_migrado_tem_o_mesmo_ddl_do_metadata(engine: Engine) -> None:
    with engine.connect() as conn:
        migrado = schema_snapshot(conn, "public")
        conn.exec_driver_sql("CREATE SCHEMA modelo")
        conn.exec_driver_sql("SET LOCAL search_path = modelo")
        metadata.create_all(conn)
        modelo = schema_snapshot(conn, "modelo")
        conn.rollback()

    # Sem isto, dois retratos vazios (schema errado, filtro quebrado) passariam como iguais.
    assert {table for table, _ in migrado.columns} == set(metadata.tables)
    assert modelo.columns == migrado.columns
    assert {key for key, (_, valid) in migrado.constraints.items() if not valid} == (
        EXPANSION_NOT_VALID
    )
    expected_constraints = dict(modelo.constraints)
    for key in EXPANSION_NOT_VALID:
        definition, valid = expected_constraints[key]
        assert valid is True
        assert not definition.endswith(" NOT VALID")
        expected_constraints[key] = (f"{definition} NOT VALID", False)
    assert expected_constraints == migrado.constraints
    assert modelo.indexes == migrado.indexes
