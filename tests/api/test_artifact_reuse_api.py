"""Contrato HTTP e integração de `POST /api/v1/artifacts/{artifact_id}/reuse` (ADR 007)."""

import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.capacity.tables import resource_reservation
from goblinshift.entrypoints.api.wide_event import RateLimitClass, rate_limit_class
from goblinshift.entrypoints.openapi_export import render_openapi
from goblinshift.files import uploads as uploads_module
from goblinshift.files.artifacts import commit_candidate, create_candidate_object, publish_artifact
from goblinshift.files.states import ArtifactRole, ObjectState
from goblinshift.files.tables import artifact, stored_object, upload
from goblinshift.identity import Scope
from goblinshift.identity.keys import generate_key
from goblinshift.platform.db import unit_of_work
from tests.api.files_support import (
    UPLOADS,
    bearer,
    create_upload,
    new_account,
    publish,
    send_content,
    storage_of,
)
from tests.api.support import assert_problem
from tests.api.test_uploads_idempotency import wait_for_lock_waiter
from tests.files.support import create_attempt
from tests.identity.support import new_key, new_user

REUSE_PATH = "/api/v1/artifacts/{artifact_id}/reuse"
DETAIL_KEYS = {
    "id",
    "name",
    "size",
    "state",
    "availability",
    "sha256",
    "created_at",
    "ready_at",
    "expires_at",
}


def _reuse_url(artifact_id: uuid.UUID | str) -> str:
    return f"/api/v1/artifacts/{artifact_id}/reuse"


def _publish_role(
    app: FastAPI,
    owner: uuid.UUID,
    role: ArtifactRole,
    content: bytes = b"dados",
    file_name: str = "saida.csv",
    *,
    source_artifact_id: uuid.UUID | None = None,
) -> uuid.UUID:
    factory: sessionmaker[Session] = app.state.session_factory
    run_id, attempt_id = create_attempt(factory, owner)
    with unit_of_work(factory) as session:
        candidate = create_candidate_object(session, owner, run_id, attempt_id, 1)
    sha256, size = storage_of(app).create_exclusive(
        candidate.storage_key, [content], max_bytes=max(len(content), 1)
    )
    with unit_of_work(factory) as session:
        commit_candidate(session, owner, candidate.object_id, sha256, size)
        return publish_artifact(
            session,
            owner,
            candidate.object_id,
            role,
            file_name,
            source_artifact_id=source_artifact_id,
        ).id


def _reserved_bytes(client: TestClient, auth: dict[str, str]) -> int:
    reserved: int = client.get("/api/v1/me", headers=auth).json()["usage"]["storage_reserved_bytes"]
    return reserved


# --- Contrato OpenAPI, wide_event e 503 sem Docker ----------------------------------------------


def test_openapi_publica_operacao_escopo_corpo_opcional_e_problemas() -> None:
    spec: dict[str, Any] = json.loads(render_openapi())
    operation = spec["paths"][REUSE_PATH]["post"]

    assert operation["operationId"] == "reuseArtifactAsUpload"
    assert "201" in operation["responses"]
    assert operation["requestBody"]["required"] is False
    param_names = [param["name"] for param in operation["parameters"]]
    assert "Idempotency-Key" in param_names

    for status in ("400", "401", "403", "404", "409", "413", "415", "422", "429", "500", "503"):
        response_spec = operation["responses"][status]
        assert response_spec["content"] == {
            "application/problem+json": {"schema": {"$ref": "#/components/schemas/ProblemDetails"}}
        }, status
    for status in ("429", "503"):
        assert operation["responses"][status]["headers"]["Retry-After"] == {
            "description": "Segundos até poder repetir a requisição.",
            "required": True,
            "schema": {"type": "string", "pattern": "^[0-9]+$"},
        }


def test_wide_event_classifica_reuse_como_command() -> None:
    assert rate_limit_class("POST", REUSE_PATH) is RateLimitClass.COMMAND


def test_banco_indisponivel_responde_503_problem_details_com_retry_after(
    offline_client: TestClient,
) -> None:
    token = generate_key().token

    response = offline_client.post(
        _reuse_url(uuid.uuid4()), headers={"Authorization": f"Bearer {token}"}
    )

    assert_problem(response, 503, "SERVICE_UNAVAILABLE")
    assert response.headers["Retry-After"] == "5"


def test_sem_credencial_responde_401_problem_details(offline_client: TestClient) -> None:
    response = offline_client.post(_reuse_url(uuid.uuid4()))

    assert_problem(response, 401, "AUTHENTICATION_REQUIRED")


# --- Integração HTTP com PostgreSQL real ------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("body_kwargs", [{}, {"json": {}}, {"json": {"filename": None}}])
def test_reuse_sem_corpo_ou_vazio_cria_upload_ready_201(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session], body_kwargs: dict[str, Any]
) -> None:
    owner, auth = new_account(factory)
    content = b"a,b\n1,2\n"
    artifact_id = publish(app, owner, content, file_name="images/saida.csv")

    response = client.post(_reuse_url(artifact_id), headers=auth, **body_kwargs)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body.keys() == DETAIL_KEYS
    assert body["name"] == "saida.csv"
    assert body["size"] == len(content)
    assert body["state"] == "ready"
    assert body["availability"] == "available"
    assert body["sha256"] == hashlib.sha256(content).hexdigest()
    assert body["ready_at"] is not None
    assert response.headers["Location"] == f"{UPLOADS}/{body['id']}"

    details = client.get(f"{UPLOADS}/{body['id']}", headers=auth)
    assert details.status_code == 200
    assert details.json()["id"] == body["id"]


@pytest.mark.integration
def test_reuse_com_filename_override_e_execucao_subsequente(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    artifact_id = publish(app, owner, b"col\n1\n", file_name="saida.csv")

    reused = client.post(
        _reuse_url(artifact_id), json={"filename": "entrada-nova.csv"}, headers=auth
    )

    assert reused.status_code == 201, reused.text
    upload_id = reused.json()["id"]
    assert reused.json()["name"] == "entrada-nova.csv"

    run_resp = client.post(
        "/api/v1/runs",
        json={
            "recipe_id": "csv-janitor",
            "recipe_version": 1,
            "input_upload_ids": [upload_id],
            "parameters": {},
        },
        headers={**auth, "Idempotency-Key": "run-reused-upload-1234"},
    )
    assert run_resp.status_code == 202, run_resp.text


@pytest.mark.integration
def test_reuse_detox_reuso_duplo_e_exclusao_cruzada_adr_007(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    item = create_upload(client, auth, name="origem.bin", size=7)
    send_content(client, auth, item, b"1234567")
    with factory() as session:
        object_id = session.execute(
            select(upload.c.object_id).where(upload.c.id == uuid.UUID(item["id"]))
        ).scalar_one()
    with unit_of_work(factory) as session:
        detox_artifact = publish_artifact(
            session, owner, object_id, ArtifactRole.OUTPUT, "detox.bin"
        ).id
    reserved_before = _reserved_bytes(client, auth)

    first = client.post(_reuse_url(detox_artifact), headers=auth)
    second = client.post(_reuse_url(detox_artifact), json={"filename": "copia.bin"}, headers=auth)

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert first.json()["id"] != second.json()["id"]
    assert _reserved_bytes(client, auth) == reserved_before
    with factory() as session:
        res_count = session.execute(
            select(func.count())
            .select_from(resource_reservation)
            .where(
                resource_reservation.c.holder_kind == "object",
                resource_reservation.c.holder_id == object_id,
                resource_reservation.c.released_at.is_(None),
            )
        ).scalar_one()
    assert res_count == 1

    # Excluir o artefato não quebra os uploads reutilizados.
    with unit_of_work(factory) as session:
        session.execute(
            update(artifact).where(artifact.c.id == detox_artifact).values(deleted_at=func.now())
        )
    assert client.get(f"{UPLOADS}/{first.json()['id']}", headers=auth).json()["availability"] == (
        "available"
    )

    # Excluir um upload reutilizado mantém o outro disponível e um artefato separado legível.
    art_other = publish(app, owner, b"xyz", file_name="out.txt")
    reused_other = client.post(_reuse_url(art_other), headers=auth).json()["id"]
    assert client.delete(f"{UPLOADS}/{reused_other}", headers=auth).status_code == 202
    assert client.get(f"/api/v1/artifacts/{art_other}/download", headers=auth).status_code == 200


@pytest.mark.integration
@pytest.mark.parametrize(
    "scopes",
    [
        pytest.param(frozenset({Scope.FILES_READ}), id="sem-files-write"),
        pytest.param(frozenset({Scope.FILES_WRITE}), id="sem-files-read"),
    ],
)
def test_escopo_ausente_responde_403(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session], scopes: frozenset[Scope]
) -> None:
    owner = new_user(factory)
    artifact_id = publish(app, owner, b"x")
    auth = bearer(new_key(factory, owner, scopes=scopes).token)

    response = client.post(_reuse_url(artifact_id), headers=auth)

    assert_problem(response, 403, "INSUFFICIENT_SCOPE")


@pytest.mark.integration
def test_bola_e_artefato_desconhecido_respondem_404(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, _ = new_account(factory)
    _, other_auth = new_account(factory)
    artifact_id = publish(app, owner, b"segredo")

    for target in (artifact_id, uuid.uuid4()):
        response = client.post(_reuse_url(target), headers=other_auth)
        assert_problem(response, 404, "NOT_FOUND")


@pytest.mark.integration
@pytest.mark.parametrize(
    "role",
    [
        ArtifactRole.PREVIEW,
        ArtifactRole.SOURCE_PREVIEW,
        ArtifactRole.REPORT,
        ArtifactRole.MANIFEST,
        ArtifactRole.PACKAGE,
    ],
)
def test_artefato_nao_output_responde_409(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session], role: ArtifactRole
) -> None:
    owner, auth = new_account(factory)
    source_id: uuid.UUID | None = None
    if role in (ArtifactRole.PREVIEW, ArtifactRole.SOURCE_PREVIEW):
        source_id = publish(app, owner, b"orig")
    artifact_id = _publish_role(app, owner, role, source_artifact_id=source_id)

    response = client.post(_reuse_url(artifact_id), headers=auth)

    assert_problem(response, 409, "STATE_CONFLICT")


@pytest.mark.integration
@pytest.mark.parametrize(
    "change",
    [
        {"deleted_at": func.now()},
        {"expires_at": func.now() - timedelta(seconds=1)},
    ],
)
def test_artefato_excluido_ou_expirado_responde_409(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session], change: dict[str, object]
) -> None:
    owner, auth = new_account(factory)
    artifact_id = publish(app, owner, b"x")
    with unit_of_work(factory) as session:
        session.execute(update(artifact).where(artifact.c.id == artifact_id).values(**change))

    response = client.post(_reuse_url(artifact_id), headers=auth)

    assert_problem(response, 409, "STATE_CONFLICT")


@pytest.mark.integration
@pytest.mark.parametrize(
    "obj_state",
    [ObjectState.DELETE_REQUESTED, ObjectState.DELETED, ObjectState.MISSING],
)
def test_objeto_indisponivel_responde_409(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session], obj_state: ObjectState
) -> None:
    owner, auth = new_account(factory)
    artifact_id = publish(app, owner, b"x")
    with unit_of_work(factory) as session:
        object_id = session.execute(
            select(artifact.c.object_id).where(artifact.c.id == artifact_id)
        ).scalar_one()
        session.execute(
            update(stored_object)
            .where(stored_object.c.id == object_id)
            .values(state=obj_state.value)
        )

    response = client.post(_reuse_url(artifact_id), headers=auth)

    assert_problem(response, 409, "STATE_CONFLICT")


@pytest.mark.integration
def test_validacao_de_corpo_json_e_limites(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    artifact_id = publish(app, owner, b"x")
    url = _reuse_url(artifact_id)

    extra = client.post(url, json={"owner_id": "x"}, headers=auth)
    problem = assert_problem(extra, 422, "VALIDATION_FAILED")
    assert ("body", "extra_forbidden") in [(e["field"], e["code"]) for e in problem["errors"]]

    for bad in ("", "x" * 256, "../x", ".", "a/b"):
        invalid = client.post(url, json={"filename": bad}, headers=auth)
        assert_problem(invalid, 422, "VALIDATION_FAILED")

    bad_json = client.post(url, content=b"{", headers={**auth, "Content-Type": "application/json"})
    assert_problem(bad_json, 400, "JSON_INVALID")

    wrong_type = client.post(url, content=b"abc", headers={**auth, "Content-Type": "text/plain"})
    assert_problem(wrong_type, 415, "UNSUPPORTED_MEDIA_TYPE")


@pytest.mark.integration
def test_idempotency_key_replay_conflito_e_em_andamento(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    art_1 = publish(app, owner, b"1")
    art_2 = publish(app, owner, b"2")
    key = "k" * 16

    bad_key = client.post(_reuse_url(art_1), headers={**auth, "Idempotency-Key": "curta"})
    assert_problem(bad_key, 400, "IDEMPOTENCY_KEY_INVALID")

    first = client.post(
        _reuse_url(art_1), json={"filename": "a.csv"}, headers={**auth, "Idempotency-Key": key}
    )
    replay = client.post(
        _reuse_url(art_1), json={"filename": "a.csv"}, headers={**auth, "Idempotency-Key": key}
    )
    assert first.status_code == replay.status_code == 201
    assert "Idempotency-Replayed" not in first.headers
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json()["id"] == first.json()["id"]

    diff_name = client.post(
        _reuse_url(art_1), json={"filename": "b.csv"}, headers={**auth, "Idempotency-Key": key}
    )
    assert_problem(diff_name, 422, "IDEMPOTENCY_KEY_REUSED")

    diff_art = client.post(
        _reuse_url(art_2), json={"filename": "a.csv"}, headers={**auth, "Idempotency-Key": key}
    )
    assert_problem(diff_art, 422, "IDEMPOTENCY_KEY_REUSED")

    # Simula pedido em andamento segurando o lock do artefato enquanto outro pedido chega.
    in_flight_key = "m" * 16
    engine: Engine = app.state.engine
    with engine.connect() as blocker, ThreadPoolExecutor(max_workers=1) as pool:
        blocker.execute(select(artifact.c.id).where(artifact.c.id == art_2).with_for_update())
        original = pool.submit(
            client.post,
            _reuse_url(art_2),
            headers={**auth, "Idempotency-Key": in_flight_key},
        )
        wait_for_lock_waiter(engine)
        in_progress = client.post(
            _reuse_url(art_2), headers={**auth, "Idempotency-Key": in_flight_key}
        )
        blocker.rollback()
        finished = original.result()

    assert_problem(in_progress, 409, "IDEMPOTENCY_IN_PROGRESS")
    assert in_progress.headers["Retry-After"] == "1"
    assert finished.status_code == 201


@pytest.mark.integration
def test_teto_de_uploads_vivos_responde_429_com_retry_after(
    app: FastAPI,
    client: TestClient,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, auth = new_account(factory)
    art_1 = publish(app, owner, b"1")
    art_2 = publish(app, owner, b"2")
    monkeypatch.setattr(uploads_module, "MAX_LIVE_UPLOADS_PER_ACCOUNT", 1)

    first = client.post(_reuse_url(art_1), headers=auth)
    limited = client.post(_reuse_url(art_2), headers=auth)

    assert first.status_code == 201
    assert_problem(limited, 429, "QUOTA_EXCEEDED")
    assert int(limited.headers["Retry-After"]) >= 60
