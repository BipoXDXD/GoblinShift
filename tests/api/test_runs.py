"""Rotas de execuções: contrato HTTP de 1.6 com PostgreSQL real."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, insert, null, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.catalog import CATALOG, Catalog, VersionStatus
from goblinshift.catalog.versions import CSV_JANITOR_V1
from goblinshift.entrypoints.api import runs as runs_route
from goblinshift.entrypoints.api.app import create_app
from goblinshift.entrypoints.api.dependencies import current_time
from goblinshift.files.limits import MAX_BATCH_FILES
from goblinshift.files.states import ArtifactRole
from goblinshift.files.storage import FileStorage
from goblinshift.files.tables import artifact, stored_object
from goblinshift.identity import Scope, block_account
from goblinshift.platform.db import unit_of_work
from goblinshift.platform.settings import ExecutorConfigError, Settings
from goblinshift.runs import acceptance
from goblinshift.runs.acceptance import (
    ADVISORY_CLASS_IDEMPOTENCY,
    CREATE_RUN_OPERATION,
    MAX_QUEUED_RUNS,
)
from goblinshift.runs.lifecycle import Status
from goblinshift.runs.tables import run, run_input, run_output
from tests.api.files_support import create_upload, send_content
from tests.api.simulated_session import SimulatedSessions
from tests.api.support import assert_problem
from tests.identity.support import new_key, prepare_database
from tests.runs.support import (
    count_rows,
    insert_finished_run,
    new_owner,
    ready_inputs,
    unavailable_upload,
)

pytestmark = pytest.mark.integration

RUNS = "/api/v1/runs"
RUN_KEYS = {
    "id",
    "recipe_id",
    "recipe_version",
    "status",
    "attempt",
    "progress",
    "queue_ahead",
    "created_at",
    "queue_expires_at",
    "deadline_at",
    "error",
    "parameters",
    "preset_id",
    "preset_revision",
    "results_expire_at",
}
DETAIL_KEYS = RUN_KEYS | {"summary", "items"}
ITEM_KEYS = {
    "position",
    "upload_id",
    "original_name",
    "status",
    "error_code",
    "warnings",
    "notices",
    "counts",
    "duplicate_of",
    "formula_cells",
    "comparison",
}
BASE_TIME = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
EXECUTOR_IMAGE = "ghcr.io/bipoxdxd/goblinshift-executor@sha256:" + "c" * 64


class Account:
    def __init__(self, factory: sessionmaker[Session], scopes: frozenset[Scope] | None = None):
        self.id = new_owner(factory)
        issued = (
            new_key(factory, self.id)
            if scopes is None
            else new_key(factory, self.id, scopes=scopes)
        )
        self.headers = {"Authorization": f"Bearer {issued.token}"}


@pytest.fixture
def storage(tmp_path: Path) -> FileStorage:
    return FileStorage(tmp_path / "storage")


def body(upload_ids: list[uuid.UUID], parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "recipe_id": "csv-janitor",
        "recipe_version": 1,
        "input_upload_ids": [str(u) for u in upload_ids],
        "parameters": parameters or {},
    }


def post_run(
    client: TestClient,
    account: Account,
    payload: dict[str, Any],
    key: str | None = None,
    query: str = "",
) -> httpx.Response:
    headers = dict(account.headers)
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(f"{RUNS}{query}", json=payload, headers=headers)


def create_run(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, account: Account
) -> dict[str, Any]:
    response = post_run(
        client, account, body(ready_inputs(factory, storage, account.id)), str(uuid.uuid4())
    )
    assert response.status_code == 202, response.text
    created: dict[str, Any] = response.json()
    return created


# POST /runs


def test_aceita_com_202_location_e_o_corpo_do_contrato(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    inputs = ready_inputs(factory, storage, account.id, 2)

    response = post_run(client, account, body(inputs), str(uuid.uuid4()))

    assert response.status_code == 202, response.text
    created = response.json()
    assert created.keys() == RUN_KEYS | {"idempotency_expires_at"}
    assert response.headers["location"] == f"{RUNS}/{created['id']}"
    assert "idempotency-replayed" not in response.headers
    assert created["recipe_id"] == "csv-janitor"
    assert created["recipe_version"] == 1
    assert created["status"] == "queued"
    assert created["attempt"] == 0
    assert created["progress"] == {"phase": None, "processed": 0, "total": 2}
    assert created["queue_ahead"] == 0
    assert created["deadline_at"] is None
    assert created["error"] is None
    assert created["parameters"]["formula_guard"] == "none"
    assert created["preset_id"] is None
    assert created["results_expire_at"] is None
    created_at = datetime.fromisoformat(created["created_at"])
    assert datetime.fromisoformat(created["queue_expires_at"]) - created_at == timedelta(hours=2)
    assert created["created_at"].endswith("Z")


def test_replay_devolve_o_mesmo_location_sem_criar_nada(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    payload = body(ready_inputs(factory, storage, account.id))
    key = str(uuid.uuid4())
    first = post_run(client, account, payload, key)
    before = count_rows(factory)

    again = post_run(client, account, payload, key)

    assert again.status_code == 202
    assert again.headers["location"] == first.headers["location"]
    assert again.headers["idempotency-replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["idempotency_expires_at"] == first.json()["idempotency_expires_at"]
    assert count_rows(factory) == before


def test_mesma_chave_com_outro_comando_responde_422(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    inputs = ready_inputs(factory, storage, account.id)
    key = str(uuid.uuid4())
    post_run(client, account, body(inputs), key)

    response = post_run(client, account, body(inputs, {"trim_columns": ["a"]}), key)

    assert_problem(response, 422, "IDEMPOTENCY_KEY_REUSED")


def test_mesma_chave_em_outra_conta_cria_outra_execucao(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # A chave vale por conta: a de outra conta não é replay nem "chave reusada".
    key = str(uuid.uuid4())
    first = create_run_with_key(client, factory, storage, Account(factory), key)

    second = create_run_with_key(client, factory, storage, Account(factory), key)

    assert second.status_code == 202, second.text
    assert "idempotency-replayed" not in second.headers
    assert second.json()["id"] != first.json()["id"]
    assert count_rows(factory)["run"] == 2


def create_run_with_key(
    client: TestClient,
    factory: sessionmaker[Session],
    storage: FileStorage,
    account: Account,
    key: str,
) -> httpx.Response:
    return post_run(client, account, body(ready_inputs(factory, storage, account.id)), key)


def test_post_runs_de_conta_bloqueada_depois_da_autenticacao_da_401(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = new_owner(factory)
    uploads = ready_inputs(factory, storage, owner)
    # A sessão já foi aceita quando o bloqueio chega: a corrida entre a autenticação e a rota.
    SimulatedSessions(app, BASE_TIME).sign_in(owner)
    with unit_of_work(factory) as session:
        assert block_account(session, owner, BASE_TIME)

    response = client.post(RUNS, json=body(uploads), headers={"Idempotency-Key": str(uuid.uuid4())})

    problem = assert_problem(response, 401, "AUTHENTICATION_REQUIRED")
    assert problem["detail"] == "A sessão não vale mais para esta conta."
    with factory() as session:
        created = session.execute(
            select(func.count()).select_from(run).where(run.c.owner_id == owner)
        ).scalar_one()
    assert created == 0


@pytest.mark.parametrize("key", [None, "a" * 15, "a" * 65, "chave com espaco!"])
def test_chave_ausente_ou_invalida_responde_400(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, key: str | None
) -> None:
    account = Account(factory)

    response = post_run(client, account, body(ready_inputs(factory, storage, account.id)), key)

    assert_problem(response, 400, "IDEMPOTENCY_KEY_INVALID")
    assert count_rows(factory)["run"] == 0


@pytest.mark.parametrize("length", [16, 64])
def test_chave_com_16_ou_64_caracteres_e_aceita(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, length: int
) -> None:
    account = Account(factory)

    response = post_run(
        client, account, body(ready_inputs(factory, storage, account.id)), "k" * length
    )

    assert response.status_code == 202, response.text


@pytest.mark.parametrize("reason", ["inexistente", "alheio", "nao-pronto", "excluido"])
def test_upload_indisponivel_responde_o_mesmo_422_para_todos_os_motivos(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, reason: str
) -> None:
    account = Account(factory)
    bad = unavailable_upload(factory, storage, account.id, reason)

    response = post_run(client, account, body([bad]), str(uuid.uuid4()))

    problem = assert_problem(response, 422, "INPUT_NOT_AVAILABLE")
    assert problem["detail"] == "Alguma entrada citada não está disponível."
    assert str(bad) not in response.text
    assert "errors" not in problem


def test_upload_repetido_responde_422_no_campo(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    [upload_id] = ready_inputs(factory, storage, account.id)

    response = post_run(client, account, body([upload_id, upload_id]), str(uuid.uuid4()))

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert [e["field"] for e in problem["errors"]] == ["body.input_upload_ids"]


@pytest.mark.parametrize(
    ("recipe_id", "status"),
    [("csv-janitor", 422), ("image-forge", 422), ("downloads-detox", 422), ("media-mill", 202)],
)
def test_arquivo_de_60_mib_com_nome_de_video_so_entra_no_media_mill(
    client: TestClient,
    factory: sessionmaker[Session],
    storage: FileStorage,
    recipe_id: str,
    status: int,
) -> None:
    # A extensão .mp4 dá ao envio o teto de vídeo (256 MiB), mas não é fronteira de segurança: o
    # teto de cada receita (`max_input_bytes`, 50 MiB nas demais) vale na aceitação (ADR 036).
    account = Account(factory)
    size = 60 * 1024 * 1024
    item = create_upload(client, account.headers, name="x.mp4", size=size)
    # O envio de vídeo confere a assinatura: o conteúdo abre com uma caixa `ftyp` mínima de MP4.
    mp4_header = b"\x00\x00\x00\x18ftypisom"
    send_content(client, account.headers, item, mp4_header.ljust(size, b"\0"))
    before = count_rows(factory)
    payload = {**body([uuid.UUID(item["id"])]), "recipe_id": recipe_id}

    response = post_run(client, account, payload, str(uuid.uuid4()))

    assert response.status_code == status, response.text
    if status == 422:
        problem = assert_problem(response, 422, "VALIDATION_FAILED")
        assert [e["field"] for e in problem["errors"]] == ["body.input_upload_ids"]
        assert count_rows(factory) == before


@pytest.mark.parametrize(("count", "status"), [(5, 202), (6, 422)])
def test_ate_cinco_tabelas(
    client: TestClient,
    factory: sessionmaker[Session],
    storage: FileStorage,
    count: int,
    status: int,
) -> None:
    account = Account(factory)

    response = post_run(
        client, account, body(ready_inputs(factory, storage, account.id, count)), str(uuid.uuid4())
    )

    assert response.status_code == status, response.text


def image_forge_body(upload_ids: list[uuid.UUID]) -> dict[str, Any]:
    # image-forge aceita 100 entradas, o mesmo teto do lote: só ela chega à borda do schema.
    return {**body(upload_ids), "recipe_id": "image-forge"}


def test_lote_no_teto_passa_pelo_schema(client: TestClient, factory: sessionmaker[Session]) -> None:
    account = Account(factory)
    inputs = [uuid.uuid4() for _ in range(MAX_BATCH_FILES)]

    response = post_run(client, account, image_forge_body(inputs), None, "?validate_only=true")

    assert response.status_code == 200, response.text
    assert len(response.json()["input_upload_ids"]) == MAX_BATCH_FILES


def test_lote_acima_do_teto_e_recusado_pelo_schema(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    inputs = [uuid.uuid4() for _ in range(MAX_BATCH_FILES + 1)]

    response = post_run(client, account, image_forge_body(inputs), None, "?validate_only=true")

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    # `too_long` é do schema; o teto da receita sairia como `value_error`.
    assert [(e["field"], e["code"]) for e in problem["errors"]] == [
        ("body.input_upload_ids", "too_long")
    ]


def test_parametro_invalido_responde_422_com_o_campo(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    payload = body(ready_inputs(factory, storage, account.id), {"formula_guard": "talvez"})

    response = post_run(client, account, payload, str(uuid.uuid4()))

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert [e["field"] for e in problem["errors"]] == ["body.parameters.formula_guard"]


@pytest.mark.parametrize("field", ["owner_id", "status"])
def test_campo_do_servidor_no_corpo_responde_422_sem_gravar_nada(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, field: str
) -> None:
    account = Account(factory)
    other = Account(factory)
    values = {"owner_id": str(other.id), "status": "succeeded"}
    payload = {**body(ready_inputs(factory, storage, account.id)), field: values[field]}
    before = count_rows(factory)

    response = post_run(client, account, payload, str(uuid.uuid4()))

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert [(e["field"], e["code"]) for e in problem["errors"]] == [("body", "extra_forbidden")]
    assert count_rows(factory) == before


def test_versao_retirada_responde_422(
    client: TestClient,
    factory: sessionmaker[Session],
    storage: FileStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retired = replace(CSV_JANITOR_V1, status=VersionStatus.RETIRED)
    monkeypatch.setattr(acceptance, "CATALOG", Catalog([retired]))
    account = Account(factory)

    response = post_run(
        client, account, body(ready_inputs(factory, storage, account.id)), str(uuid.uuid4())
    )

    assert_problem(response, 422, "RECIPE_VERSION_RETIRED")


SUNSET = datetime(2027, 1, 15, 12, 30, tzinfo=UTC)
SUNSET_HTTP_DATE = "Fri, 15 Jan 2027 12:30:00 GMT"


def deprecate_csv_janitor(monkeypatch: pytest.MonkeyPatch) -> None:
    """csv-janitor v1 deprecated na aceitação e na rota (cada módulo guarda a sua referência)."""
    deprecated = Catalog(
        [replace(CSV_JANITOR_V1, status=VersionStatus.DEPRECATED, sunset_at=SUNSET)]
    )
    monkeypatch.setattr(acceptance, "CATALOG", deprecated)
    monkeypatch.setattr(runs_route, "CATALOG", deprecated)


def test_versao_deprecated_e_aceita_com_o_header_sunset(
    client: TestClient,
    factory: sessionmaker[Session],
    storage: FileStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deprecate_csv_janitor(monkeypatch)
    account = Account(factory)
    key = str(uuid.uuid4())
    payload = body(ready_inputs(factory, storage, account.id))

    accepted = post_run(client, account, payload, key)
    replayed = post_run(client, account, payload, key)

    assert accepted.status_code == 202, accepted.text
    assert accepted.headers["sunset"] == SUNSET_HTTP_DATE
    assert replayed.headers["idempotency-replayed"] == "true"
    assert replayed.headers["sunset"] == SUNSET_HTTP_DATE


def test_validate_only_de_versao_deprecated_traz_o_header_sunset(
    client: TestClient, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    deprecate_csv_janitor(monkeypatch)
    payload = {"recipe_id": "csv-janitor", "recipe_version": 1, "parameters": {}}

    response = post_run(client, Account(factory), payload, query="?validate_only=true")

    assert response.status_code == 200, response.text
    assert response.headers["sunset"] == SUNSET_HTTP_DATE


def test_versao_atual_nao_traz_o_header_sunset(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    payload = {**body(ready_inputs(factory, storage, account.id)), "recipe_version": 3}

    response = post_run(client, account, payload, str(uuid.uuid4()))

    assert response.status_code == 202
    assert "sunset" not in response.headers


def test_segunda_execucao_ativa_responde_409(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    create_run(client, factory, storage, account)

    response = post_run(
        client, account, body(ready_inputs(factory, storage, account.id)), str(uuid.uuid4())
    )

    assert_problem(response, 409, "ACTIVE_RUN_LIMIT")


def test_fila_cheia_responde_503_com_retry_after(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    for _ in range(MAX_QUEUED_RUNS):
        create_run(client, factory, storage, Account(factory))
    account = Account(factory)

    response = post_run(
        client, account, body(ready_inputs(factory, storage, account.id)), str(uuid.uuid4())
    )

    assert_problem(response, 503, "QUEUE_FULL")
    assert int(response.headers["retry-after"]) > 0


def test_chave_em_andamento_responde_409_com_retry_after_sem_criar_nem_consumir_a_chave(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    payload = body(ready_inputs(factory, storage, account.id))
    key = str(uuid.uuid4())

    # A requisição original segura a trava consultiva da chave até concluir; aqui é outra conexão.
    with app.state.engine.connect() as original:
        original.execute(
            select(
                func.pg_advisory_xact_lock(
                    ADVISORY_CLASS_IDEMPOTENCY,
                    func.hashtext(f"{account.id}:{CREATE_RUN_OPERATION}:{key}"),
                )
            )
        )

        response = post_run(client, account, payload, key)

        assert_problem(response, 409, "IDEMPOTENCY_IN_PROGRESS")
        assert int(response.headers["retry-after"]) > 0
        assert count_rows(factory)["run"] == 0
        original.rollback()

    retried = post_run(client, account, payload, key)

    assert retried.status_code == 202, retried.text
    assert "idempotency-replayed" not in retried.headers
    assert count_rows(factory)["run"] == 1


def test_validate_only_resolve_os_parametros_sem_criar_nem_consumir_a_chave(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    key = str(uuid.uuid4())
    payload = {
        "recipe_id": "csv-janitor",
        "recipe_version": 1,
        "parameters": {"trim_columns": ["a"]},
    }

    response = post_run(client, account, payload, key, "?validate_only=true")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "recipe_id": "csv-janitor",
        "recipe_version": 1,
        "input_upload_ids": [],
        "parameters": {
            "case_rules": [],
            "deduplicate_by": [],
            "filters": [],
            "formula_guard": "none",
            "input_delimiter": ",",
            "output_columns": None,
            "output_delimiter": ",",
            "trim_columns": ["a"],
        },
    }
    assert count_rows(factory) == {
        "run": 0,
        "run_input": 0,
        "object_use": 0,
        "idempotency_record": 0,
    }
    real = post_run(
        client,
        account,
        body(ready_inputs(factory, storage, account.id), {"trim_columns": ["a"]}),
        key,
    )
    assert real.status_code == 202
    assert "idempotency-replayed" not in real.headers


@pytest.mark.parametrize("recipe_id", ["image-forge", "downloads-detox"])
def test_aceita_as_receitas_da_fatia_5_com_os_defaults(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, recipe_id: str
) -> None:
    account = Account(factory)
    payload = {**body(ready_inputs(factory, storage, account.id)), "recipe_id": recipe_id}

    response = post_run(client, account, payload, str(uuid.uuid4()))

    assert response.status_code == 202, response.text
    assert response.json()["recipe_id"] == recipe_id


def test_detox_recusa_name_prefix_enviado_com_name_mode_preserve(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    payload = {
        "recipe_id": "downloads-detox",
        "recipe_version": 1,
        "parameters": {"name_mode": "preserve", "name_prefix": "doc"},
    }

    response = post_run(client, account, payload, None, "?validate_only=true")

    assert_problem(response, 422, "VALIDATION_FAILED")


@pytest.mark.parametrize("prefix", ["doc", "File", "file2"])
def test_detox_recusa_com_preserve_prefixo_diferente_do_default(
    client: TestClient, factory: sessionmaker[Session], prefix: str
) -> None:
    payload = {
        "recipe_id": "downloads-detox",
        "recipe_version": 1,
        "parameters": {"name_mode": "preserve", "name_prefix": prefix},
    }

    response = post_run(client, Account(factory), payload, None, "?validate_only=true")

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert [e["field"] for e in problem["errors"]] == ["body.parameters"]


def test_reenviar_os_parametros_de_uma_execucao_do_detox_e_aceito(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # A13: os parâmetros resolvidos trazem o `name_prefix` default mesmo com `preserve`;
    # repetir a configuração (2.2, Histórico) não pode esbarrar nele.
    account = Account(factory)
    first = post_run(
        client,
        account,
        {**body(ready_inputs(factory, storage, account.id)), "recipe_id": "downloads-detox"},
        str(uuid.uuid4()),
    )
    resolved = client.get(f"{RUNS}/{first.json()['id']}", headers=account.headers).json()
    with unit_of_work(factory) as session:
        session.execute(
            update(run)
            .where(run.c.id == uuid.UUID(first.json()["id"]))
            .values(status="succeeded", finished_at=func.now())
        )
    assert resolved["parameters"]["name_prefix"] == "file"
    assert resolved["parameters"]["name_mode"] == "preserve"

    again = post_run(
        client,
        account,
        {
            **body(ready_inputs(factory, storage, account.id)),
            "recipe_id": "downloads-detox",
            "parameters": resolved["parameters"],
        },
        str(uuid.uuid4()),
    )

    assert again.status_code == 202, again.text
    assert again.json()["parameters"] == resolved["parameters"]


def test_validate_only_nao_confere_uploads_nem_exige_chave(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)

    response = post_run(client, account, body([uuid.uuid4()]), None, "?validate_only=true")

    assert response.status_code == 200, response.text


def test_corpo_com_milhares_de_chaves_extras_devolve_resposta_curta(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    parameters = {f"k{i}": 0 for i in range(3000)}

    response = post_run(
        client, Account(factory), body([uuid.uuid4()], parameters), None, "?validate_only=true"
    )

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert problem["errors"] == [
        {"field": "body.parameters", "code": "extra_forbidden", "message": "campo não aceito"}
    ]
    assert len(response.content) < 16 * 1024


def test_mais_de_cinquenta_erros_distintos_sao_cortados_com_errors_truncated(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    # Cem colunas que não são texto: cem locais distintos, que a deduplicação não junta.
    parameters = {"trim_columns": [0] * 100}

    response = post_run(
        client, Account(factory), body([uuid.uuid4()], parameters), None, "?validate_only=true"
    )

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert len(problem["errors"]) == 50
    assert problem["errors"][0]["field"] == "body.parameters.trim_columns.0"
    assert problem["errors_truncated"] is True


def test_nul_nos_parametros_responde_400_sem_consumir_a_chave(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # Achado do Schemathesis: o PostgreSQL recusa \u0000 em jsonb, e a Run virava 500 ao ser
    # gravada. A recusa vem antes de qualquer escrita, então a chave segue livre.
    account = Account(factory)
    inputs = ready_inputs(factory, storage, account.id)
    key = str(uuid.uuid4())
    parameters = {"case_rules": [{"column": "a\u0000b", "mode": "upper"}]}

    response = post_run(client, account, body(inputs, parameters), key)

    assert_problem(response, 400, "JSON_INVALID")
    assert post_run(client, account, body(inputs), key).status_code == 202


@pytest.mark.parametrize(
    "key", ["curta", "x" * 65, "com espaco-1234567890"], ids=["curta", "longa", "espaco"]
)
def test_validate_only_com_chave_fora_do_formato_responde_400(
    client: TestClient, factory: sessionmaker[Session], key: str
) -> None:
    # Achado do Schemathesis: a spec publica o formato da chave, e o validate_only aceitava
    # qualquer valor. Ausente continua permitida; enviada, tem de estar no formato.
    account = Account(factory)

    response = post_run(client, account, body([uuid.uuid4()]), key, "?validate_only=true")

    assert_problem(response, 400, "IDEMPOTENCY_KEY_INVALID")


def test_validate_only_com_parametro_invalido_responde_422(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)

    response = post_run(
        client, account, body([], {"formula_guard": "x"}), None, "?validate_only=true"
    )

    assert_problem(response, 422, "VALIDATION_FAILED")


def test_pdf_press_com_pagina_de_upload_fora_das_entradas_responde_422_no_campo(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    # ADR 035: o select cita só uploads da execução; o erro aponta o campo, nunca 404 (1.6).
    account = Account(factory)
    entrada, alheio = uuid.uuid4(), uuid.uuid4()
    payload = {
        "recipe_id": "pdf-press",
        "recipe_version": 1,
        "input_upload_ids": [str(entrada)],
        "parameters": {
            "operation": "select",
            "select": [{"upload_id": str(alheio), "page_number": 1}],
        },
    }

    response = post_run(client, account, payload, None, "?validate_only=true")

    assert_problem(response, 422, "VALIDATION_FAILED")
    assert [error["field"] for error in response.json()["errors"]] == [
        "body.parameters.select.0.upload_id"
    ]
    assert str(alheio) not in response.text


def test_select_v2_com_upload_fora_das_entradas_e_recusado(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    # ADR 070: o intervalo da v2 cita só uploads da execução, como a página da v1.
    account = Account(factory)
    entrada, alheio = uuid.uuid4(), uuid.uuid4()
    payload = {
        "recipe_id": "pdf-press",
        "recipe_version": 2,
        "input_upload_ids": [str(entrada)],
        "parameters": {
            "operation": "select",
            "select": [
                {"upload_id": str(entrada), "first_page": 1, "last_page": None},
                {"upload_id": str(alheio), "first_page": 2, "last_page": 3, "rotation": 90},
            ],
        },
    }

    response = post_run(client, account, payload, None, "?validate_only=true")

    assert_problem(response, 422, "VALIDATION_FAILED")
    assert [error["field"] for error in response.json()["errors"]] == [
        "body.parameters.select.1.upload_id"
    ]
    assert str(alheio) not in response.text


def test_criar_exige_o_escopo_runs_write(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory, frozenset({Scope.RUNS_READ}))

    response = post_run(client, account, body([]), str(uuid.uuid4()))

    assert_problem(response, 403, "INSUFFICIENT_SCOPE")


# GET /runs/{id}


def test_execucao_nao_terminal_tem_retry_after_2(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    created = create_run(client, factory, storage, account)

    response = client.get(f"{RUNS}/{created['id']}", headers=account.headers)

    assert response.status_code == 200
    assert response.headers["retry-after"] == "2"
    assert response.json().keys() == DETAIL_KEYS
    assert response.json()["id"] == created["id"]


def test_execucao_terminal_nao_tem_retry_after_e_traz_o_erro(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(
        factory, account.id, BASE_TIME, status=Status.FAILED, error_code="QUEUE_EXPIRED"
    )

    response = client.get(f"{RUNS}/{run_id}", headers=account.headers)

    assert response.status_code == 200
    assert "retry-after" not in response.headers
    assert response.json()["status"] == "failed"
    assert response.json()["error"]["code"] == "QUEUE_EXPIRED"


def test_execucao_com_entrada_adulterada_traz_o_codigo_e_texto_sem_detalhe_do_storage(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(
        factory, account.id, BASE_TIME, status=Status.FAILED, error_code="INPUT_TAMPERED"
    )

    response = client.get(f"{RUNS}/{run_id}", headers=account.headers)

    assert response.status_code == 200
    error = response.json()["error"]
    assert error["code"] == "INPUT_TAMPERED"
    assert error["message"] != "A execução falhou."
    assert "storage" not in error["message"].lower()


def test_queue_ahead_conta_as_aceitas_antes_que_nao_comecaram(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    first = create_run(client, factory, storage, Account(factory))
    started = create_run(client, factory, storage, Account(factory))
    with unit_of_work(factory) as session:
        session.execute(
            update(run)
            .where(run.c.id == uuid.UUID(started["id"]))
            .values(
                status="running",
                phase="inspecting",
                claim_count=1,
                generation=1,
                deadline_at=BASE_TIME,
            )
        )
    account = Account(factory)
    third = create_run(client, factory, storage, account)

    response = client.get(f"{RUNS}/{third['id']}", headers=account.headers)

    assert third["queue_ahead"] == 1
    assert response.json()["queue_ahead"] == 1
    assert first["queue_ahead"] == 0


def test_outra_conta_recebe_404_igual_ao_de_inexistente(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = Account(factory)
    created = create_run(client, factory, storage, owner)
    intruder = Account(factory)

    foreign = client.get(f"{RUNS}/{created['id']}", headers=intruder.headers)
    missing = client.get(f"{RUNS}/{uuid.uuid7()}", headers=intruder.headers)
    foreign_results = client.get(f"{RUNS}/{created['id']}/results", headers=intruder.headers)

    for response in (foreign, missing, foreign_results):
        problem = assert_problem(response, 404, "NOT_FOUND")
        assert problem["detail"] == "Execução não encontrada."
        assert created["id"] not in response.text.replace(problem["instance"], "")


def test_listagem_de_outra_conta_nao_mostra_execucoes_alheias(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = Account(factory)
    created = create_run(client, factory, storage, owner)
    intruder = Account(factory)

    response = client.get(RUNS, headers=intruder.headers)

    assert response.json() == {"data": [], "next_cursor": None}
    assert created["id"] not in response.text


# GET /runs


@pytest.mark.parametrize(
    "recipe_id", sorted({version.recipe_id for version in CATALOG.list_versions()})
)
def test_filtro_aceita_cada_receita_do_catalogo(
    client: TestClient, factory: sessionmaker[Session], recipe_id: str
) -> None:
    account = Account(factory)

    response = client.get(RUNS, params={"recipe_id": recipe_id}, headers=account.headers)

    assert response.status_code == 200, response.text


@pytest.mark.parametrize("recipe_id", ["a\x00b", "CSV-Janitor", "csv janitor", "-csv"])
def test_filtro_por_receita_fora_do_formato_de_id_responde_422(
    client: TestClient, factory: sessionmaker[Session], recipe_id: str
) -> None:
    # Achado do Schemathesis: um NUL no filtro chegava ao PostgreSQL e virava 500.
    account = Account(factory)

    response = client.get(RUNS, params={"recipe_id": recipe_id}, headers=account.headers)

    body = assert_problem(response, 422, "VALIDATION_FAILED")
    assert [error["field"] for error in body["errors"]] == ["query.recipe_id"]


def list_ids(client: TestClient, account: Account, query: str = "") -> tuple[list[str], Any]:
    response = client.get(f"{RUNS}{query}", headers=account.headers)
    assert response.status_code == 200, response.text
    page = response.json()
    return [item["id"] for item in page["data"]], page["next_cursor"]


def test_paginacao_estavel_com_empates_de_created_at(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    tied = [insert_finished_run(factory, account.id, BASE_TIME) for _ in range(4)]
    older = insert_finished_run(factory, account.id, BASE_TIME - timedelta(seconds=1))
    newer = insert_finished_run(factory, account.id, BASE_TIME + timedelta(seconds=1))
    expected = [str(newer), *sorted((str(t) for t in tied), reverse=True), str(older)]

    seen: list[str] = []
    ids, cursor = list_ids(client, account, "?limit=2")
    seen += ids
    while cursor is not None:
        ids, cursor = list_ids(client, account, f"?limit=2&cursor={cursor}")
        seen += ids

    assert seen == expected


def test_ultima_pagina_cheia_termina_com_cursor_nulo(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    for offset in range(2):
        insert_finished_run(factory, account.id, BASE_TIME + timedelta(seconds=offset))

    ids, cursor = list_ids(client, account, "?limit=2")

    assert len(ids) == 2
    assert cursor is None


def test_listagem_padrao_traz_25(client: TestClient, factory: sessionmaker[Session]) -> None:
    account = Account(factory)
    for offset in range(26):
        insert_finished_run(factory, account.id, BASE_TIME + timedelta(seconds=offset))

    ids, cursor = list_ids(client, account)

    assert len(ids) == 25
    assert cursor is not None


def test_filtros_por_receita_status_e_periodo(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    before = insert_finished_run(factory, account.id, BASE_TIME - timedelta(seconds=1))
    at_start = insert_finished_run(factory, account.id, BASE_TIME)
    failed = insert_finished_run(
        factory,
        account.id,
        BASE_TIME + timedelta(minutes=1),
        status=Status.FAILED,
        error_code="QUEUE_EXPIRED",
    )
    other_recipe = insert_finished_run(
        factory, account.id, BASE_TIME + timedelta(minutes=2), recipe_id="image-forge"
    )
    at_end = insert_finished_run(factory, account.id, BASE_TIME + timedelta(hours=1))
    window = "created_from=2026-10-01T12:00:00Z&created_to=2026-10-01T13:00:00Z"

    assert list_ids(client, account, f"?{window}")[0] == [
        str(other_recipe),
        str(failed),
        str(at_start),
    ]
    assert list_ids(client, account, "?status=failed")[0] == [str(failed)]
    assert list_ids(client, account, "?recipe_id=image-forge")[0] == [str(other_recipe)]
    assert str(before) not in list_ids(client, account, f"?{window}")[0]
    assert str(at_end) not in list_ids(client, account, f"?{window}")[0]


@pytest.mark.parametrize(("limit", "status"), [(0, 422), (1, 200), (100, 200), (101, 422)])
def test_limit_entre_1_e_100(
    client: TestClient, factory: sessionmaker[Session], limit: int, status: int
) -> None:
    account = Account(factory)

    response = client.get(f"{RUNS}?limit={limit}", headers=account.headers)

    assert response.status_code == status


def test_cursor_no_teto_de_tamanho_chega_a_decodificacao(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    cursor = "A" * runs_route.MAX_CURSOR_CHARS

    response = client.get(f"{RUNS}?cursor={cursor}", headers=account.headers)

    # Passou pelo teto do schema: o 400 é do cursor que não decodifica.
    assert_problem(response, 400, "BAD_REQUEST")


def test_cursor_acima_do_teto_de_tamanho_responde_422(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    cursor = "A" * (runs_route.MAX_CURSOR_CHARS + 1)

    response = client.get(f"{RUNS}?cursor={cursor}", headers=account.headers)

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert [(e["field"], e["code"]) for e in problem["errors"]] == [
        ("query.cursor", "string_too_long")
    ]


def test_cursor_adulterado_responde_400(client: TestClient, factory: sessionmaker[Session]) -> None:
    account = Account(factory)
    for offset in range(3):
        insert_finished_run(factory, account.id, BASE_TIME + timedelta(seconds=offset))
    _, cursor = list_ids(client, account, "?limit=1")
    forged = cursor[:-2] + ("AA" if not cursor.endswith("AA") else "BB")

    response = client.get(f"{RUNS}?limit=1&cursor={forged}", headers=account.headers)

    assert_problem(response, 400, "BAD_REQUEST")


def test_cursor_com_filtro_diferente_responde_400(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    for offset in range(3):
        insert_finished_run(factory, account.id, BASE_TIME + timedelta(seconds=offset))
    _, cursor = list_ids(client, account, "?limit=1")

    response = client.get(
        f"{RUNS}?limit=1&status=succeeded&cursor={cursor}", headers=account.headers
    )

    problem = assert_problem(response, 400, "BAD_REQUEST")
    assert "filtros" in problem["detail"]


def test_cursor_vencido_responde_400(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    for offset in range(3):
        insert_finished_run(factory, account.id, BASE_TIME + timedelta(seconds=offset))
    _, cursor = list_ids(client, account, "?limit=1")
    later = datetime.now(UTC) + timedelta(hours=24, minutes=1)
    app.dependency_overrides[current_time] = lambda: later

    response = client.get(f"{RUNS}?limit=1&cursor={cursor}", headers=account.headers)

    assert_problem(response, 400, "BAD_REQUEST")


@pytest.mark.parametrize(
    "query",
    [
        "created_from=0001-01-01T00:00:00%2B01:00",
        "created_to=9999-12-31T23:59:59-01:00",
    ],
    ids=["antes-do-ano-1-em-utc", "depois-do-ano-9999-em-utc"],
)
def test_data_que_sai_da_faixa_em_utc_responde_422(
    client: TestClient, factory: sessionmaker[Session], query: str
) -> None:
    account = Account(factory)

    response = client.get(f"{RUNS}?{query}", headers=account.headers)

    assert_problem(response, 422, "VALIDATION_FAILED")


def test_data_sem_fuso_no_filtro_responde_422(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)

    response = client.get(f"{RUNS}?created_from=2026-10-01T12:00:00", headers=account.headers)

    assert_problem(response, 422, "VALIDATION_FAILED")


@pytest.mark.parametrize("field", ["created_from", "created_to"])
@pytest.mark.parametrize("value", ["0.5", "0", "1780000000", "20261001"])
def test_filtro_de_data_so_aceita_instante_rfc3339_nao_timestamp_unix(
    client: TestClient, factory: sessionmaker[Session], field: str, value: str
) -> None:
    """O Pydantic em modo lax lê número como timestamp Unix, mas a spec publica `date-time`
    (string RFC 3339). Aceitar `?created_to=0.5` é aceitar o que o contrato proíbe."""
    account = Account(factory)

    response = client.get(f"{RUNS}?{field}={value}", headers=account.headers)

    assert_problem(response, 422, "VALIDATION_FAILED")


# GET /runs/{id}/results


def test_resultados_antes_da_publicacao(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    created = create_run(client, factory, storage, account)

    response = client.get(f"{RUNS}/{created['id']}/results", headers=account.headers)

    assert response.status_code == 200
    assert response.json() == {"published": False, "expires_at": None, "artifacts": []}


def test_resultados_publicados_em_ordem_de_posicao(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    report, table = publish(factory, account.id, run_id)

    response = client.get(f"{RUNS}/{run_id}/results", headers=account.headers)

    assert response.status_code == 200
    results = response.json()
    assert results["published"] is True
    # Os dois venceram: nenhuma validade a anunciar, como em `results_expire_at`.
    assert results["expires_at"] is None
    assert results["artifacts"] == [
        {
            "artifact_id": str(table),
            "logical_name": "dados.csv",
            "role": "output",
            "file_name": "output-final.dat",
            # `publish` vence em BASE_TIME + 48 h, que já passou.
            "availability": "expired",
            "source_artifact_id": None,
        },
        {
            "artifact_id": str(report),
            "logical_name": "report.json",
            "role": "report",
            "file_name": "report-final.dat",
            "availability": "expired",
            "source_artifact_id": None,
        },
    ]


def test_preview_nos_resultados_aponta_a_saida_de_origem(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    _, table = publish(factory, account.id, run_id)
    preview = publish_preview(factory, account.id, run_id, of=table)

    artifacts = client.get(f"{RUNS}/{run_id}/results", headers=account.headers).json()["artifacts"]

    by_id = {a["artifact_id"]: a for a in artifacts}
    assert by_id[str(preview)]["role"] == "preview"
    assert by_id[str(preview)]["source_artifact_id"] == str(table)
    assert by_id[str(table)]["source_artifact_id"] is None


def test_resultados_com_nomes_anulados_trazem_o_nome_generico(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    """Aos 30 dias a retenção anula os nomes (1.7); a resposta não muda de forma."""
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    report, table = publish(factory, account.id, run_id)
    with unit_of_work(factory) as session:
        session.execute(
            update(artifact)
            .where(artifact.c.id.in_([report, table]))
            .values(deleted_at=func.now(), file_name=None)
        )
        session.execute(
            update(run_output).where(run_output.c.run_id == run_id).values(logical_name=None)
        )

    response = client.get(f"{RUNS}/{run_id}/results", headers=account.headers)

    assert response.status_code == 200
    assert [
        (a["logical_name"], a["file_name"], a["availability"]) for a in response.json()["artifacts"]
    ] == [
        (f"output-{table}", f"output-{table}", "expired"),
        (f"report-{report}", f"report-{report}", "expired"),
    ]


def test_publicado_sem_saidas_e_published_true(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(
        factory, account.id, BASE_TIME, status=Status.FAILED, error_code="NO_VALID_OUTPUTS"
    )

    response = client.get(f"{RUNS}/{run_id}/results", headers=account.headers)

    assert response.json() == {"published": True, "expires_at": None, "artifacts": []}


def publish(
    factory: sessionmaker[Session], owner_id: uuid.UUID, run_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    """Grava artefatos e vínculos como a publicação do worker gravaria (posição 1 antes)."""
    ids: dict[ArtifactRole, uuid.UUID] = {}
    with unit_of_work(factory) as session:
        for role in (ArtifactRole.REPORT, ArtifactRole.OUTPUT):
            object_id = session.execute(
                insert(stored_object)
                .values(
                    owner_id=owner_id,
                    storage_key=f"runs/{run_id}/{role}",
                    state="committed",
                    sha256=b"\x00" * 32,
                    size_bytes=1,
                )
                .returning(stored_object.c.id)
            ).scalar_one()
            ids[role] = session.execute(
                insert(artifact)
                .values(
                    owner_id=owner_id,
                    object_id=object_id,
                    role=role,
                    file_name=f"{role}-final.dat",
                    expires_at=BASE_TIME + timedelta(hours=48),
                )
                .returning(artifact.c.id)
            ).scalar_one()
        session.execute(
            insert(run_output),
            [
                {
                    "run_id": run_id,
                    "position": 1,
                    "owner_id": owner_id,
                    "artifact_id": ids[ArtifactRole.REPORT],
                    "logical_name": "report.json",
                },
                {
                    "run_id": run_id,
                    "position": 0,
                    "owner_id": owner_id,
                    "artifact_id": ids[ArtifactRole.OUTPUT],
                    "logical_name": "dados.csv",
                },
            ],
        )
    return ids[ArtifactRole.REPORT], ids[ArtifactRole.OUTPUT]


def publish_preview(
    factory: sessionmaker[Session], owner_id: uuid.UUID, run_id: uuid.UUID, *, of: uuid.UUID
) -> uuid.UUID:
    """Preview da saída `of`, na posição 2, depois do que `publish` grava (ADR 037)."""
    with unit_of_work(factory) as session:
        object_id = session.execute(
            insert(stored_object)
            .values(
                owner_id=owner_id,
                storage_key=f"runs/{run_id}/preview",
                state="committed",
                sha256=b"\x00" * 32,
                size_bytes=1,
            )
            .returning(stored_object.c.id)
        ).scalar_one()
        preview_id: uuid.UUID = session.execute(
            insert(artifact)
            .values(
                owner_id=owner_id,
                object_id=object_id,
                role=ArtifactRole.PREVIEW,
                file_name="dados.csv",
                expires_at=BASE_TIME + timedelta(hours=48),
                source_artifact_id=of,
            )
            .returning(artifact.c.id)
        ).scalar_one()
        session.execute(
            insert(run_output).values(
                run_id=run_id,
                position=2,
                owner_id=owner_id,
                artifact_id=preview_id,
                logical_name="previews/dados.csv",
            )
        )
    return preview_id


def test_openapi_publica_a_variante_do_catalogo(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()

    operation = spec["paths"][RUNS]["post"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    variants = schema["allOf"][1]["oneOf"]
    assert [
        (v["properties"]["recipe_id"]["const"], v["properties"]["recipe_version"]["const"])
        for v in variants
    ] == [
        ("csv-janitor", 1),
        ("csv-janitor", 2),
        ("csv-janitor", 3),
        ("image-forge", 1),
        ("image-forge", 2),
        ("image-forge", 3),
        ("downloads-detox", 1),
        ("downloads-detox", 2),
        ("downloads-detox", 3),
        ("pdf-press", 1),
        ("pdf-press", 2),
        ("pdf-press", 3),
        ("media-mill", 1),
        ("media-mill", 2),
        ("media-mill", 3),
    ]
    assert schema["unevaluatedProperties"] is False
    assert operation["operationId"] == "createRun"


def test_openapi_publica_os_papeis_de_artefato(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    assert schemas["ArtifactRole"]["enum"] == [
        "output",
        "report",
        "manifest",
        "package",
        "preview",
        "source_preview",
    ]


# Imagem do executor


def test_execucao_aceita_fixa_a_imagem_do_executor_da_configuracao(
    db_settings: Settings, tmp_path: Path, storage: FileStorage
) -> None:
    settings = db_settings.model_copy(
        update={
            "storage_root": tmp_path / "storage",
            "runner": "executor_ctl",
            "executor_image": EXECUTOR_IMAGE,
        }
    )
    app = create_app(settings)
    prepare_database(settings, app.state.engine)
    factory: sessionmaker[Session] = app.state.session_factory
    account = Account(factory)
    # O lifespan do cliente descarta o engine na saída: a leitura fica dentro do bloco.
    with TestClient(app) as client, factory() as session:
        created = create_run(client, factory, storage, account)
        pinned = session.execute(
            select(run.c.executor_digest).where(run.c.id == uuid.UUID(created["id"]))
        ).scalar_one()

    assert pinned == EXECUTOR_IMAGE


def test_api_em_producao_nao_sobe_sem_o_executor_ctl() -> None:
    settings = Settings(
        environment="production",
        db_port=1,
        cursor_secret=SecretStr("s" * 32),
        user_hash_secret=SecretStr("u" * 32),
        runner="local",
    )

    with pytest.raises(ExecutorConfigError, match="GS_RUNNER=executor_ctl"):
        create_app(settings)


def test_api_em_producao_nao_sobe_sem_a_imagem_do_executor() -> None:
    settings = Settings(
        environment="production",
        db_port=1,
        cursor_secret=SecretStr("s" * 32),
        user_hash_secret=SecretStr("u" * 32),
        runner="executor_ctl",
    )

    with pytest.raises(ExecutorConfigError, match="GS_EXECUTOR_IMAGE"):
        create_app(settings)


# Detalhe por item, parâmetros e disponibilidade dos resultados (1.1, 2.2)


def with_items(
    factory: sessionmaker[Session],
    storage: FileStorage,
    owner: uuid.UUID,
    run_id: uuid.UUID,
    rows: list[dict[str, Any]],
) -> list[uuid.UUID]:
    uploads = ready_inputs(factory, storage, owner, len(rows))
    with unit_of_work(factory) as session:
        session.execute(
            insert(run_input),
            [
                {
                    "run_id": run_id,
                    "position": i,
                    "owner_id": owner,
                    "upload_id": u,
                    # Todas as linhas com as mesmas chaves: o INSERT em lote usa as da primeira.
                    "outcome": None,
                    "error_code": None,
                    "details": None,
                    **row,
                }
                for i, (u, row) in enumerate(zip(uploads, rows, strict=True))
            ],
        )
        session.execute(
            update(run)
            .where(run.c.id == run_id)
            .values(
                parameters={"trim_columns": ["a"]},
                summary={"inputs": 3, "ok": 1, "rejected": 1, "duplicates": 1, "outputs": 1},
            )
        )
    return uploads


def test_detalhe_traz_rejeicoes_avisos_e_contagens_por_item(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(
        factory, account.id, BASE_TIME, status=Status.SUCCEEDED_WITH_WARNINGS
    )
    ok = {
        "warnings": ["CSV_FORMULA_CELLS"],
        "notices": ["IMAGE_P3_CONVERTED"],
        "counts": {"records_read": 2},
        "duplicate_of": None,
        "formula_cells": {
            "columns": [
                {"name": "valor", "cells": 3},
                {"name": "<b>conta</b>", "cells": 1},
                {"name": None, "cells": 1},
            ],
            "more_columns": 2,
        },
    }
    uploads = with_items(
        factory,
        storage,
        account.id,
        run_id,
        [
            {"outcome": "ok", "details": ok},
            {
                "outcome": "rejected",
                "error_code": "CSV_STRUCTURE_INVALID",
                "details": {"warnings": [], "counts": {}, "duplicate_of": None},
            },
            {"outcome": "ok", "details": {"warnings": [], "counts": {}, "duplicate_of": 0}},
        ],
    )

    body = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()

    assert body.keys() == DETAIL_KEYS
    assert body["parameters"] == {"trim_columns": ["a"]}
    assert body["summary"] == {"inputs": 3, "ok": 1, "rejected": 1, "duplicates": 1, "outputs": 1}
    assert body["items"] == [
        {
            "position": 0,
            "upload_id": str(uploads[0]),
            "original_name": "a.txt",
            "status": "ok",
            "error_code": None,
            "warnings": ["CSV_FORMULA_CELLS"],
            "notices": ["IMAGE_P3_CONVERTED"],
            "counts": {"records_read": 2},
            "duplicate_of": None,
            # Nome de coluna é dado do usuário: sai como texto, sem escapar nem interpretar; a
            # coluna de cabeçalho vazio sai com nome nulo, sem sumir com a contagem.
            "formula_cells": {
                "columns": [
                    {"name": "valor", "cells": 3},
                    {"name": "<b>conta</b>", "cells": 1},
                    {"name": None, "cells": 1},
                ],
                "more_columns": 2,
            },
            "comparison": None,
        },
        {
            "position": 1,
            "upload_id": str(uploads[1]),
            "original_name": "a.txt",
            "status": "rejected",
            "error_code": "CSV_STRUCTURE_INVALID",
            "warnings": [],
            "notices": [],
            "counts": {},
            "duplicate_of": None,
            "formula_cells": None,
            "comparison": None,
        },
        {
            "position": 2,
            "upload_id": str(uploads[2]),
            "original_name": "a.txt",
            "status": "duplicate",
            "error_code": None,
            "warnings": [],
            "notices": [],
            "counts": {},
            "duplicate_of": 0,
            "formula_cells": None,
            "comparison": None,
        },
    ]


IMAGE_COMPARISON = {
    "kind": "image",
    "width_before": 2400,
    "height_before": 1600,
    "width_after": 1200,
    "height_after": 800,
    "format_before": "jpeg",
    "format_after": "png",
    "bytes_before": 900,
    "bytes_after": 300,
}


TABLE_COMPARISON = {"kind": "table", "records_before": 10, "records_after": 7}
PDF_COMPARISON = {
    "kind": "pdf",
    "pages_before": 12,
    "pages_after": 3,
    "bytes_before": None,
    "bytes_after": None,
}
# PDF Press v2 com compressão sem perdas (ADR 070).
COMPRESSED_PDF_COMPARISON = {**PDF_COMPARISON, "bytes_before": 900, "bytes_after": 600}
# Vídeo sem miniatura: o par de dimensões de saída é nulo.
MEDIA_COMPARISON = {
    "kind": "media",
    "width_before": 1920,
    "height_before": 1080,
    "width_after": None,
    "height_after": None,
    "audio_before": "aac",
    "audio_after": "wav",
}
# Media Mill v2 com corte: MP3 e a duração do vídeo e do trecho.
MEDIA_V2_COMPARISON = MEDIA_COMPARISON | {
    "audio_after": "mp3",
    "duration_before_ms": 125_000,
    "duration_after_ms": 1000,
}
NO_DURATION = {"duration_before_ms": None, "duration_after_ms": None}


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (TABLE_COMPARISON, TABLE_COMPARISON),
        (PDF_COMPARISON, PDF_COMPARISON),
        (COMPRESSED_PDF_COMPARISON, COMPRESSED_PDF_COMPARISON),
        (IMAGE_COMPARISON, IMAGE_COMPARISON),
        # Guardada antes da v2, sem as chaves de duração: responde com as duas nulas.
        (MEDIA_COMPARISON, MEDIA_COMPARISON | NO_DURATION),
        (MEDIA_V2_COMPARISON, MEDIA_V2_COMPARISON),
    ],
    ids=["table", "pdf", "pdf-comprimido", "image", "media", "media-v2"],
)
def test_detalhe_traz_a_comparacao_por_item(
    client: TestClient,
    factory: sessionmaker[Session],
    storage: FileStorage,
    stored: dict[str, object],
    expected: dict[str, object],
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    details: dict[str, Any] = {
        "warnings": [],
        "counts": {},
        "duplicate_of": None,
        "comparison": stored,
    }
    with_items(factory, storage, account.id, run_id, [{"outcome": "ok", "details": details}])

    [item] = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()["items"]

    assert item["comparison"] == expected


def test_comparacao_do_pdf_gravada_antes_da_v2_responde_o_tamanho_nulo(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    old_row = {"kind": "pdf", "pages_before": 12, "pages_after": 3}
    details: dict[str, Any] = {
        "warnings": [],
        "counts": {},
        "duplicate_of": None,
        "comparison": old_row,
    }
    with_items(factory, storage, account.id, run_id, [{"outcome": "ok", "details": details}])

    [item] = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()["items"]

    assert item["comparison"] == PDF_COMPARISON


def test_detalhe_sem_comparacao_responde_nulo(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    # Execução de antes da comparação: o detalhe não tem a chave.
    old: dict[str, Any] = {"warnings": [], "counts": {}, "duplicate_of": None}
    retained: dict[str, Any] = {
        "warnings": [],
        "counts": {},
        "duplicate_of": None,
        "comparison": IMAGE_COMPARISON,
    }
    with_items(
        factory,
        storage,
        account.id,
        run_id,
        [
            {"outcome": "ok", "error_code": None, "details": old},
            {"outcome": "ok", "error_code": None, "details": retained},
            {"outcome": "rejected", "error_code": "CSV_STRUCTURE_INVALID", "details": old},
        ],
    )
    # A retenção de 30 dias anula `details` inteiro, com a comparação junto.
    with unit_of_work(factory) as session:
        session.execute(
            update(run_input)
            .where(run_input.c.run_id == run_id, run_input.c.position == 1)
            .values(details=null())
        )

    items = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()["items"]

    assert [item["comparison"] for item in items] == [None, None, None]


def test_comparacao_gravada_fora_da_forma_responde_nulo(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    tampered = {**IMAGE_COMPARISON, "format_before": "a.jpg"}
    details: dict[str, Any] = {
        "warnings": [],
        "counts": {},
        "duplicate_of": None,
        "comparison": tampered,
    }
    with_items(factory, storage, account.id, run_id, [{"outcome": "ok", "details": details}])

    response = client.get(f"{RUNS}/{run_id}", headers=account.headers)

    assert response.status_code == 200
    [item] = response.json()["items"]
    assert item["comparison"] is None
    assert "a.jpg" not in response.text


def test_item_ainda_nao_avaliado_aparece_pendente(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    created = create_run(client, factory, storage, account)

    body = client.get(f"{RUNS}/{created['id']}", headers=account.headers).json()

    [item] = body["items"]
    assert item.keys() == ITEM_KEYS
    assert (item["status"], item["warnings"], item["counts"]) == ("pending", [], {})
    assert item["formula_cells"] is None
    assert body["summary"] is None


def test_detalhe_ignora_codigos_e_contagens_fora_da_allowlist(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    tampered = {
        "warnings": ["CSV_FORMULA_CELLS", "Ana Souza <ana@x.com>"],
        "notices": ["ana@x.com"],
        "counts": {"records_read": 1, "Ana Souza": 7, "written": "3"},
        "duplicate_of": None,
        "original_name": "salarios-ana.csv",
        "formula_cells": {"columns": [{"name": "Ana", "cells": "7"}], "more_columns": 0},
    }
    # O `error_code` do item fora do catálogo o próprio banco recusa (migração 0022; teste em
    # `test_schema_constraints.py`); aqui só os detalhes chegam adulterados.
    with_items(
        factory,
        storage,
        account.id,
        run_id,
        [{"outcome": "rejected", "error_code": "CSV_STRUCTURE_INVALID", "details": tampered}],
    )

    response = client.get(f"{RUNS}/{run_id}", headers=account.headers)

    [item] = response.json()["items"]
    assert item["warnings"] == ["CSV_FORMULA_CELLS"]
    assert item["notices"] == []
    assert item["counts"] == {"records_read": 1}
    assert item["error_code"] == "CSV_STRUCTURE_INVALID"
    assert item["formula_cells"] is None
    assert "ana" not in response.text.lower()


def test_listagem_traz_parametros_e_validade_dos_resultados_sem_itens(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    publish(factory, account.id, run_id)

    [listed] = client.get(RUNS, headers=account.headers).json()["data"]

    assert listed.keys() == RUN_KEYS
    assert listed["parameters"] == {}
    # `publish` vence em BASE_TIME + 48 h, que já passou: nada disponível.
    assert listed["results_expire_at"] is None


def test_resultados_excluidos_deixam_a_validade_nula(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    publish(factory, account.id, run_id)
    with unit_of_work(factory) as session:
        session.execute(update(artifact).values(deleted_at=BASE_TIME))

    body = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()

    assert body["results_expire_at"] is None


def test_resultados_trazem_a_disponibilidade_de_cada_artefato(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    report, table = publish(factory, account.id, run_id)
    with unit_of_work(factory) as session:
        session.execute(update(artifact).where(artifact.c.id == table).values(deleted_at=BASE_TIME))
        session.execute(
            update(artifact)
            .where(artifact.c.id == report)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )

    artifacts = client.get(f"{RUNS}/{run_id}/results", headers=account.headers).json()["artifacts"]

    assert [a["availability"] for a in artifacts] == ["deleted", "expired"]


def test_com_um_artefato_excluido_e_outro_disponivel_a_validade_e_a_do_disponivel(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    report, table = publish(factory, account.id, run_id)
    with unit_of_work(factory) as session:
        # O excluído venceria antes; se contasse, a validade anunciada seria a dele.
        session.execute(
            update(artifact)
            .where(artifact.c.id == table)
            .values(expires_at=datetime(2098, 1, 1, tzinfo=UTC), deleted_at=BASE_TIME)
        )
        session.execute(
            update(artifact)
            .where(artifact.c.id == report)
            .values(expires_at=datetime(2099, 1, 1, tzinfo=UTC))
        )

    detail = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()
    results = client.get(f"{RUNS}/{run_id}/results", headers=account.headers).json()

    assert detail["results_expire_at"] == "2099-01-01T00:00:00Z"
    assert results["expires_at"] == "2099-01-01T00:00:00Z"
    assert [a["availability"] for a in results["artifacts"]] == ["deleted", "available"]


def test_item_mostra_o_nome_original_do_upload(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    created = create_run(client, factory, storage, account)

    [item] = client.get(f"{RUNS}/{created['id']}", headers=account.headers).json()["items"]

    assert item["original_name"] == "a.txt"


def test_resultados_vencidos_deixam_a_validade_nula_antes_da_manutencao(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    # `publish` vence em BASE_TIME + 48 h, já passado; a manutenção ainda não marcou nada.
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    publish(factory, account.id, run_id)

    body = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()

    assert body["results_expire_at"] is None


def test_resultados_dentro_do_prazo_trazem_a_validade(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    run_id = insert_finished_run(factory, account.id, BASE_TIME)
    publish(factory, account.id, run_id)
    later = datetime(2099, 1, 1, tzinfo=UTC)
    with unit_of_work(factory) as session:
        session.execute(update(artifact).values(expires_at=later))

    body = client.get(f"{RUNS}/{run_id}", headers=account.headers).json()

    assert body["results_expire_at"] == "2099-01-01T00:00:00Z"


def test_contagens_finais_so_aparecem_em_execucao_terminal(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    created = create_run(client, factory, storage, account)
    with unit_of_work(factory) as session:
        session.execute(
            update(run)
            .where(run.c.id == uuid.UUID(created["id"]))
            .values(summary={"inputs": 1, "ok": 1, "rejected": 0, "duplicates": 0, "outputs": 1})
        )

    body = client.get(f"{RUNS}/{created['id']}", headers=account.headers).json()

    assert body["summary"] is None
