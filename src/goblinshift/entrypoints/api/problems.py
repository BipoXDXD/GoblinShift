"""Erros HTTP em problem+json (RFC 9457; docs/GoblinShiftPlan.md, 1.6 e 2.3).

Toda resposta de erro da API sai daqui, inclusive validação, rota inexistente, método não
permitido e exceção inesperada. Os módulos de rota levantam `ApiProblem(code, detail)`; o
status vem do catálogo, para que um `code` nunca apareça com dois status diferentes.

Campos: `type`, `title`, `status`, `detail`, `instance`, `code`, `request_id` e, na
validação, `errors` (lista de `{field, code, message}`, com no máximo `MAX_PROBLEM_ERRORS` itens
na ordem recebida; quando há mais, os excedentes caem e `errors_truncated` vem `true`).

- `type` é a URI estável do código: `https://goblinshift.dev/problems/<code-em-kebab>`, por
  exemplo `.../problems/body-too-large`. É um identificador, não precisa ser navegável.
- `instance` é o caminho da requisição, sem query string (que poderia carregar dados).
- `request_id` é um UUID gerado pelo servidor para cada requisição e ecoado no header
  `X-Request-ID`; um valor enviado pelo cliente é ignorado, para que o log não aceite
  identificadores forjados.
"""

import errno
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from goblinshift.entrypoints.api.download_navigation import failure_redirect
from goblinshift.entrypoints.api.wide_event import record_error
from goblinshift.platform.telemetry import request_id_bound

logger = logging.getLogger(__name__)

# Espera sugerida quando o banco não atende (conexão recusada ou perdida, timeout, banco subindo):
# da ordem do `connect_timeout` e do `valid` do resolver do Nginx, que também usa 5 s.
DATABASE_RETRY_AFTER_SECONDS = 5
# Pool esgotado: a API espera a conexão só meio segundo (`API_DB_POOL_TIMEOUT_S`, app.py) e uma
# vaga volta assim que uma transação curta termina. O menor prazo que o cabeçalho expressa.
POOL_EXHAUSTED_RETRY_AFTER_SECONDS = 1
# Disco cheio ou erro de E/S não se resolve em segundos: um prazo curto convidaria a martelar.
# Mesmo valor do piso de `capacity_problems.STORAGE_MIN_RETRY_AFTER`, que tem outro significado
# (espera até a cota liberar) e por isso não é reaproveitado.
STORAGE_RETRY_AFTER_SECONDS = 60
# O psycopg põe em `OperationalError` também erros de programação (55000, 3B001, 2F005, 54000...);
# só estes SQLSTATEs dizem que repetir a requisição pode dar certo. 40001 e 40P01 desfazem a
# transação inteira, e é a contenção que os causa: chegam aqui ao esgotar as tentativas de
# `runs/store.py` ou em rota sem retry.
_UNAVAILABLE_SQLSTATE_CLASSES = frozenset({"08", "53", "57"})
_UNAVAILABLE_SQLSTATES = frozenset({"40001", "40P01", "55P03"})
# Da classe 08, mas é parâmetro errado no SQL (`bind message supplies...`), não falha de conexão.
_PROTOCOL_VIOLATION_SQLSTATE = "08P01"
_SQLSTATE_CLASS_LENGTH = 2
# Disco cheio, cota estourada e erro de E/S na gravação: o storage está indisponível agora, e a
# requisição pode dar certo depois. Os outros errnos (permissão, caminho) são defeito nosso: 500.
_STORAGE_UNAVAILABLE_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT, errno.EIO})

PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE_BASE = "https://goblinshift.dev/problems/"
REQUEST_ID_HEADER = "X-Request-ID"
# Teto de `errors`: um corpo de 64 KiB com milhares de chaves extras virava ~300 KB de resposta.
# Cinquenta cobre qualquer formulário real e mantém o 422 curto (#442).
MAX_PROBLEM_ERRORS = 50


class ProblemCode(StrEnum):
    """Códigos HTTP do catálogo de 1.6, mais os genéricos que o catálogo não nomeia.

    Os genéricos (`BAD_REQUEST`, `AUTHENTICATION_REQUIRED`, `INSUFFICIENT_SCOPE`,
    `FORBIDDEN`, `NOT_FOUND`, `METHOD_NOT_ALLOWED`, `REQUEST_TIMEOUT`, `STATE_CONFLICT`,
    `GONE`, `PRECONDITION_FAILED`, `UNSUPPORTED_MEDIA_TYPE`, `PRECONDITION_REQUIRED`,
    `INTERNAL_ERROR`, `SERVICE_UNAVAILABLE`) cobrem os
    status da tabela de erros de 1.6 que não tinham código próprio. Os códigos de item e de
    execução (`UNSUPPORTED_FORMAT`, `QUEUE_EXPIRED`...) não são respostas HTTP e ficam com
    quem os produz.
    """

    BAD_REQUEST = "BAD_REQUEST"
    JSON_INVALID = "JSON_INVALID"
    IDEMPOTENCY_KEY_INVALID = "IDEMPOTENCY_KEY_INVALID"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    REAUTH_REQUIRED = "REAUTH_REQUIRED"
    INSUFFICIENT_SCOPE = "INSUFFICIENT_SCOPE"
    FORBIDDEN = "FORBIDDEN"
    CSRF_FAILED = "CSRF_FAILED"
    TERMS_NOT_ACCEPTED = "TERMS_NOT_ACCEPTED"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    REQUEST_TIMEOUT = "REQUEST_TIMEOUT"
    STATE_CONFLICT = "STATE_CONFLICT"
    IDEMPOTENCY_IN_PROGRESS = "IDEMPOTENCY_IN_PROGRESS"
    ACTIVE_RUN_LIMIT = "ACTIVE_RUN_LIMIT"
    GONE = "GONE"
    PRECONDITION_FAILED = "PRECONDITION_FAILED"
    BODY_TOO_LARGE = "BODY_TOO_LARGE"
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    INPUT_NOT_AVAILABLE = "INPUT_NOT_AVAILABLE"
    RECIPE_VERSION_RETIRED = "RECIPE_VERSION_RETIRED"
    PRECONDITION_REQUIRED = "PRECONDITION_REQUIRED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    QUEUE_FULL = "QUEUE_FULL"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"

    @property
    def type_uri(self) -> str:
        return PROBLEM_TYPE_BASE + self.value.lower().replace("_", "-")


@dataclass(frozen=True)
class ProblemSpec:
    status: int
    title: str


PROBLEMS: Mapping[ProblemCode, ProblemSpec] = {
    ProblemCode.BAD_REQUEST: ProblemSpec(400, "Requisição inválida"),
    ProblemCode.JSON_INVALID: ProblemSpec(400, "JSON inválido"),
    ProblemCode.IDEMPOTENCY_KEY_INVALID: ProblemSpec(400, "Idempotency-Key inválida"),
    ProblemCode.AUTHENTICATION_REQUIRED: ProblemSpec(401, "Autenticação necessária"),
    ProblemCode.REAUTH_REQUIRED: ProblemSpec(401, "Autenticação recente necessária"),
    ProblemCode.INSUFFICIENT_SCOPE: ProblemSpec(403, "Escopo insuficiente"),
    ProblemCode.FORBIDDEN: ProblemSpec(403, "Acesso negado"),
    ProblemCode.CSRF_FAILED: ProblemSpec(403, "Verificação de CSRF recusada"),
    ProblemCode.TERMS_NOT_ACCEPTED: ProblemSpec(403, "Termos de Uso não aceitos"),
    ProblemCode.NOT_FOUND: ProblemSpec(404, "Recurso não encontrado"),
    ProblemCode.METHOD_NOT_ALLOWED: ProblemSpec(405, "Método não permitido"),
    ProblemCode.REQUEST_TIMEOUT: ProblemSpec(408, "Transferência interrompida por tempo"),
    ProblemCode.STATE_CONFLICT: ProblemSpec(409, "Estado incompatível"),
    ProblemCode.IDEMPOTENCY_IN_PROGRESS: ProblemSpec(409, "Requisição idempotente em andamento"),
    ProblemCode.ACTIVE_RUN_LIMIT: ProblemSpec(409, "Já existe uma execução ativa"),
    ProblemCode.GONE: ProblemSpec(410, "Conteúdo expirado ou excluído"),
    ProblemCode.PRECONDITION_FAILED: ProblemSpec(412, "Revisão desatualizada"),
    ProblemCode.BODY_TOO_LARGE: ProblemSpec(413, "Corpo grande demais"),
    ProblemCode.UNSUPPORTED_MEDIA_TYPE: ProblemSpec(415, "Tipo de mídia não suportado"),
    ProblemCode.VALIDATION_FAILED: ProblemSpec(422, "Validação falhou"),
    ProblemCode.IDEMPOTENCY_KEY_REUSED: ProblemSpec(422, "Idempotency-Key reutilizada"),
    ProblemCode.INPUT_NOT_AVAILABLE: ProblemSpec(422, "Entrada indisponível"),
    ProblemCode.RECIPE_VERSION_RETIRED: ProblemSpec(422, "Versão de receita retirada"),
    ProblemCode.PRECONDITION_REQUIRED: ProblemSpec(428, "Precondição ausente"),
    ProblemCode.QUOTA_EXCEEDED: ProblemSpec(429, "Cota excedida"),
    ProblemCode.RATE_LIMITED: ProblemSpec(429, "Muitas requisições"),
    ProblemCode.INTERNAL_ERROR: ProblemSpec(500, "Erro interno"),
    ProblemCode.QUEUE_FULL: ProblemSpec(503, "Fila cheia"),
    ProblemCode.SERVICE_UNAVAILABLE: ProblemSpec(503, "Serviço indisponível"),
}

# Status que o roteador, o Starlette e o FastAPI produzem sozinhos, sem passar por ApiProblem.
# Cada um aponta para o código genérico do mesmo status no catálogo; um status fora da tabela
# cai no genérico da classe (`code_for_http_status`).
_HTTP_STATUS_CODES: Mapping[int, ProblemCode] = {
    400: ProblemCode.BAD_REQUEST,
    401: ProblemCode.AUTHENTICATION_REQUIRED,
    403: ProblemCode.FORBIDDEN,
    404: ProblemCode.NOT_FOUND,
    405: ProblemCode.METHOD_NOT_ALLOWED,
    408: ProblemCode.REQUEST_TIMEOUT,
    409: ProblemCode.STATE_CONFLICT,
    410: ProblemCode.GONE,
    412: ProblemCode.PRECONDITION_FAILED,
    413: ProblemCode.BODY_TOO_LARGE,
    415: ProblemCode.UNSUPPORTED_MEDIA_TYPE,
    422: ProblemCode.VALIDATION_FAILED,
    428: ProblemCode.PRECONDITION_REQUIRED,
    429: ProblemCode.RATE_LIMITED,
    500: ProblemCode.INTERNAL_ERROR,
    503: ProblemCode.SERVICE_UNAVAILABLE,
}
_HTTP_DETAILS: Mapping[ProblemCode, str] = {
    ProblemCode.NOT_FOUND: "A URL não corresponde a nenhum recurso.",
    ProblemCode.METHOD_NOT_ALLOWED: "O recurso não aceita este método; veja o header Allow.",
}
_FORWARDED_HEADERS = ("Allow", "Retry-After", "WWW-Authenticate")
_SERVER_ERROR_MIN = 500
# Candidatos do Allow de um 405, em ordem alfabética.
_HTTP_METHODS = ("DELETE", "GET", "HEAD", "PATCH", "POST", "PUT")
_EXTRA_KEY_CODE = "extra_forbidden"
_EXTRA_KEY_MESSAGE = "campo não aceito"
# O Pydantic antepõe isto ao texto de um `ValueError` de validador; a regra já é nossa, em pt-BR.
_PYDANTIC_VALUE_ERROR_PREFIX = "Value error, "


class FieldError(BaseModel):
    field: str
    code: str
    message: str


class ProblemDetails(BaseModel):
    """Schema publicado no OpenAPI; as respostas são montadas por `problem_response`."""

    type: str
    title: str
    status: int
    detail: str
    instance: str
    code: ProblemCode
    request_id: str
    errors: Annotated[list[FieldError], Field(max_length=MAX_PROBLEM_ERRORS)] | None = None
    # Só aparece quando `errors` foi cortado no teto; nunca sai `false`.
    errors_truncated: Literal[True] | None = None


# Todo 429 e todo 503 que a API emite carrega `Retry-After` (capacity_problems, rate limit, banco,
# storage, fila cheia, teto de requisições simultâneas). O 503 `text/plain` do teto de
# concorrência do uvicorn sai antes do ASGI, sem o header, e não faz parte do contrato: é a
# última barreira, e o ConcurrencyLimitMiddleware (concurrency.py) recusa antes dele com o
# problem+json. O header é imposto na construção: cada causa tem o
# próprio prazo (banco, storage, ambiente, fila, cota, janela do rate limit), então não há
# default, e um 429 ou 503 sem ele é erro de programação de quem o emite.
_RETRY_AFTER_STATUSES = frozenset({429, 503})
_RETRY_AFTER_HEADER = "Retry-After"
# O mesmo padrão publicado no OpenAPI; `[0-9]` e não `\d`, que aceitaria dígitos não ASCII.
_RETRY_AFTER_VALUE = re.compile(r"[0-9]+")


def problem_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """Respostas problem+json para o OpenAPI da rota (2.3)."""
    responses: dict[int | str, dict[str, Any]] = {
        status: {"model": ProblemDetails, "content": {PROBLEM_MEDIA_TYPE: {}}}
        for status in statuses
    }
    for status in _RETRY_AFTER_STATUSES & responses.keys():
        responses[status]["headers"] = {
            "Retry-After": {
                "description": "Segundos até poder repetir a requisição.",
                "required": True,
                "schema": {"type": "string", "pattern": f"^{_RETRY_AFTER_VALUE.pattern}$"},
            }
        }
    return responses


def normalize_problem_responses(schema: dict[str, Any]) -> None:
    """Vincula o componente ProblemDetails ao media type usado pelos handlers."""
    # O FastAPI registra o componente pelo `model`, mas põe sua referência no media type
    # da classe de resposta da rota, inclusive nas respostas de erro do download binário.
    generated_content = {"schema": {"$ref": f"#/components/schemas/{ProblemDetails.__name__}"}}
    for path in schema.get("paths", {}).values():
        for operation in path.values():
            if not isinstance(operation, dict):
                continue
            for response in operation.get("responses", {}).values():
                content = response.get("content", {})
                problem_content = content.get(PROBLEM_MEDIA_TYPE)
                if problem_content is None or "schema" in problem_content:
                    continue
                for media_type, media in tuple(content.items()):
                    if media_type != PROBLEM_MEDIA_TYPE and media == generated_content:
                        problem_content["schema"] = media["schema"]
                        del content[media_type]
                        break


# Respostas de erro comuns a toda rota autenticada.
PROBLEM_RESPONSES = problem_responses(401, 403, 422, 429, 500, 503)
# Rotas públicas de `/api` (`/status`): sem credencial, não há 401 nem 403.
PUBLIC_PROBLEM_RESPONSES = problem_responses(422, 429, 500, 503)


# O nome segue o termo "problem" da RFC 9457, que é o que a classe representa.
class ApiProblem(Exception):  # noqa: N818
    """Erro que uma rota devolve ao cliente; o status sai do catálogo pelo `code`."""

    def __init__(
        self,
        code: ProblemCode,
        detail: str,
        *,
        headers: Mapping[str, str] | None = None,
        errors: Sequence[Mapping[str, str]] | None = None,
    ) -> None:
        super().__init__(f"{code}: {detail}")
        _require_retry_after(code, headers)
        self.code = code
        self.detail = detail
        self.headers: Mapping[str, str] = dict(headers or {})
        # Erros por campo (`field`, `code`, `message`), como os da validação do Pydantic.
        self.errors = errors

    @property
    def status(self) -> int:
        return PROBLEMS[self.code].status


def session_no_longer_valid_problem() -> ApiProblem:
    """401 da credencial aceita na autenticação que deixou de valer antes da escrita.

    Bloqueio, exclusão ou logout confirmado entre a autenticação e a transação da rota.
    """
    return ApiProblem(
        ProblemCode.AUTHENTICATION_REQUIRED, "A sessão não vale mais para esta conta."
    )


def _require_retry_after(code: ProblemCode, headers: Mapping[str, str] | None) -> None:
    if PROBLEMS[code].status not in _RETRY_AFTER_STATUSES:
        return
    values = [
        value
        for name, value in (headers or {}).items()
        if name.lower() == _RETRY_AFTER_HEADER.lower()
    ]
    if not values:
        raise ValueError(
            f"o problema {code} é um {PROBLEMS[code].status} e exige o header "
            f"{_RETRY_AFTER_HEADER} (contrato de 1.6 e 2.3); cada causa informa o próprio prazo, "
            "sem default"
        )
    for value in values:
        if _RETRY_AFTER_VALUE.fullmatch(value) is None:
            raise ValueError(
                f"o header {_RETRY_AFTER_HEADER} do problema {code} veio como {value!r}; o "
                f"contrato de 2.3 exige segundos inteiros ({_RETRY_AFTER_VALUE.pattern})"
            )


def install_problem_handlers(app: FastAPI) -> None:
    app.add_middleware(RequestContextMiddleware)
    app.exception_handler(ApiProblem)(_handle_api_problem)
    app.exception_handler(RequestValidationError)(_handle_validation_error)
    app.exception_handler(StarletteHTTPException)(_handle_http_exception)


def problem_response(
    *,
    code: ProblemCode,
    detail: str,
    instance: str,
    request_id: str,
    headers: Mapping[str, str] | None = None,
    errors: Sequence[Mapping[str, str]] | None = None,
) -> JSONResponse:
    record_error(code.value)
    return _problem_json(
        code=code,
        detail=detail,
        instance=instance,
        request_id=request_id,
        headers=headers,
        errors=errors,
    )


def _problem_json(
    *,
    code: ProblemCode,
    detail: str,
    instance: str,
    request_id: str,
    headers: Mapping[str, str] | None,
    errors: Sequence[Mapping[str, str]] | None,
) -> JSONResponse:
    """O problem+json sem registrar o código no evento: quem chama já o registrou."""
    # Também cobre o 429 e o 503 do framework (`HTTPException`), que não passam por `ApiProblem`.
    _require_retry_after(code, headers)
    spec = PROBLEMS[code]
    body: dict[str, Any] = {
        "type": code.type_uri,
        "title": spec.title,
        "status": spec.status,
        "detail": detail,
        "instance": instance,
        "code": code.value,
        "request_id": request_id,
    }
    if errors is not None:
        body |= _capped_errors(errors)
    return JSONResponse(
        body,
        status_code=spec.status,
        headers={**(headers or {}), REQUEST_ID_HEADER: request_id},
        media_type=PROBLEM_MEDIA_TYPE,
    )


def _capped_errors(errors: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    envelope: dict[str, Any] = {"errors": list(errors[:MAX_PROBLEM_ERRORS])}
    if len(errors) > MAX_PROBLEM_ERRORS:
        envelope["errors_truncated"] = True
    return envelope


class RequestContextMiddleware:
    """Gera o `request_id` e transforma exceção não tratada em 503 (banco) ou 500 genérico.

    ASGI puro, e não `BaseHTTPMiddleware`, para não enfileirar o corpo das respostas por
    streaming. A exceção é registrada no log com o `request_id`; o cliente recebe só o
    código, sem traceback, SQL nem nome de classe.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        # Toda linha de log da requisição, da rota ao 500, leva o mesmo `request_id` da resposta.
        with request_id_bound(request_id):
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception as exc:
                # Com a resposta já começada não há como trocar o status; a conexão é cortada.
                if response_started:
                    logger.exception("erro inesperado na requisição %s", request_id)
                    record_error(ProblemCode.INTERNAL_ERROR.value)
                    raise
                response = _unhandled_error_response(exc, scope["path"], request_id)
                await response(scope, receive, send_with_request_id)


def _unhandled_error_response(exc: Exception, instance: str, request_id: str) -> JSONResponse:
    """Decide a resposta de exceção que chegou ao middleware antes de a resposta começar.

    Fica aqui, e não em `exception_handler`, porque o Starlette troca por `RuntimeError` a
    exceção com handler registrado que ocorre depois de a resposta começar.
    """
    if _is_database_unavailable(exc):
        return _database_unavailable_response(exc, instance, request_id)
    if _is_storage_unavailable(exc):
        return _storage_unavailable_response(exc, instance, request_id)
    if isinstance(exc, OperationalError):
        logger.error(
            "erro inesperado na requisição %s",
            request_id,
            exc_info=exc,
            extra={"fields": _database_error_fields(exc)},
        )
    else:
        logger.exception("erro inesperado na requisição %s", request_id)
    return _internal_error_response(instance, request_id)


def _internal_error_response(instance: str, request_id: str) -> JSONResponse:
    return problem_response(
        code=ProblemCode.INTERNAL_ERROR,
        detail=f"Erro interno. Informe o request_id {request_id} ao suporte.",
        instance=instance,
        request_id=request_id,
    )


def request_id_of(request: Request) -> str:
    request_id = getattr(request.state, "request_id", None)
    if not isinstance(request_id, str):
        raise RuntimeError("RequestContextMiddleware não está instalado na aplicação")
    return request_id


async def _handle_api_problem(request: Request, exc: ApiProblem) -> Response:
    # Um registro só para as duas respostas: o 303 conta no evento como o problem+json.
    record_error(exc.code.value)
    # O download por navegação que falha volta à tela da execução com o código (64a).
    redirect = failure_redirect(request, exc.code)
    if redirect is not None:
        return redirect
    return _problem_json(
        code=exc.code,
        detail=exc.detail,
        instance=request.url.path,
        request_id=request_id_of(request),
        headers=exc.headers,
        errors=exc.errors,
    )


def _is_database_unavailable(exc: Exception) -> bool:
    if isinstance(exc, PoolTimeoutError):
        return True
    # A conexão perdida vale para qualquer classe do driver: 25P03 chega como `InternalError`.
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    if not isinstance(exc, OperationalError):
        return False
    sqlstate = _sqlstate_of(exc)
    # Sem SQLSTATE o servidor não chegou a responder: falha ao conectar ou conexão perdida.
    if sqlstate is None:
        return True
    if sqlstate == _PROTOCOL_VIOLATION_SQLSTATE:
        return False
    return (
        sqlstate in _UNAVAILABLE_SQLSTATES
        or sqlstate[:_SQLSTATE_CLASS_LENGTH] in _UNAVAILABLE_SQLSTATE_CLASSES
    )


def _sqlstate_of(exc: Exception) -> str | None:
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


def _is_storage_unavailable(exc: Exception) -> bool:
    return isinstance(exc, OSError) and exc.errno in _STORAGE_UNAVAILABLE_ERRNOS


def _database_unavailable_response(exc: Exception, instance: str, request_id: str) -> JSONResponse:
    logger.error(
        "banco indisponível na requisição %s",
        request_id,
        extra={"fields": _database_error_fields(exc)},
    )
    retry_after = (
        POOL_EXHAUSTED_RETRY_AFTER_SECONDS
        if isinstance(exc, PoolTimeoutError)
        else DATABASE_RETRY_AFTER_SECONDS
    )
    return _service_unavailable_response(instance, request_id, retry_after)


def _storage_unavailable_response(exc: Exception, instance: str, request_id: str) -> JSONResponse:
    # Só tipo e errno: a mensagem do `OSError` traz o caminho do arquivo no storage.
    logger.error(
        "storage indisponível na requisição %s",
        request_id,
        extra={
            "fields": {
                "error.type": type(exc).__name__,
                "errno": errno.errorcode.get(getattr(exc, "errno", 0)),
            }
        },
    )
    return _service_unavailable_response(instance, request_id, STORAGE_RETRY_AFTER_SECONDS)


def _service_unavailable_response(
    instance: str, request_id: str, retry_after_seconds: int
) -> JSONResponse:
    return problem_response(
        code=ProblemCode.SERVICE_UNAVAILABLE,
        detail="O serviço está temporariamente indisponível; tente de novo depois do Retry-After.",
        instance=instance,
        request_id=request_id,
        headers={"Retry-After": str(retry_after_seconds)},
    )


def _database_error_fields(exc: Exception) -> dict[str, str | None]:
    # Só tipo e SQLSTATE: a mensagem do driver pode trazer SQL e valores da consulta (3.7).
    return {"error.type": type(exc).__name__, "sqlstate": _sqlstate_of(exc)}


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return problem_response(
        code=ProblemCode.VALIDATION_FAILED,
        detail="A requisição tem campos inválidos; veja `errors`.",
        instance=request.url.path,
        request_id=request_id_of(request),
        errors=_field_errors(exc.errors()),
    )


async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = code_for_http_status(exc.status_code)
    # O detalhe do Starlette não vai para o cliente: só textos fixos, escritos aqui.
    detail = _HTTP_DETAILS.get(code, PROBLEMS[code].title)
    headers = {
        name: value
        for name, value in (exc.headers or {}).items()
        if name.title() in _FORWARDED_HEADERS
    }
    if code is ProblemCode.METHOD_NOT_ALLOWED:
        headers["Allow"] = _allowed_methods(request)
    return problem_response(
        code=code,
        detail=detail,
        instance=request.url.path,
        request_id=request_id_of(request),
        headers=headers,
    )


def _allowed_methods(request: Request) -> str:
    """Métodos que alguma rota aceita neste caminho.

    O Starlette põe no Allow só os da primeira rota que casa com o caminho, e o FastAPI registra
    uma rota por método: `GET` e `POST /runs` são duas, e o Allow omitia um deles. Os roteadores
    incluídos do FastAPI não expõem as rotas por API pública, então cada método é perguntado ao
    roteador pelo `matches`, que é público.
    """
    return ", ".join(
        method
        for method in _HTTP_METHODS
        if any(
            route.matches({**request.scope, "method": method})[0] is Match.FULL
            for route in request.app.router.routes
        )
    )


def code_for_http_status(status: int) -> ProblemCode:
    """Código do catálogo para o status de uma `HTTPException` do framework.

    A resposta sai sempre com o status do código (1.6), nunca com o original: um status sem
    código próprio vira `BAD_REQUEST` (400) ou `INTERNAL_ERROR` (500). O framework não os emite;
    só chegariam aqui por um `raise HTTPException` avulso, e manter o par código/status do
    catálogo vale mais que ecoar um status fora dele.
    """
    return _HTTP_STATUS_CODES.get(status) or (
        ProblemCode.INTERNAL_ERROR if status >= _SERVER_ERROR_MIN else ProblemCode.BAD_REQUEST
    )


def _field_errors(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Um erro por local e regra, na ordem do Pydantic: várias chaves extras no mesmo objeto
    viram um erro só."""
    unique = dict.fromkeys(tuple(_field_error(error).items()) for error in errors)
    return [dict(error) for error in unique]


def _field_error(error: Mapping[str, Any]) -> dict[str, str]:
    # Só local, tipo e mensagem: `input` e `ctx` podem ecoar o que o cliente mandou. A chave
    # extra é texto do cliente, então o erro aponta o objeto que a recebeu, com texto fixo.
    code = str(error["type"])
    location = tuple(error["loc"])
    message = str(error["msg"]).removeprefix(_PYDANTIC_VALUE_ERROR_PREFIX)
    if code == _EXTRA_KEY_CODE:
        location, message = location[:-1], _EXTRA_KEY_MESSAGE
    return {
        "field": ".".join(str(part) for part in location),
        "code": code,
        "message": message,
    }
