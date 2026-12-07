"""Rotas REST de webhooks assinados com HMAC-SHA256 pela sessão web (ADR 076).

Todas as rotas exigem sessão web (`SessionPrincipal`); criar endpoint e rotacionar o
segredo exigem login recente (`RecentSessionPrincipal`) e respondem com `Cache-Control: no-store`.
"""

from datetime import datetime
from typing import Annotated, Any, Literal, Self, cast
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from goblinshift.entrypoints.api.dependencies import (
    DbSession,
    Now,
    RecentSessionPrincipal,
    SessionPrincipal,
    client_ip,
)
from goblinshift.entrypoints.api.idempotency import (
    idempotency_key_parameter,
    parse_idempotency_header,
)
from goblinshift.entrypoints.api.json_command import command_openapi, json_command
from goblinshift.entrypoints.api.problems import (
    ApiProblem,
    ProblemCode,
    problem_responses,
    session_no_longer_valid_problem,
)
from goblinshift.identity import (
    AuditActor,
    AuditEventType,
    AuditOutcome,
    UnknownAccountError,
    record_audit_event,
)
from goblinshift.platform.settings import MissingSecretError, Settings
from goblinshift.webhooks.ssrf import (
    MAX_WEBHOOK_URL_LEN,
    MIN_WEBHOOK_URL_LEN,
    SsrfBlockedError,
    WebhookUrlError,
    resolve_and_validate_ips,
    validate_webhook_url,
)
from goblinshift.webhooks.store import (
    ActiveWebhookLimitError,
    CreatedWebhookEndpoint,
    StoredWebhookLimitError,
    WebhookAlreadyCreatedError,
    WebhookDeliverySummary,
    WebhookDisabledError,
    WebhookEndpointSummary,
    WebhookEvent,
    WebhookNotFoundError,
    WebhookUpdateEmptyError,
    create_endpoint,
    enqueue_test_delivery,
    list_deliveries,
    list_endpoints,
    rotate_endpoint_secret,
    soft_delete_endpoint,
    update_endpoint,
)

router = APIRouter(tags=["webhooks"])

WEBHOOKS_PATH = "/webhooks"
WEBHOOK_PATH = f"{WEBHOOKS_PATH}/{{webhook_id}}"
_MAX_DELIVERIES_LIMIT = 20
_SERVICE_UNAVAILABLE_RETRY_AFTER = "60"


class CreateWebhook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=MIN_WEBHOOK_URL_LEN, max_length=MAX_WEBHOOK_URL_LEN)
    events: list[WebhookEvent] = Field(min_length=1, max_length=len(WebhookEvent))


class UpdateWebhook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    events: list[WebhookEvent] | None = Field(
        default=None, min_length=1, max_length=len(WebhookEvent)
    )

    @model_validator(mode="after")
    def _require_at_least_one_field(self) -> Self:
        if self.enabled is None and self.events is None:
            raise ValueError("Informe enabled ou events para atualizar o webhook.")
        return self


class WebhookDeliveryResponse(BaseModel):
    id: UUID
    event_type: str
    status: Literal["pending", "delivered", "failed", "canceled"]
    attempt_count: int
    http_status: int | None
    error_code: str | None
    latency_ms: int | None
    run_id: UUID | None
    created_at: datetime
    delivered_at: datetime | None


class WebhookEndpointResponse(BaseModel):
    id: UUID
    url: str
    events: list[WebhookEvent]
    enabled: bool
    secret_prefix: str
    created_at: datetime
    last_delivery: WebhookDeliveryResponse | None


class WebhookEndpointList(BaseModel):
    data: list[WebhookEndpointResponse]


class CreatedWebhookResponse(WebhookEndpointResponse):
    # Exibido uma única vez na criação; nunca retornado nas listagens.
    signing_secret: str


class RotatedWebhookSecretResponse(BaseModel):
    id: UUID
    secret_prefix: str
    # Exibido uma única vez na rotação.
    signing_secret: str


class WebhookDeliveryList(BaseModel):
    data: list[WebhookDeliveryResponse]


def _create_webhook_openapi() -> dict[str, Any]:
    idempotency_key = idempotency_key_parameter(
        required=False,
        description=(
            "Opcional. Repetida na mesma conta, responde 409 com o id do webhook já criado;"
            " o segredo só aparece na primeira resposta."
        ),
    )
    return {**command_openapi(CreateWebhook), "parameters": [idempotency_key]}


@router.get(WEBHOOKS_PATH, operation_id="listWebhooks")
def list_webhooks(principal: SessionPrincipal, session: DbSession) -> WebhookEndpointList:
    with session.begin():
        endpoints = list_endpoints(session, principal.owner_id)
    return WebhookEndpointList(data=[_endpoint_response(endpoint) for endpoint in endpoints])


@router.post(
    WEBHOOKS_PATH,
    operation_id="createWebhook",
    status_code=201,
    openapi_extra=_create_webhook_openapi(),
    responses=problem_responses(400, 409, 413, 415),
)
def create_webhook(
    principal: RecentSessionPrincipal,
    command: Annotated[CreateWebhook, Depends(json_command(CreateWebhook))],
    session: DbSession,
    now: Now,
    request: Request,
    response: Response,
) -> CreatedWebhookResponse:
    idem_key = parse_idempotency_header(request)
    normalized_url = _validate_public_https_url(command.url)
    encryption_key = _webhook_encryption_key(request)
    try:
        with session.begin():
            created = create_endpoint(
                session,
                owner_id=principal.owner_id,
                url=normalized_url,
                events=command.events,
                encryption_key=encryption_key,
                now=now,
                idem_key=idem_key,
            )
            _audit(session, AuditEventType.WEBHOOK_CREATED, principal.owner_id, request, now)
    except WebhookAlreadyCreatedError as error:
        raise ApiProblem(
            ProblemCode.STATE_CONFLICT,
            f"Esta Idempotency-Key já criou o webhook {error.endpoint_id};"
            " o segredo só aparece na primeira resposta.",
        ) from None
    except ActiveWebhookLimitError:
        raise ApiProblem(
            ProblemCode.STATE_CONFLICT,
            "A conta já atingiu o limite de webhooks ativos; exclua um antes de criar outro.",
        ) from None
    except StoredWebhookLimitError:
        raise ApiProblem(
            ProblemCode.STATE_CONFLICT,
            "A conta já atingiu o limite de webhooks guardados; aguarde a expiração da retenção"
            " antes de criar outro.",
        ) from None
    except UnknownAccountError:
        raise session_no_longer_valid_problem() from None
    response.headers["Cache-Control"] = "no-store"
    return _created_response(created)


@router.patch(
    WEBHOOK_PATH,
    operation_id="updateWebhook",
    openapi_extra=command_openapi(UpdateWebhook),
    responses=problem_responses(400, 404, 413, 415),
)
def update_webhook(
    webhook_id: UUID,
    principal: SessionPrincipal,
    command: Annotated[UpdateWebhook, Depends(json_command(UpdateWebhook))],
    session: DbSession,
    now: Now,
) -> WebhookEndpointResponse:
    if command.enabled is None and command.events is None:
        raise _empty_patch_problem()
    try:
        with session.begin():
            updated = update_endpoint(
                session,
                owner_id=principal.owner_id,
                webhook_id=webhook_id,
                enabled=command.enabled,
                events=command.events,
                now=now,
            )
    except WebhookUpdateEmptyError:
        raise _empty_patch_problem() from None
    except WebhookNotFoundError:
        raise _not_found() from None
    return _endpoint_response(updated)


@router.delete(
    WEBHOOK_PATH,
    operation_id="deleteWebhook",
    status_code=204,
    responses=problem_responses(404),
)
def delete_webhook(
    webhook_id: UUID,
    principal: SessionPrincipal,
    session: DbSession,
    now: Now,
    request: Request,
) -> Response:
    with session.begin():
        found = soft_delete_endpoint(session, principal.owner_id, webhook_id, now)
        if found:
            _audit(session, AuditEventType.WEBHOOK_DELETED, principal.owner_id, request, now)
    if not found:
        raise _not_found()
    return Response(status_code=204)


@router.post(
    f"{WEBHOOK_PATH}/rotate-secret",
    operation_id="rotateWebhookSecret",
    responses=problem_responses(404),
)
def rotate_webhook_secret(
    webhook_id: UUID,
    principal: RecentSessionPrincipal,
    session: DbSession,
    now: Now,
    request: Request,
    response: Response,
) -> RotatedWebhookSecretResponse:
    encryption_key = _webhook_encryption_key(request)
    try:
        with session.begin():
            rotated = rotate_endpoint_secret(
                session,
                owner_id=principal.owner_id,
                webhook_id=webhook_id,
                encryption_key=encryption_key,
                now=now,
            )
            _audit(session, AuditEventType.WEBHOOK_SECRET_ROTATED, principal.owner_id, request, now)
    except WebhookNotFoundError:
        raise _not_found() from None
    response.headers["Cache-Control"] = "no-store"
    return RotatedWebhookSecretResponse(
        id=rotated.id,
        secret_prefix=rotated.secret_prefix,
        signing_secret=rotated.signing_secret,
    )


@router.post(
    f"{WEBHOOK_PATH}/test",
    operation_id="testWebhook",
    status_code=202,
    responses=problem_responses(404, 409),
)
def test_webhook(
    webhook_id: UUID,
    principal: SessionPrincipal,
    session: DbSession,
    now: Now,
) -> WebhookDeliveryResponse:
    try:
        with session.begin():
            delivery = enqueue_test_delivery(
                session,
                owner_id=principal.owner_id,
                webhook_id=webhook_id,
                now=now,
            )
    except WebhookNotFoundError:
        raise _not_found() from None
    except WebhookDisabledError:
        raise ApiProblem(
            ProblemCode.STATE_CONFLICT,
            "O webhook está pausado; ative-o antes de enviar um teste.",
        ) from None
    return _delivery_response(delivery)


@router.get(
    f"{WEBHOOK_PATH}/deliveries",
    operation_id="listWebhookDeliveries",
    responses=problem_responses(404),
)
def list_webhook_deliveries(
    webhook_id: UUID,
    principal: SessionPrincipal,
    session: DbSession,
) -> WebhookDeliveryList:
    try:
        with session.begin():
            deliveries = list_deliveries(
                session,
                owner_id=principal.owner_id,
                webhook_id=webhook_id,
                limit=_MAX_DELIVERIES_LIMIT,
            )
    except WebhookNotFoundError:
        raise _not_found() from None
    return WebhookDeliveryList(data=[_delivery_response(item) for item in deliveries])


def _validate_public_https_url(raw_url: str) -> str:
    """Valida URL e resolução DNS pública antes de abrir transação no banco."""
    try:
        normalized_url = validate_webhook_url(raw_url)
        host = urlsplit(normalized_url).hostname
        if host is None:
            raise WebhookUrlError("invalid_webhook_url_host")
        resolve_and_validate_ips(host)
    except WebhookUrlError, SsrfBlockedError, OSError:
        raise ApiProblem(
            ProblemCode.VALIDATION_FAILED,
            "A requisição tem campos inválidos; veja `errors`.",
            errors=[
                {
                    "field": "body.url",
                    "code": "value_error",
                    "message": (
                        "Use uma URL HTTPS pública na porta 443 que resolva apenas para"
                        " IPs públicos."
                    ),
                }
            ],
        ) from None
    return normalized_url


def _webhook_encryption_key(request: Request) -> bytes:
    settings: Settings = request.app.state.settings
    try:
        return settings.webhook_encryption_key()
    except MissingSecretError:
        raise ApiProblem(
            ProblemCode.SERVICE_UNAVAILABLE,
            "Serviço de webhooks temporariamente indisponível.",
            headers={"Retry-After": _SERVICE_UNAVAILABLE_RETRY_AFTER},
        ) from None


def _created_response(created: CreatedWebhookEndpoint) -> CreatedWebhookResponse:
    endpoint = _endpoint_response(created.endpoint)
    return CreatedWebhookResponse(
        id=endpoint.id,
        url=endpoint.url,
        events=endpoint.events,
        enabled=endpoint.enabled,
        secret_prefix=endpoint.secret_prefix,
        created_at=endpoint.created_at,
        last_delivery=endpoint.last_delivery,
        signing_secret=created.signing_secret,
    )


def _endpoint_response(endpoint: WebhookEndpointSummary) -> WebhookEndpointResponse:
    return WebhookEndpointResponse(
        id=endpoint.id,
        url=endpoint.url,
        events=list(endpoint.events),
        enabled=endpoint.enabled,
        secret_prefix=endpoint.secret_prefix,
        created_at=endpoint.created_at,
        last_delivery=(
            None if endpoint.last_delivery is None else _delivery_response(endpoint.last_delivery)
        ),
    )


def _delivery_response(delivery: WebhookDeliverySummary) -> WebhookDeliveryResponse:
    return WebhookDeliveryResponse(
        id=delivery.id,
        event_type=delivery.event_type,
        status=cast(Literal["pending", "delivered", "failed", "canceled"], str(delivery.status)),
        attempt_count=delivery.attempt_count,
        http_status=delivery.http_status,
        error_code=delivery.error_code,
        latency_ms=delivery.latency_ms,
        run_id=delivery.run_id,
        created_at=delivery.created_at,
        delivered_at=delivery.delivered_at,
    )


def _not_found() -> ApiProblem:
    return ApiProblem(ProblemCode.NOT_FOUND, "Webhook não encontrado.")


def _empty_patch_problem() -> ApiProblem:
    return ApiProblem(
        ProblemCode.VALIDATION_FAILED,
        "A requisição tem campos inválidos; veja `errors`.",
        errors=[
            {
                "field": "body",
                "code": "value_error",
                "message": "Informe enabled ou events para atualizar o webhook.",
            }
        ],
    )


def _audit(
    session: Session, event: AuditEventType, owner_id: UUID, request: Request, now: datetime
) -> None:
    record_audit_event(
        session,
        event=event,
        user_id=owner_id,
        ip=client_ip(request),
        outcome=AuditOutcome.SUCCESS,
        now=now,
        actor=AuditActor.USER,
    )
