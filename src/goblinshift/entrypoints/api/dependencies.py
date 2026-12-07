"""Dependências comuns às rotas: Session, relógio, autenticação, limite de requisições, aceite dos
termos e escopo.

Ver docs/GoblinShiftPlan.md, 3.2 (Session com `scope="function"`) e 3.6 (chaves de API).

Uso numa rota:

    @router.post("/uploads")
    def create_uploads(
        principal: Annotated[Principal, Depends(require_scope(Scope.FILES_WRITE))],
        session: DbSession,
    ) -> ...:
        with session.begin():
            ...
"""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Annotated, NoReturn

from fastapi import Depends, Request
from fastapi.routing import iter_route_contexts
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.entrypoints.api.capacity_problems import retry_after
from goblinshift.entrypoints.api.cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from goblinshift.entrypoints.api.problems import ApiProblem, ProblemCode
from goblinshift.entrypoints.api.wide_event import (
    RateLimitClass,
    rate_limit_class,
    record_auth_refusal,
    record_principal,
    record_rate_limit,
)
from goblinshift.files.storage import FileStorage
from goblinshift.identity import (
    RECENT_AUTH_WINDOW,
    REQUESTS_PER_MINUTE,
    AuditActor,
    AuditEventType,
    AuditOutcome,
    Principal,
    RequestClass,
    RequestLimitExceededError,
    Scope,
    SessionRefusal,
    authenticate_api_key,
    count_request,
    cross_site_request,
    csrf_pair_matches,
    csrf_token_matches,
    find_account,
    record_audit_event,
    record_csrf_failure,
    record_session_use,
    resolve_session,
)
from goblinshift.platform.settings import WebIdentityConfig
from goblinshift.platform.telemetry import UserHasher
from goblinshift.runs.finished import RunFinishedReporter

BEARER_SCHEME = "bearer"
# Métodos que nunca alteram estado (3.6): dispensam o CSRF.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_CHALLENGE = {"WWW-Authenticate": "Bearer"}
_CSRF_DETAIL = (
    f"Mutação pela sessão exige o header {CSRF_HEADER} com o valor do cookie {CSRF_COOKIE}, "
    "enviado pela própria origem."
)
# Classe de rota da telemetria → limite por minuto da conta. Envio e download de conteúdo ficam
# de fora: valem as transferências simultâneas (1.7).
_LIMITED_CLASSES: dict[RateLimitClass, RequestClass | None] = {
    RateLimitClass.READ: RequestClass.READ,
    RateLimitClass.COMMAND: RequestClass.COMMAND,
    RateLimitClass.RUN_CREATE: RequestClass.RUN_CREATE,
    RateLimitClass.TELEMETRY: RequestClass.TELEMETRY,
    RateLimitClass.TRANSFER: None,
}
# Rotas que a conta sem o aceite dos termos vigentes continua usando (ADR 029): ler e exportar a
# própria conta, aceitar os termos e reduzir o próprio acesso (sair de tudo, ver e revogar chaves,
# excluir a conta). O `POST /auth/logout` não autentica e nunca passa pelo bloqueio.
_TERMS_EXEMPT_ROUTES = frozenset(
    {
        ("GET", "/api/v1/me"),
        ("GET", "/api/v1/me/export"),
        ("POST", "/api/v1/me/terms/accept"),
        ("POST", "/api/v1/me/terms:accept"),
        ("DELETE", "/api/v1/me"),
        ("POST", "/auth/logout-all"),
        ("GET", "/api/v1/api-keys"),
        ("DELETE", "/api/v1/api-keys/{key_id}"),
        ("GET", "/api/v1/webhooks"),
        ("DELETE", "/api/v1/webhooks/{webhook_id}"),
    }
)


def get_session(request: Request) -> Iterator[Session]:
    """Uma Session por requisição; os serviços abrem transações curtas com `session.begin()`.

    Registrada com `scope="function"` (FastAPI ≥ 0.121): a Session fecha quando a rota
    termina, antes de a resposta ser enviada, e nunca fica *idle in transaction* durante
    um download por streaming.
    """
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        yield session


DbSession = Annotated[Session, Depends(get_session, scope="function")]


def get_storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


Storage = Annotated[FileStorage, Depends(get_storage)]


def get_run_finished(request: Request) -> RunFinishedReporter:
    """Emissor do `run.finished` (3.7) das Runs que a API termina (cancelamento na fila)."""
    reporter: RunFinishedReporter = request.app.state.run_finished
    return reporter


RunFinished = Annotated[RunFinishedReporter, Depends(get_run_finished)]


def terms_version(request: Request) -> str:
    """Versão vigente dos termos (`CURRENT_TERMS_VERSION`); os testes a trocam no `app.state`."""
    version: str = request.app.state.terms_version
    return version


def current_time() -> datetime:
    """O relógio da API; os testes o substituem por `app.dependency_overrides`."""
    return datetime.now(UTC)


Now = Annotated[datetime, Depends(current_time)]


def authenticate(request: Request, session: DbSession, now: Now) -> Principal:
    """Cookie de sessão **ou** `Authorization: Bearer <chave>` → Principal; senão 401.

    Os dois juntos são ambíguos → 400. Mutação por cookie passa pelo CSRF (403 `CSRF_FAILED`);
    a chave não usa cookie e dispensa o CSRF. Mesma resposta para credencial malformada,
    desconhecida, expirada, revogada ou de conta bloqueada: o cliente não aprende qual foi o
    caso. No servidor, o motivo da recusa da sessão vai no evento amplo da requisição
    (`auth.refusal`), sem linha de log, porque um cookie vencido se repete a cada requisição; a
    chave conhecida recusada vai ao log com o `user.hash` do dono, nunca com o identificador
    público, e a malformada ou desconhecida fica só como o 401 do evento.

    A ordem é: identificar (sem CSRF e sem gravar o uso da sessão), contar, conferir o CSRF e só
    então registrar o uso da sessão. Toda requisição autenticada conta no limite por conta, canal
    e classe de rota (1.7), inclusive a mutação que o CSRF recusa depois; acima dele, 429
    `RATE_LIMITED` com `Retry-After`, atribuído à conta no evento amplo. A recusa do CSRF não
    estende a sessão nem é atribuída à conta do cookie (fica na auditoria). Depois, conta do
    login sem o aceite dos termos vigentes recebe 403 `TERMS_NOT_ACCEPTED`, salvo nas rotas de
    `_TERMS_EXEMPT_ROUTES`. Tudo fica aqui para nenhuma rota escapar.
    """
    principal = _identify(request, session, now)
    route = _route_template(request)
    _count_request(request.method, route, session, principal, now)
    if principal.via == "session":
        _accept_session(request, session, principal, now)
    if (request.method, route) not in _TERMS_EXEMPT_ROUTES:
        _require_current_terms(session, principal, terms_version(request))
    return principal


def _identify(request: Request, session: Session, now: datetime) -> Principal:
    _reject_simultaneous_credentials(request)
    if SESSION_COOKIE in request.cookies:
        principal = _session_from_cookie(request, session, now)
        if principal is None:
            raise _unauthenticated("A sessão expirou ou foi encerrada; entre de novo.")
        return principal
    token = _bearer_token(request)
    hasher: UserHasher = request.app.state.user_hasher
    with session.begin():
        principal = authenticate_api_key(session, token, now, hasher=hasher)
    if principal is None:
        raise _unauthenticated("A chave de API é inválida, expirou ou foi revogada.")
    record_principal(principal.owner_id, principal.via)
    return principal


def _accept_session(
    request: Request, session: Session, principal: Principal, now: datetime
) -> None:
    if principal.session_id is None:
        raise RuntimeError("Principal de sessão sem session_id")
    if request.method not in SAFE_METHODS:
        _verify_csrf(request, session, principal, now)
    with session.begin():
        record_session_use(session, principal.session_id, now)
    # Depois do CSRF: o cookie vai junto no pedido forjado por outro site, e a recusa não é da
    # conta. Ela fica na auditoria.
    record_principal(principal.owner_id, principal.via)


CurrentPrincipal = Annotated[Principal, Depends(authenticate)]


def optional_session(request: Request, session: DbSession, now: Now) -> Principal | None:
    """Sessão do cookie, ou None sem sessão válida (`POST /auth/logout`).

    A mutação confere a mesma origem e o par cookie e header, com ou sem sessão, e não o HMAC:
    outro site não monta o par (o cookie é `__Host-`), então não derruba a sessão do usuário nem
    manda o navegador apagar os dados da origem (`Clear-Site-Data`). Sem o HMAC, a troca do
    segredo do CSRF não impede ninguém de sair (#442, 46a). A recusa com sessão válida vai à
    auditoria, como em `authenticate`.
    """
    _reject_simultaneous_credentials(request)
    principal = _session_from_cookie(request, session, now)
    if request.method not in SAFE_METHODS:
        _verify_csrf_pair(request, session, principal, now)
    # Sair não é uso: a sessão vai ser revogada, e o uso não é registrado.
    if principal is not None:
        record_principal(principal.owner_id, principal.via)
    return principal


OptionalSession = Annotated[Principal | None, Depends(optional_session)]


def require_scope(scope: Scope) -> Callable[..., Principal]:
    """Dependência que autentica e exige `scope`; sem ele → 403 `INSUFFICIENT_SCOPE`, auditado."""

    def check_scope(
        principal: CurrentPrincipal, request: Request, session: DbSession, now: Now
    ) -> Principal:
        if scope not in principal.scopes:
            _audit_failure(session, AuditEventType.ACCESS_DENIED, principal, request, now)
            raise ApiProblem(
                ProblemCode.INSUFFICIENT_SCOPE, f"A chave não tem o escopo {scope.value}."
            )
        return principal

    return check_scope


def require_session(
    principal: CurrentPrincipal, request: Request, session: DbSession, now: Now
) -> Principal:
    """Só sessão web (`/api-keys`, `DELETE /me`, `logout-all`).

    Chave → 403 `FORBIDDEN`, auditado como negação de autorização.
    """
    if principal.via != "session":
        _audit_failure(session, AuditEventType.ACCESS_DENIED, principal, request, now)
        raise ApiProblem(ProblemCode.FORBIDDEN, "Esta operação exige a sessão web, não uma chave.")
    return principal


SessionPrincipal = Annotated[Principal, Depends(require_session)]


def require_recent_session(
    principal: SessionPrincipal, request: Request, session: DbSession, now: Now
) -> Principal:
    """Sessão com login no provedor há no máximo `RECENT_AUTH_WINDOW` (10 min, fronteira
    inclusiva); senão 401 `REAUTH_REQUIRED`, auditado.
    """
    if principal.authenticated_at is None or now - principal.authenticated_at > RECENT_AUTH_WINDOW:
        _audit_failure(session, AuditEventType.REAUTH_REQUIRED, principal, request, now)
        raise ApiProblem(
            ProblemCode.REAUTH_REQUIRED, "Entre de novo no provedor para concluir esta operação."
        )
    return principal


RecentSessionPrincipal = Annotated[Principal, Depends(require_recent_session)]


def client_ip(request: Request) -> str | None:
    """IP do cliente, que o uvicorn resolve do `X-Forwarded-For` só vindo da borda confiável."""
    return request.client.host if request.client is not None else None


def _count_request(
    method: str, route: str, session: Session, principal: Principal, now: datetime
) -> None:
    request_class = _LIMITED_CLASSES[rate_limit_class(method, route)]
    if request_class is None:
        return
    try:
        with session.begin():
            count_request(session, principal.owner_id, principal.via, request_class, now)
    except RequestLimitExceededError as error:
        record_rate_limit(limited=True)
        # A recusa pelo limite é da conta, que é dona do balde, e o evento amplo a atribui a ela
        # (a sessão só registra a conta depois do CSRF, que vem a seguir). A recusa do CSRF não:
        # o pedido forjado leva o cookie da vítima, e ela fica na auditoria.
        record_principal(principal.owner_id, principal.via)
        raise ApiProblem(
            ProblemCode.RATE_LIMITED,
            f"A conta atingiu o limite de {REQUESTS_PER_MINUTE[request_class]} requisições por "
            "minuto desta classe de rota; tente de novo depois do Retry-After.",
            headers=retry_after(error.retry_after),
        ) from error
    record_rate_limit(limited=False)


def _require_current_terms(session: Session, principal: Principal, current_version: str) -> None:
    with session.begin():
        account = find_account(session, principal.owner_id)
    if account is None:
        raise _unauthenticated("A conta da credencial não existe mais.")
    if account.needs_terms_acceptance(current_version):
        raise ApiProblem(
            ProblemCode.TERMS_NOT_ACCEPTED,
            f"Aceite a versão {current_version} dos Termos de Uso e do Aviso de Privacidade "
            "(POST /api/v1/me/terms/accept) para continuar.",
        )


def _route_template(request: Request) -> str:
    """Template completo da rota, com os prefixos dos roteadores incluídos.

    O `scope["route"]` traz só o trecho do roteador mais interno; o caminho completo vem dos
    contextos que o FastAPI monta ao incluir os roteadores.
    """
    route = request.scope.get("route")
    for context in iter_route_contexts(request.app.routes):
        if context.original_route is route and context.path is not None:
            return context.path
    raise RuntimeError(f"rota autenticada fora do roteador da aplicação: {request.url.path}")


def _reject_simultaneous_credentials(request: Request) -> None:
    if SESSION_COOKIE in request.cookies and request.headers.getlist("authorization"):
        raise ApiProblem(
            ProblemCode.BAD_REQUEST,
            "Envie a sessão ou a chave de API, não as duas: credenciais simultâneas são ambíguas.",
        )


def _session_from_cookie(request: Request, session: Session, now: datetime) -> Principal | None:
    """A sessão do cookie, sem CSRF e sem gravar o uso; None sem cookie ou com sessão recusada."""
    token = request.cookies.get(SESSION_COOKIE)
    if token is None:
        return None
    with session.begin():
        resolved = resolve_session(session, token, now)
    if isinstance(resolved, SessionRefusal):
        record_auth_refusal(resolved.value)
        return None
    return resolved


def _verify_csrf(request: Request, session: Session, principal: Principal, now: datetime) -> None:
    web_identity: WebIdentityConfig = request.app.state.web_identity
    if principal.session_id is None:
        raise RuntimeError("Principal de sessão sem session_id")
    cross_site = cross_site_request(
        request.headers.get("sec-fetch-site"),
        request.headers.get("origin"),
        web_identity.public_origin,
    )
    token_matches = csrf_token_matches(
        web_identity.csrf_key,
        principal.session_id,
        request.cookies.get(CSRF_COOKIE),
        request.headers.get(CSRF_HEADER),
        previous_key=web_identity.csrf_previous_key,
    )
    if cross_site or not token_matches:
        _refuse_csrf(request, session, principal, now)


def _verify_csrf_pair(
    request: Request, session: Session, principal: Principal | None, now: datetime
) -> None:
    web_identity: WebIdentityConfig = request.app.state.web_identity
    cross_site = cross_site_request(
        request.headers.get("sec-fetch-site"),
        request.headers.get("origin"),
        web_identity.public_origin,
    )
    pair_matches = csrf_pair_matches(
        request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)
    )
    if cross_site or not pair_matches:
        _refuse_csrf(request, session, principal, now)


def _refuse_csrf(
    request: Request, session: Session, principal: Principal | None, now: datetime
) -> NoReturn:
    if principal is not None:
        # Transação própria, como em `_audit_failure`; agregada por conta e minuto, para que a
        # rajada forjada por outro site não inunde a auditoria.
        with session.begin():
            record_csrf_failure(session, user_id=principal.owner_id, ip=client_ip(request), now=now)
    raise ApiProblem(ProblemCode.CSRF_FAILED, _CSRF_DETAIL)


def _audit_failure(
    session: Session,
    event: AuditEventType,
    principal: Principal,
    request: Request,
    now: datetime,
) -> None:
    # Transação própria: a recusa interrompe a requisição, e o evento precisa ficar gravado.
    with session.begin():
        record_audit_event(
            session,
            event=event,
            user_id=principal.owner_id,
            ip=client_ip(request),
            outcome=AuditOutcome.FAILURE,
            now=now,
            actor=AuditActor.USER,
        )


def _bearer_token(request: Request) -> str:
    values = request.headers.getlist("authorization")
    if not values:
        raise _unauthenticated("Envie a chave de API no header Authorization: Bearer.")
    # Dois headers Authorization são ambíguos: nenhum deles é escolhido.
    if len(values) > 1:
        raise _unauthenticated("Envie um único header Authorization.")
    scheme, _, token = values[0].partition(" ")
    if scheme.lower() != BEARER_SCHEME or not token.strip():
        raise _unauthenticated("Envie a chave de API no header Authorization: Bearer.")
    return token.strip()


def _unauthenticated(detail: str) -> ApiProblem:
    return ApiProblem(ProblemCode.AUTHENTICATION_REQUIRED, detail, headers=_CHALLENGE)


# Escopos de 1.6 para as rotas de arquivos.
ReadFiles = Annotated[Principal, Depends(require_scope(Scope.FILES_READ))]
WriteFiles = Annotated[Principal, Depends(require_scope(Scope.FILES_WRITE))]
