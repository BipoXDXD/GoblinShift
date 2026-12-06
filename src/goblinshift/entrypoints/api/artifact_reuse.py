"""Reutilização zero-copy de um artefato de saída como entrada de upload (ADR 007).

`POST /api/v1/artifacts/{artifact_id}/reuse` cria um upload `ready` apontando para o mesmo
`StoredObject` do artefato, sem copiar bytes e sem nova reserva em `capacity`.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import ClientDisconnect

from goblinshift.entrypoints.api.capacity_problems import (
    daily_uploads_problem,
    live_uploads_problem,
)
from goblinshift.entrypoints.api.dependencies import DbSession, ReadFiles, WriteFiles
from goblinshift.entrypoints.api.idempotency import (
    REPLAYED_HEADER,
    idempotency_key_parameter,
    in_progress_problem,
    parse_idempotency_header,
)
from goblinshift.entrypoints.api.json_command import (
    JSON_MEDIA_TYPE,
    MAX_COMMAND_BYTES,
    command_openapi,
    decode_json_command,
)
from goblinshift.entrypoints.api.problems import (
    ApiProblem,
    ProblemCode,
    problem_responses,
    session_no_longer_valid_problem,
)
from goblinshift.entrypoints.api.uploads import UploadDetails
from goblinshift.files.errors import (
    ArtifactNotFoundError,
    DailyUploadLimitError,
    InvalidUploadRequestError,
    LiveUploadLimitError,
    UploadRequestInProgressError,
    UploadRequestKeyReusedError,
)
from goblinshift.files.limits import MAX_NAME_CHARS
from goblinshift.files.uploads import (
    UPLOAD_NAME_PATTERN,
    ArtifactReuseConflictError,
    reuse_artifact_as_upload,
)
from goblinshift.identity import UnknownAccountError, lock_active_account

router = APIRouter(tags=["artifacts"])


class ReuseArtifactRequest(BaseModel):
    """Corpo opcional de `POST /artifacts/{artifact_id}/reuse`."""

    model_config = ConfigDict(extra="forbid")

    filename: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_NAME_CHARS,
        json_schema_extra={"pattern": UPLOAD_NAME_PATTERN},
    )


async def _optional_reuse_command(request: Request) -> ReuseArtifactRequest:
    """Aceita corpo ausente/`{}` ou um comando JSON estrito com os limites de `json_command`."""
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    chunks: list[bytes] = []
    size = 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_COMMAND_BYTES:
                raise ApiProblem(
                    ProblemCode.BODY_TOO_LARGE,
                    f"O comando passa de {MAX_COMMAND_BYTES} bytes.",
                )
            chunks.append(chunk)
    except ClientDisconnect:
        raise ApiProblem(ProblemCode.BAD_REQUEST, "O envio foi interrompido.") from None
    body = b"".join(chunks)
    if not body and not content_type:
        return ReuseArtifactRequest()
    if content_type != JSON_MEDIA_TYPE:
        raise ApiProblem(
            ProblemCode.UNSUPPORTED_MEDIA_TYPE,
            f"Comandos são enviados como {JSON_MEDIA_TYPE}.",
        )
    if not body:
        return ReuseArtifactRequest()
    decode_json_command(body)
    try:
        return ReuseArtifactRequest.model_validate_json(body, strict=True)
    except ValidationError as error:
        raise RequestValidationError(
            [{**detail, "loc": ("body", *detail["loc"])} for detail in error.errors()]
        ) from None


def _reuse_artifact_openapi() -> dict[str, Any]:
    idempotency_key = idempotency_key_parameter(
        required=False,
        description="Opcional. Repetida com o mesmo pedido em até 24 h, devolve o mesmo upload.",
    )
    body_spec = command_openapi(ReuseArtifactRequest)
    body_spec["requestBody"]["required"] = False
    return {**body_spec, "parameters": [idempotency_key]}


@router.post(
    "/artifacts/{artifact_id}/reuse",
    status_code=201,
    operation_id="reuseArtifactAsUpload",
    responses=problem_responses(400, 404, 409, 413, 415, 422, 429, 503),
    openapi_extra=_reuse_artifact_openapi(),
)
def reuse_artifact(
    artifact_id: UUID,
    principal: ReadFiles,
    _writer: WriteFiles,
    command: Annotated[ReuseArtifactRequest, Depends(_optional_reuse_command)],
    session: DbSession,
    request: Request,
    response: Response,
) -> UploadDetails:
    """Reutiliza um artefato `output` como um upload `ready` sem copiar bytes."""
    key = parse_idempotency_header(request)
    try:
        with session.begin():
            # Ordem de travas (ADR 071): conta (`FOR SHARE`) antes das travas de `files`.
            lock_active_account(session, principal.owner_id)
            view, replayed = reuse_artifact_as_upload(
                session,
                principal.owner_id,
                artifact_id,
                filename=command.filename,
                idempotency_key=key,
            )
    except UnknownAccountError:
        raise session_no_longer_valid_problem() from None
    except ArtifactNotFoundError:
        raise ApiProblem(ProblemCode.NOT_FOUND, "Artefato não encontrado.") from None
    except ArtifactReuseConflictError as error:
        raise ApiProblem(ProblemCode.STATE_CONFLICT, str(error)) from None
    except InvalidUploadRequestError as error:
        raise ApiProblem(
            ProblemCode.VALIDATION_FAILED,
            "A requisição tem campos inválidos; veja `errors`.",
            errors=[{"field": f"body.{error.field}", "code": "invalid", "message": error.reason}],
        ) from None
    except UploadRequestKeyReusedError:
        raise ApiProblem(
            ProblemCode.IDEMPOTENCY_KEY_REUSED,
            "A Idempotency-Key já foi usada com outro pedido.",
        ) from None
    except UploadRequestInProgressError:
        raise in_progress_problem() from None
    except LiveUploadLimitError as error:
        raise live_uploads_problem(error.retry_after) from None
    except DailyUploadLimitError as error:
        raise daily_uploads_problem(error.retry_after) from None
    response.headers["Location"] = request.app.url_path_for(
        "get_upload_details", upload_id=str(view.id)
    )
    if replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return UploadDetails(
        id=view.id,
        name=view.original_name,
        size=view.expected_size,
        state=view.state,
        availability=view.availability,
        sha256=view.sha256.hex() if view.sha256 is not None else None,
        created_at=view.created_at,
        ready_at=view.ready_at,
        expires_at=view.expires_at,
    )
