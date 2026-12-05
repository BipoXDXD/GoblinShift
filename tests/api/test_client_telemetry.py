"""Contrato fechado e ingestão real de relatos auxiliares por sessão/CSRF."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError
from sqlalchemy import select
from starlette.requests import Request
from starlette.types import Message

from goblinshift.entrypoints.api import telemetry_client
from goblinshift.entrypoints.api.dependencies import current_time
from goblinshift.entrypoints.api.json_command import read_command_body
from goblinshift.entrypoints.api.problems import ApiProblem, ProblemCode
from goblinshift.entrypoints.api.telemetry_client import (
    ClientTelemetryBatch,
    emit_client_observations,
)
from goblinshift.runs.lifecycle import ErrorCode, Status
from goblinshift.runs.tables import run
from tests.api.session_support import open_session, session_headers
from tests.api.test_wide_event import Traced
from tests.api.test_wide_event import traced as traced
from tests.identity.support import mark_blocked, new_key, new_user
from tests.runs.support import insert_finished_run

PATH = "/api/v1/telemetry/client"
NOW = datetime(2026, 12, 4, 12, 0, 15, tzinfo=UTC)
CANARY = "PRIVATE-CLIENT-CANARY"


def event(**updates: object) -> dict[str, Any]:
    return {
        "stage": "processing",
        "outcome": "success",
        "duration_ms": 120,
        "observation": "complete",
        **updates,
    }


def payload(*events: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "events": list(events) or [event()]}


def validate(body: dict[str, Any]) -> ClientTelemetryBatch:
    return ClientTelemetryBatch.model_validate_json(json.dumps(body), strict=True)


@pytest.mark.parametrize(
    "change",
    [
        {"duration_ms": True},
        {"duration_ms": "12"},
        {"duration_ms": -1},
        {"duration_ms": 86_400_001},
        {"stage": "unknown"},
        {"main": True},
        {"user.hash": CANARY},
        {"error.message": CANARY},
        {"error_code": CANARY},
        {"outcome": "technical_failure"},
        {"failure_kind": "network"},
        {"outcome": "observation_ended", "observation": "complete"},
        {"outcome": "observation_ended", "observation": "partial", "error_code": "UNKNOWN"},
        {"outcome": "download_started", "observation": "partial", "duration_ms": 0},
    ],
)
def test_modelo_recusa_coercao_e_campos_fora_do_contrato(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        validate(payload(event(**change)))


@pytest.mark.parametrize("version", [True, "1", 1.0, 2])
def test_versao_e_inteiro_literal(version: object) -> None:
    with pytest.raises(ValidationError):
        validate({**payload(), "version": version})


@pytest.mark.parametrize("count", [0, 9])
def test_lote_tem_entre_um_e_oito_eventos(count: int) -> None:
    with pytest.raises(ValidationError):
        validate({"version": 1, "events": [event()] * count})


def test_observation_ended_e_download_started_validos() -> None:
    batch = validate(
        payload(
            event(outcome="observation_ended", observation="partial", duration_ms=86_400_000),
            event(stage="result", outcome="download_started", observation="partial", duration_ms=0),
            event(outcome="technical_failure", failure_kind="network", error_code="UNKNOWN"),
        )
    )
    assert len(batch.events) == 3


@pytest.mark.parametrize("declared_length", [None, b"1", b"99999"])
@pytest.mark.parametrize("size", [4096, 4097])
def test_leitor_conta_chunks_sem_confiar_em_content_length(
    declared_length: bytes | None, size: int
) -> None:
    body = json.dumps(payload()).encode()
    body += b" " * (size - len(body))
    chunks = iter((body[:37], body[37:2048], body[2048:]))

    async def receive() -> Message:
        chunk = next(chunks, None)
        return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}

    headers = [(b"content-type", b"application/json")]
    if declared_length is not None:
        headers.append((b"content-length", declared_length))
    request = Request({"type": "http", "headers": headers}, receive)
    if size == 4096:
        assert asyncio.run(read_command_body(request, max_bytes=4096)) == body
    else:
        with pytest.raises(ApiProblem) as error:
            asyncio.run(read_command_body(request, max_bytes=4096))
        assert error.value.code is ProblemCode.BODY_TOO_LARGE


def test_emissor_preserva_relato_separado_do_contexto_servidor() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    request_id, run_id = uuid4(), uuid4()
    batch = validate(payload(event(request_id=str(request_id), run_id=str(run_id))))
    try:
        emit_client_observations(provider.get_tracer(__name__), batch, user_hash="server-hash")
        (span,) = exporter.get_finished_spans()
        assert span.name == "client.observation"
        assert span.attributes == {
            "main": False,
            "service.role": "api",
            "event.kind": "client_observation",
            "user.hash": "server-hash",
            "run_id": str(run_id),
            "client.stage": "processing",
            "client.outcome": "success",
            "client.duration_ms": 120,
            "client.observation": "complete",
            "client.reported_request_id": str(request_id),
        }
        assert not span.links
    finally:
        provider.shutdown()


def auth(traced: Traced, owner: UUID | None = None) -> tuple[UUID, dict[str, str]]:
    traced.app.dependency_overrides[current_time] = lambda: NOW
    owner = owner or new_user(traced.factory)
    headers = session_headers(traced.app, open_session(traced.app, owner, now=NOW))
    traced.clear()
    return owner, headers


def observations(traced: Traced) -> list[dict[str, Any]]:
    return [dict(s.attributes or {}) for s in traced.spans() if s.name == "client.observation"]


@pytest.mark.integration
class TestSessionTelemetry:
    def test_bytes_4096_aceitos_4097_recusados(self, traced: Traced) -> None:
        _, headers = auth(traced)
        for size, status in [(4096, 204), (4097, 413)]:
            traced.clear()
            body = json.dumps(payload()).encode()
            body += b" " * (size - len(body))
            response = traced.client.post(
                PATH,
                content=body,
                headers={**headers, "Content-Type": "application/json", "Content-Length": "1"},
            )
            assert response.status_code == status, response.text
            assert len(observations(traced)) == (1 if status == 204 else 0)
            if status == 204:
                assert response.content == b""

    @pytest.mark.parametrize(
        ("body", "content_type", "status"),
        [
            (b'{"version":1,"version":1,"events":[]}', "application/json", 400),
            (b'{"version":1,"events":[],"bad":NaN}', "application/json", 400),
            (b'{"version":1,"events":[],"bad":Infinity}', "application/json", 400),
            (b"{bad", "application/json", 400),
            (b"{}", "text/plain", 415),
            (
                json.dumps(payload(event(**{"error.message": CANARY}))).encode(),
                "application/json",
                422,
            ),
            (
                json.dumps({**payload(), CANARY: {"nested": CANARY}}).encode(),
                "application/json",
                422,
            ),
        ],
    )
    def test_json_e_extra_aninhado_sem_eco(
        self,
        traced: Traced,
        caplog: pytest.LogCaptureFixture,
        body: bytes,
        content_type: str,
        status: int,
    ) -> None:
        _, headers = auth(traced)
        response = traced.client.post(
            PATH, content=body, headers={**headers, "Content-Type": content_type}
        )
        assert response.status_code == status
        assert observations(traced) == []
        assert CANARY not in response.text + caplog.text + str(
            [s.attributes for s in traced.spans()]
        )

    def test_sessao_csrf_e_ownership(self, traced: Traced) -> None:
        owner, headers = auth(traced)
        assert traced.client.post(PATH, json=payload()).status_code == 401
        key = new_key(traced.factory, owner, now=NOW)
        assert (
            traced.client.post(
                PATH, json=payload(), headers={"Authorization": f"Bearer {key.token}"}
            ).status_code
            == 403
        )
        assert (
            traced.client.post(
                PATH, json=payload(), headers={**headers, "X-CSRF-Token": "invalid"}
            ).status_code
            == 403
        )
        assert (
            traced.client.post(
                PATH, json=payload(), headers={**headers, "Sec-Fetch-Site": "cross-site"}
            ).status_code
            == 403
        )
        own = insert_finished_run(traced.factory, owner, NOW)
        foreign = insert_finished_run(traced.factory, new_user(traced.factory), NOW)
        for unknown in (foreign, uuid4()):
            traced.clear()
            response = traced.client.post(
                PATH,
                json=payload(event(run_id=str(own)), event(run_id=str(unknown))),
                headers=headers,
            )
            assert response.status_code == 404
            assert response.json()["detail"] == "Execução não encontrada."
            assert observations(traced) == []
        traced.clear()
        reported_id = uuid4()
        response = traced.client.post(
            PATH,
            json=payload(
                event(run_id=str(own), request_id=str(reported_id)), event(run_id=str(own))
            ),
            headers=headers,
        )
        assert response.status_code == 204
        accepted = observations(traced)
        assert len(accepted) == 2
        assert all(
            s["main"] is False and s["user.hash"] == traced.app.state.user_hasher.hash(owner)
            for s in accepted
        )
        assert accepted[0]["client.reported_request_id"] == str(reported_id)
        assert "request_id" not in accepted[0]
        assert traced.main_event()["request_id"] != str(reported_id)

    def test_relato_nao_reescreve_fato_servidor(self, traced: Traced) -> None:
        owner, headers = auth(traced)
        run_id = insert_finished_run(
            traced.factory, owner, NOW, status=Status.FAILED, error_code=ErrorCode.QUEUE_EXPIRED
        )
        response = traced.client.post(
            PATH, json=payload(event(run_id=str(run_id), duration_ms=0)), headers=headers
        )
        assert response.status_code == 204
        with traced.factory() as session:
            state = session.execute(
                select(run.c.status, run.c.error_code).where(run.c.id == run_id)
            ).one()
        assert tuple(state) == (Status.FAILED, ErrorCode.QUEUE_EXPIRED)
        assert observations(traced)[0]["main"] is False
        assert not any(s.name == "run.finished" for s in traced.spans())

    def test_telemetria_e_comandos_tem_cotas_independentes(self, traced: Traced) -> None:
        _, headers = auth(traced)
        for _ in range(30):
            assert traced.client.post(PATH, json=payload(), headers=headers).status_code == 204
        response = traced.client.post(PATH, json=payload(), headers=headers)
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "45"
        assert (
            traced.client.delete(f"/api/v1/uploads/{uuid4()}", headers=headers).status_code == 404
        )
        _, other_headers = auth(traced)
        assert traced.client.post(PATH, json=payload(), headers=other_headers).status_code == 204
        traced.app.dependency_overrides[current_time] = lambda: NOW + timedelta(minutes=1)
        assert traced.client.post(PATH, json=payload(), headers=headers).status_code == 204

    def test_comandos_esgotados_nao_afetam_telemetria(self, traced: Traced) -> None:
        _, headers = auth(traced)
        for _ in range(60):
            assert (
                traced.client.delete(f"/api/v1/uploads/{uuid4()}", headers=headers).status_code
                == 404
            )
        assert (
            traced.client.delete(f"/api/v1/uploads/{uuid4()}", headers=headers).status_code == 429
        )
        assert traced.client.post(PATH, json=payload(), headers=headers).status_code == 204

    def test_conta_bloqueada_e_query_nao_emitem(self, traced: Traced) -> None:
        owner, headers = auth(traced)
        assert (
            traced.client.post(f"{PATH}?unknown=1", json=payload(), headers=headers).status_code
            == 422
        )
        mark_blocked(traced.factory, owner)
        assert traced.client.post(PATH, json=payload(), headers=headers).status_code == 401
        assert observations(traced) == []

    def test_falha_analitica_nao_ecoa_excecao_nem_muda_204(
        self, traced: Traced, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, headers = auth(traced)

        def fail(*args: object, **kwargs: object) -> None:
            raise RuntimeError(CANARY)

        monkeypatch.setattr(telemetry_client, "emit_client_observations", fail)
        response = traced.client.post(PATH, json=payload(), headers=headers)
        assert response.status_code == 204
        assert CANARY not in caplog.text + response.text + str(
            [s.attributes for s in traced.spans()]
        )
