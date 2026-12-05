"""Observações fechadas e não autoritativas do navegador, recebidas por sessão + CSRF.

O relato nunca altera uma Run ou o SLI; todos os IDs são autorizados antes da emissão.
Não há persistência do payload nem flush/exportação síncrona por requisição.
"""

import logging
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from opentelemetry.trace import Tracer
from opentelemetry.util.types import AttributeValue
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select

from goblinshift.entrypoints.api.dependencies import DbSession, SessionPrincipal
from goblinshift.entrypoints.api.json_command import command_openapi, json_command
from goblinshift.entrypoints.api.problems import ApiProblem, ProblemCode, problem_responses
from goblinshift.platform.telemetry import ServiceRole, WideEventKind
from goblinshift.runs.lifecycle import ErrorCode
from goblinshift.runs.tables import run

logger = logging.getLogger(__name__)
router = APIRouter(tags=["telemetry"])
MAX_TELEMETRY_BYTES = 4096
MAX_OBSERVATION_MS = 86_400_000


class ClientStage(StrEnum):
    UPLOAD = "upload"
    PROCESSING = "processing"
    RESULT = "result"


class ClientOutcome(StrEnum):
    SUCCESS = "success"
    REJECTED = "rejected"
    CANCELED = "canceled"
    TECHNICAL_FAILURE = "technical_failure"
    DOWNLOAD_STARTED = "download_started"
    OBSERVATION_ENDED = "observation_ended"


class ClientObservation(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"


class ClientFailureKind(StrEnum):
    NETWORK = "network"
    TIMEOUT = "timeout"
    UNEXPECTED_RESPONSE = "unexpected_response"
    API_PROBLEM = "api_problem"
    INTERNAL = "internal"


ClientErrorCode = ProblemCode | ErrorCode | Literal["UNKNOWN"]


class ClientTelemetryEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: ClientStage
    outcome: ClientOutcome
    duration_ms: int = Field(strict=True, ge=0, le=MAX_OBSERVATION_MS)
    observation: ClientObservation
    request_id: UUID | None = None
    run_id: UUID | None = None
    failure_kind: ClientFailureKind | None = None
    error_code: ClientErrorCode | None = None

    @model_validator(mode="after")
    def consistent_observation(self) -> Self:
        if (self.outcome == ClientOutcome.TECHNICAL_FAILURE) != (self.failure_kind is not None):
            raise ValueError("failure_kind existe somente e obrigatoriamente na falha técnica")
        if self.outcome == ClientOutcome.DOWNLOAD_STARTED and (
            self.stage != ClientStage.RESULT
            or self.observation != ClientObservation.PARTIAL
            or self.duration_ms != 0
            or self.error_code is not None
        ):
            raise ValueError("início de download exige result, partial, duração zero e nenhum erro")
        if self.outcome == ClientOutcome.OBSERVATION_ENDED and (
            self.observation != ClientObservation.PARTIAL or self.error_code is not None
        ):
            raise ValueError("fim de observação exige partial e nenhum erro")
        return self


class ClientTelemetryBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    events: list[ClientTelemetryEvent] = Field(min_length=1, max_length=8)

    @field_validator("version", mode="before")
    @classmethod
    def strict_version(cls, value: object) -> Literal[1]:
        if type(value) is not int or value != 1:
            raise ValueError("a versão deve ser o inteiro 1")
        return 1


def emit_client_observations(
    tracer: Tracer, batch: ClientTelemetryBatch, *, user_hash: str
) -> None:
    for event in batch.events:
        attributes: dict[str, AttributeValue] = {
            "main": False,
            "service.role": ServiceRole.API.value,
            "event.kind": WideEventKind.CLIENT_OBSERVATION.value,
            "user.hash": user_hash,
            "client.stage": event.stage.value,
            "client.outcome": event.outcome.value,
            "client.duration_ms": event.duration_ms,
            "client.observation": event.observation.value,
        }
        if event.run_id is not None:
            attributes["run_id"] = str(event.run_id)
        if event.request_id is not None:
            attributes["client.reported_request_id"] = str(event.request_id)
        if event.failure_kind is not None:
            attributes["client.failure_kind"] = event.failure_kind.value
        if event.error_code is not None:
            attributes["client.error_code"] = str(event.error_code)
        with tracer.start_as_current_span(
            "client.observation",
            attributes=attributes,
            record_exception=False,
            set_status_on_exception=False,
        ):
            pass


@router.post(
    "/telemetry/client",
    operation_id="reportClientTelemetry",
    status_code=204,
    response_class=Response,
    openapi_extra=command_openapi(ClientTelemetryBatch),
    responses=problem_responses(400, 404, 413, 415),
)
def report_client_telemetry(
    principal: SessionPrincipal,
    command: Annotated[
        ClientTelemetryBatch,
        Depends(json_command(ClientTelemetryBatch, max_bytes=MAX_TELEMETRY_BYTES)),
    ],
    session: DbSession,
    request: Request,
) -> Response:
    run_ids = {event.run_id for event in command.events if event.run_id is not None}
    if run_ids:
        with session.begin():
            owned_ids = set(
                session.scalars(
                    select(run.c.id).where(
                        run.c.owner_id == principal.owner_id, run.c.id.in_(run_ids)
                    )
                )
            )
        if owned_ids != run_ids:
            raise ApiProblem(ProblemCode.NOT_FOUND, "Execução não encontrada.")
    try:
        emit_client_observations(
            request.app.state.tracing.tracer,
            command,
            user_hash=request.app.state.user_hasher.hash(principal.owner_id),
        )
    except Exception:
        # Nunca registrar a exceção ou o lote: detalhes de exporters não são dados de produto.
        logger.warning("telemetria do cliente não pôde ser emitida")
    return Response(status_code=204)
