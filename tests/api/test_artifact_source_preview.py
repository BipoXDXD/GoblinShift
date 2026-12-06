"""`GET /api/v1/artifacts/{id}/source-preview`: cabeçalhos de 3.6, BOLA 404 e isolamento."""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.entrypoints.api.wide_event import RateLimitClass, rate_limit_class
from goblinshift.entrypoints.openapi_export import render_openapi
from goblinshift.files.artifacts import (
    commit_candidate,
    create_candidate_object,
    open_preview,
    open_source_preview,
    publish_artifact,
)
from goblinshift.files.errors import ArtifactNotFoundError
from goblinshift.files.states import ArtifactRole
from goblinshift.files.tables import artifact
from goblinshift.platform.db import unit_of_work
from tests.api.files_support import (
    OPEN_FAILURES,
    STORAGE_RETRY_AFTER,
    fail_object_open,
    new_account,
    open_uses,
    publish,
    storage_of,
)
from tests.api.support import assert_problem
from tests.files.support import create_attempt

ARTIFACTS = "/api/v1/artifacts"
JPEG = b"\xff\xd8\xff\xe0" + b"before" * 8
AFTER_JPEG = b"\xff\xd8\xff\xe0" + b"after" * 8
PROTECTION = {
    "x-content-type-options": "nosniff",
    "content-security-policy": "default-src 'none'; sandbox",
    "cross-origin-resource-policy": "same-origin",
    "cache-control": "no-store",
}


def _publish_with_role(
    app: FastAPI,
    owner: uuid.UUID,
    content: bytes,
    file_name: str,
    role: ArtifactRole,
    *,
    source_artifact_id: uuid.UUID | None = None,
) -> uuid.UUID:
    factory: sessionmaker[Session] = app.state.session_factory
    run_id, attempt_id = create_attempt(factory, owner)
    with unit_of_work(factory) as session:
        candidate = create_candidate_object(session, owner, run_id, attempt_id, 1)
    sha256, size = storage_of(app).create_exclusive(
        candidate.storage_key, [content], max_bytes=len(content)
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


def _with_source_preview(
    app: FastAPI, owner: uuid.UUID, content: bytes = JPEG
) -> tuple[uuid.UUID, uuid.UUID]:
    source = publish(app, owner, b"saida", "images/foto.png")
    source_preview = _publish_with_role(
        app,
        owner,
        content,
        "previews/foto-before.jpg",
        ArtifactRole.SOURCE_PREVIEW,
        source_artifact_id=source,
    )
    return source, source_preview


def test_contrato_openapi_e_classe_de_taxa_de_source_preview(offline_client: TestClient) -> None:
    import json

    spec = json.loads(render_openapi())
    op = spec["paths"]["/api/v1/artifacts/{artifact_id}/source-preview"]["get"]
    assert op["operationId"] == "getArtifactSourcePreview"
    assert op["responses"]["200"]["content"] == {
        "image/jpeg": {"schema": {"type": "string", "format": "binary"}}
    }
    assert {"404", "410"} <= op["responses"].keys()
    assert (
        rate_limit_class("GET", "/api/v1/artifacts/{artifact_id}/source-preview")
        is RateLimitClass.READ
    )
    assert "source_preview" in spec["components"]["schemas"]["ArtifactRole"]["enum"]


def test_source_preview_sem_credencial_responde_401(offline_client: TestClient) -> None:
    response = offline_client.get(f"{ARTIFACTS}/{uuid.uuid4()}/source-preview")

    assert_problem(response, 401, "AUTHENTICATION_REQUIRED")


@pytest.mark.integration
def test_source_preview_retorna_jpeg_e_cabecalhos_de_protecao(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    source, _ = _with_source_preview(app, owner)

    response = client.get(f"{ARTIFACTS}/{source}/source-preview", headers=auth)

    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["content-length"] == str(len(JPEG))
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="foto-before.jpg"'
    )
    assert {key: response.headers[key] for key in PROTECTION} == PROTECTION
    assert open_uses(factory) == 0


@pytest.mark.integration
def test_open_preview_e_open_source_preview_sao_estritamente_isolados(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    source = publish(app, owner, b"saida", "images/foto.png")
    preview_only = publish(app, owner, AFTER_JPEG, "previews/foto.jpg", preview_of=source)

    # Só existe `preview`: `open_source_preview` e `/source-preview` respondem 404.
    with factory() as session, pytest.raises(ArtifactNotFoundError):
        open_source_preview(session, owner_id=owner, artifact_id=source)
    assert_problem(
        client.get(f"{ARTIFACTS}/{source}/source-preview", headers=auth), 404, "NOT_FOUND"
    )
    assert client.get(f"{ARTIFACTS}/{source}/preview", headers=auth).content == AFTER_JPEG

    # Só existe `source_preview` noutra saída: `open_preview` e `/preview` respondem 404.
    only_before_source, _ = _with_source_preview(app, owner)
    with factory() as session, pytest.raises(ArtifactNotFoundError):
        open_preview(session, owner, only_before_source)
    assert_problem(
        client.get(f"{ARTIFACTS}/{only_before_source}/preview", headers=auth), 404, "NOT_FOUND"
    )
    assert (
        client.get(f"{ARTIFACTS}/{only_before_source}/source-preview", headers=auth).content == JPEG
    )

    # Pedir `/source-preview` pelo próprio ID do preview também responde 404.
    assert_problem(
        client.get(f"{ARTIFACTS}/{preview_only}/source-preview", headers=auth), 404, "NOT_FOUND"
    )


@pytest.mark.integration
def test_artefato_sem_source_preview_responde_404(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    source = publish(app, owner, b"saida", "images/foto.png")

    response = client.get(f"{ARTIFACTS}/{source}/source-preview", headers=auth)

    assert_problem(response, 404, "NOT_FOUND")


@pytest.mark.integration
def test_source_preview_de_outra_conta_responde_404_bola(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, _ = new_account(factory)
    source, _ = _with_source_preview(app, owner)
    _, attacker = new_account(factory)

    response = client.get(f"{ARTIFACTS}/{source}/source-preview", headers=attacker)

    assert_problem(response, 404, "NOT_FOUND")
    assert b"before" not in response.content
    assert open_uses(factory) == 0


@pytest.mark.integration
def test_source_preview_ou_origem_excluido_ou_vencido_responde_410(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    owner, auth = new_account(factory)
    source, source_preview = _with_source_preview(app, owner)
    with unit_of_work(factory) as session:
        session.execute(
            update(artifact)
            .where(artifact.c.id == source_preview)
            .values(deleted_at=artifact.c.created_at)
        )

    assert_problem(client.get(f"{ARTIFACTS}/{source}/source-preview", headers=auth), 410, "GONE")

    source2, _ = _with_source_preview(app, owner)
    with unit_of_work(factory) as session:
        session.execute(
            update(artifact).where(artifact.c.id == source2).values(expires_at=func.now())
        )

    assert_problem(client.get(f"{ARTIFACTS}/{source2}/source-preview", headers=auth), 410, "GONE")
    assert open_uses(factory) == 0


@pytest.mark.integration
@pytest.mark.parametrize(("code", "status", "problem"), OPEN_FAILURES)
def test_erro_ao_abrir_source_preview_responde_503_ou_410(
    app: FastAPI,
    client: TestClient,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    status: int,
    problem: str,
) -> None:
    owner, auth = new_account(factory)
    source, _ = _with_source_preview(app, owner)
    fail_object_open(monkeypatch, code)

    response = client.get(f"{ARTIFACTS}/{source}/source-preview", headers=auth)

    assert_problem(response, status, problem)
    if status == 503:
        assert response.headers["retry-after"] == STORAGE_RETRY_AFTER
    assert open_uses(factory) == 0
