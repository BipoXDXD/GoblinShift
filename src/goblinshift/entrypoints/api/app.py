"""Fábrica da aplicação FastAPI.

Executada com `uvicorn goblinshift.entrypoints.api.app:create_app --factory`.
"""

import logging
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from functools import partial
from importlib.metadata import version
from typing import Any

from fastapi import APIRouter, Depends, FastAPI
from opentelemetry.sdk.trace.export import SpanExporter
from starlette.middleware.sessions import SessionMiddleware

from goblinshift.entrypoints.api import (
    api_docs,
    api_keys,
    artifact_reuse,
    artifacts,
    auth_login,
    auth_session,
    catalog,
    health,
    me,
    me_delete,
    me_export,
    me_terms,
    presets,
    runs,
    runs_artifacts,
    runs_cancel,
    status,
    telemetry_client,
    uploads,
    webhooks,
)
from goblinshift.entrypoints.api.concurrency import (
    MAX_CONCURRENT_REQUESTS,
    ConcurrencyLimitMiddleware,
)
from goblinshift.entrypoints.api.cookies import (
    LOGIN_COOKIE,
    LOGIN_COOKIE_MAX_AGE_S,
    LOGIN_COOKIE_PATH,
)
from goblinshift.entrypoints.api.problems import (
    PROBLEM_RESPONSES,
    PUBLIC_PROBLEM_RESPONSES,
    install_problem_handlers,
    normalize_problem_responses,
)
from goblinshift.entrypoints.api.query_guard import (
    reject_unknown_public_query,
    reject_unknown_query,
)
from goblinshift.entrypoints.api.saturation import saturation_reporting
from goblinshift.entrypoints.api.security_headers import SecurityHeadersMiddleware
from goblinshift.entrypoints.api.transfers import TransferTimeouts
from goblinshift.entrypoints.api.wide_event import WideEventMiddleware, count_queries
from goblinshift.files.storage import FileStorage
from goblinshift.identity import CURRENT_TERMS_VERSION
from goblinshift.platform.db import make_engine, make_session_factory
from goblinshift.platform.schema import read_code_revisions
from goblinshift.platform.settings import Settings, load_settings_or_exit
from goblinshift.platform.telemetry import UserHasher, configure_logging, configure_tracing
from goblinshift.runs.finished import RunFinishedReporter
from goblinshift.runs.quotas import QuotaLimits

API_PREFIX = "/api/v1"

logger = logging.getLogger(__name__)


class _GoblinShiftAPI(FastAPI):
    def openapi(self) -> dict[str, Any]:
        cached_schema = self.openapi_schema
        schema = super().openapi()
        if schema is not cached_schema:
            normalize_problem_responses(schema)
        return schema


# Espera máxima por uma conexão do pool numa requisição. A autenticação abre 3 a 4 transações curtas
# por requisição; com os 5 s das settings, um pool esgotado seguraria o pedido por até 20 s antes do
# 503. Meio segundo basta para uma vaga voltar com tráfego normal. O worker e a manutenção mantêm o
# `db_pool_timeout_s` das settings, e as escritas que encerram uma transferência (concluir o envio,
# devolver a vaga) repetem até ele (`retry_on_pool_timeout`): não podem perder um envio já feito.
API_DB_POOL_TIMEOUT_S: float = 0.5


def create_app(
    settings: Settings | None = None,
    *,
    span_exporter: SpanExporter | None = None,
    readiness_clock: Callable[[], float] = time.monotonic,
) -> FastAPI:
    """`span_exporter` substitui o exportador OTLP nos testes do evento amplo, e
    `readiness_clock`, o relógio da validade do resultado do `/readyz`."""
    # Antes das settings: a configuração inválida sai como linha JSON, não como traceback cru.
    configure_logging()
    if settings is None:
        settings = load_settings_or_exit(logger)
    # Lidos já na subida: em produção, sem os segredos ou sem o executor-ctl e a imagem do
    # executor, a API não sobe (em vez de falhar no primeiro pedido).
    settings.cursor_signing_key()
    user_hasher = UserHasher(settings.user_hash_key())
    executor_image = settings.executor_image_for_runs()
    web_identity = settings.web_identity()
    settings.webhook_encryption_key()
    engine = make_engine(settings.model_copy(update={"db_pool_timeout_s": API_DB_POOL_TIMEOUT_S}))
    code_heads, known_revisions = read_code_revisions(str(settings.alembic_ini))

    @asynccontextmanager
    async def lifespan(running: FastAPI) -> AsyncGenerator[None]:
        # A parada roda também quando a tarefa do lifespan é cancelada ou interrompida: o
        # cancelamento chega no `yield` e segue propagando depois dos passos abaixo.
        try:
            async with saturation_reporting(running.state.tracing.tracer):
                yield
        finally:
            try:
                engine.dispose()
            except Exception:
                # Registrada e não relançada: assim a falha da API que já propaga não é
                # trocada pela do `dispose`.
                logger.exception("liberação do banco falhou: conexões podem ter ficado abertas")
            finally:
                try:
                    # O pool HTTP do login (`auth_login.install`); o httpcore blinda o
                    # fechamento contra o cancelamento da parada.
                    await running.state.login_transport.aclose()
                except Exception:
                    logger.exception("liberação do pool HTTP do login falhou")
                finally:
                    # Por último: depois do encerramento, o processador descarta em silêncio
                    # todo span novo. O que rodar antes daqui na parada ainda entra no lote,
                    # inclusive a janela final de saturação, relatada ao sair do `async with`.
                    running.state.tracing.shut_down()

    app = _GoblinShiftAPI(
        title="GoblinShift",
        # A versão do contrato é a do pacote, a mesma do arquivo versionado (gs-export-openapi),
        # e não a do deploy: o commit em produção não aparece no /openapi.json público.
        version=version("goblinshift"),
        lifespan=lifespan,
        # A /docs é a do api_docs.py (Swagger UI da própria origem, com CSP). Uma documentação
        # só, sem o redirect OAuth do Swagger, que nada usa: cada rota pública a mais entra na
        # allowlist da matriz de autorização.
        docs_url=None,
        openapi_url="/openapi.json",
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
    )
    app.state.settings = settings
    app.state.user_hasher = user_hasher
    app.state.executor_image = executor_image
    app.state.quota_defaults = QuotaLimits.from_settings(settings)
    app.state.web_identity = web_identity
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.readiness = health.ReadinessCache(
        partial(health.database_is_ready, engine, code_heads, known_revisions),
        clock=readiness_clock,
    )
    app.state.storage = FileStorage(settings.storage_root)
    app.state.transfer_timeouts = TransferTimeouts()
    app.state.terms_version = CURRENT_TERMS_VERSION

    # Antes dos handlers: fica por dentro do `RequestContextMiddleware`, que dá o `request_id` à
    # recusa, e por fora da rota, que devolve a vaga ao terminar, com sucesso ou exceção.
    app.add_middleware(ConcurrencyLimitMiddleware, limit=MAX_CONCURRENT_REQUESTS)
    install_problem_handlers(app)
    # Cookie de login (ADR 025): só o marcador do estado do Authlib, cujo conteúdo fica em
    # `login_state`. Middleware ASGI puro; só regrava o cookie quando a sessão de login muda, o que
    # só as rotas de `/auth` fazem.
    app.add_middleware(
        SessionMiddleware,
        secret_key=web_identity.login_cookie_key.decode(),
        session_cookie=LOGIN_COOKIE,
        max_age=LOGIN_COOKIE_MAX_AGE_S,
        path=LOGIN_COOKIE_PATH,
        same_site="lax",
        https_only=True,
    )
    # Por fora da sessão de login: os cabeçalhos valem também para as respostas de erro. O HSTS
    # fica só no Nginx, que o manda em toda resposta do domínio, inclusive as da SPA.
    app.add_middleware(SecurityHeadersMiddleware, hsts=False)
    # Depois dos handlers e dos demais middlewares: o último acrescentado fica por fora e vê o
    # status final, inclusive o 500 dos handlers.
    app.add_middleware(WideEventMiddleware, hasher=user_hasher)
    count_queries(engine)
    auth_login.install(app, web_identity)

    app.include_router(health.router)
    app.include_router(api_docs.router)
    app.include_router(auth_login.router)
    app.include_router(auth_session.router)
    # Sem principal (D9): o estado do serviço serve justamente quando o login falha. Fica fora do
    # roteador de `/api`, cuja guarda de query depende da autenticação.
    app.include_router(
        status.router,
        prefix=API_PREFIX,
        responses=PUBLIC_PROBLEM_RESPONSES,
        dependencies=[Depends(reject_unknown_public_query)],
    )
    api = APIRouter(
        prefix=API_PREFIX,
        responses=PROBLEM_RESPONSES,
        dependencies=[Depends(reject_unknown_query)],
    )
    api.include_router(catalog.router)
    api.include_router(me.router)
    api.include_router(me_delete.router)
    api.include_router(me_export.router)
    api.include_router(me_terms.router)
    api.include_router(api_keys.router)
    api.include_router(webhooks.router)
    api.include_router(uploads.router)
    api.include_router(artifacts.router)
    api.include_router(artifact_reuse.router)
    api.include_router(presets.router)
    api.include_router(runs.router)
    api.include_router(runs_cancel.router)
    api.include_router(runs_artifacts.router)
    api.include_router(telemetry_client.router)
    app.include_router(api)

    app.state.tracing = configure_tracing(app, engine, settings, span_exporter)
    app.state.run_finished = RunFinishedReporter(
        app.state.session_factory, user_hasher, app.state.tracing.tracer
    )
    return app
