"""Resiliência local da API e borda com cadastro público aberto (GS_SIGNUP_MODE=open).

Testes estritamente locais (sem nenhuma requisição a produção): validam proteção por rate-limit
dos endpoints públicos e contas recém-criadas, teto de concorrência da API, exaustão de cota
diária (execuções e bytes em 24 h) e saúde de ``/livez`` e ``/readyz``.
"""

import re
import uuid
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import httpx2 as httpx
import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.capacity.tables import capacity_pool
from goblinshift.entrypoints.api import auth_login
from goblinshift.entrypoints.api.app import create_app
from goblinshift.entrypoints.api.concurrency import MAX_CONCURRENT_REQUESTS
from goblinshift.entrypoints.api.dependencies import current_time
from goblinshift.identity import CURRENT_TERMS_VERSION
from goblinshift.identity.tables import app_user
from goblinshift.platform.db import transaction_now, unit_of_work
from goblinshift.platform.settings import Settings
from tests.api.auth.support import (
    accounts,
    assert_login_failed,
    browser,
    build_login_app,
    delete_me_headers,
    login,
    login_settings,
    start_login,
)
from tests.api.files_support import create_upload, send_content
from tests.api.support import assert_problem
from tests.identity.fake_providers import FakeProviders
from tests.runs.support import finish_run, insert_finished_run
from tests.test_nginx_auth_limit import _location_directives

ROOT = Path(__file__).resolve().parents[2]
NGINX_TEMPLATE = ROOT / "docker" / "nginx" / "templates" / "default.conf.template"
NOW = datetime(2026, 12, 7, 12, 0, 15, tzinfo=UTC)
BLOCKING_PATH = "/api/v1/_test_resilience/blocking"
FAST_PATH = "/api/v1/_test_resilience/fast"


class _ConcurrencyGate:
    """Segura ``expected`` requisições simultâneas até ``release`` ser liberado."""

    def __init__(self, expected: int) -> None:
        self.expected = expected
        self.inside = 0
        self.all_entered = anyio.Event()
        self.release = anyio.Event()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _open_offline_settings() -> Settings:
    return Settings(environment="test", signup_mode="open", db_port=1, db_connect_timeout_s=1)


def _open_login_settings(
    db_settings: Settings,
    tmp_path: Path,
    *,
    quota_runs_per_24h: int = 30,
    quota_input_bytes_per_24h: int = 2 * 1024**3,
) -> Settings:
    return login_settings(db_settings, tmp_path).model_copy(
        update={
            "signup_mode": "open",
            "quota_runs_per_24h": quota_runs_per_24h,
            "quota_input_bytes_per_24h": quota_input_bytes_per_24h,
        }
    )


def _signup_and_accept_terms(
    stack: ExitStack,
    app: FastAPI,
    fake: FakeProviders,
    *,
    provider: str,
    subject: str,
) -> tuple[TestClient, dict[str, str]]:
    """Cria conta nova via OAuth com ``GS_SIGNUP_MODE=open`` e aceita os termos vigentes."""
    if provider == "google":
        fake.google_subject = subject
    else:
        fake.github_user_body = (
            f'{{"id": {int(subject)}, "login": "user-{subject}", "email": null}}'.encode()
        )
    client = stack.enter_context(browser(app))
    response = login(client, fake, provider)
    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/"
    headers = delete_me_headers(client)
    accepted = client.post(
        "/api/v1/me/terms/accept",
        json={"version": CURRENT_TERMS_VERSION},
        headers=headers,
    )
    assert accepted.status_code == 200, accepted.text
    return client, headers


@asynccontextmanager
async def _saturated(client: httpx.AsyncClient, gate: _ConcurrencyGate) -> AsyncIterator[None]:
    held: list[httpx.Response] = []

    async def hold() -> None:
        held.append(await client.get(BLOCKING_PATH))

    async with anyio.create_task_group() as group:
        for _ in range(MAX_CONCURRENT_REQUESTS):
            group.start_soon(hold)
        with anyio.fail_after(5):
            await gate.all_entered.wait()
        try:
            yield
        finally:
            gate.release.set()
    assert len(held) == MAX_CONCURRENT_REQUESTS
    assert all(item.status_code == 200 for item in held)


# --- Borda Nginx e endpoints públicos (sem banco / sem Docker) -------------------------------


def test_borda_protege_signup_e_rotas_publicas_com_rate_limit() -> None:
    template = NGINX_TEMPLATE.read_text(encoding="utf-8")
    locations = _location_directives(template)

    expected_zones = {
        "location /auth/": r"limit_req zone=auth burst=10 nodelay",
        "location /api/": r"limit_req zone=api burst=40 nodelay",
        "location = /api/v1/status": r"limit_req zone=service_status burst=10 nodelay",
        "location = /readyz": r"limit_req zone=readyz burst=10 nodelay",
        "location = /livez": r"limit_req zone=api burst=40 nodelay",
        "location = /docs": r"limit_req zone=api burst=40 nodelay",
        "location = /openapi.json": r"limit_req zone=api burst=40 nodelay",
    }
    for location, directive in expected_zones.items():
        body = locations[location]
        assert any(re.fullmatch(directive, line) for line in body), (location, body)
        assert any(line.startswith("error_page 429 = @") for line in body), (location, body)

    assert "limit_req_zone $client_limit_key zone=auth:10m rate=10r/m;" in template
    assert "limit_req_zone $client_limit_key zone=service_status:1m rate=5r/s;" in template
    assert "limit_req_zone $client_limit_key zone=readyz:1m rate=5r/s;" in template


def test_livez_e_readyz_com_signup_open_sem_banco() -> None:
    app = create_app(_open_offline_settings())
    assert app.state.web_identity.signup_open is True

    with TestClient(app) as client:
        live = client.get("/livez")
        ready = client.get("/readyz")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 503
    assert ready.json() == {"status": "not_ready"}
    assert "postgres" not in ready.text.lower()
    assert "sqlalchemy" not in ready.text.lower()


@pytest.mark.anyio
async def test_cap_de_concorrencia_com_signup_open_preserva_sondas_e_recupera() -> None:
    gate = _ConcurrencyGate(MAX_CONCURRENT_REQUESTS)
    app = create_app(_open_offline_settings())
    router = APIRouter()

    @router.get(BLOCKING_PATH)
    async def blocking() -> dict[str, bool]:
        gate.inside += 1
        if gate.inside == gate.expected:
            gate.all_entered.set()
        await gate.release.wait()
        return {"ok": True}

    @router.get(FAST_PATH)
    async def fast() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with _saturated(client, gate):
            saturated_api = await client.get(FAST_PATH)
            saturated_public = await client.get("/openapi.json")
            live = await client.get("/livez")
            ready = await client.get("/readyz")

            assert_problem(saturated_api, 503, "SERVICE_UNAVAILABLE")
            assert int(saturated_api.headers["Retry-After"]) >= 1
            assert_problem(saturated_public, 503, "SERVICE_UNAVAILABLE")
            assert int(saturated_public.headers["Retry-After"]) >= 1

            # Sondas ficam fora do middleware de concorrência: /livez segue 200 e /readyz responde
            # pelo próprio handler (JSON {"status": "not_ready"}, não 503 problem+json).
            assert live.status_code == 200
            assert live.json() == {"status": "ok"}
            assert ready.status_code == 503
            assert ready.headers["content-type"] == "application/json"
            assert ready.json() == {"status": "not_ready"}

        recovered = await client.get(FAST_PATH)
    assert recovered.status_code == 200
    assert recovered.json() == {"ok": True}


# --- Integração local (PostgreSQL Testcontainers + provedores OAuth falsos) -------------------


@pytest.mark.integration
def test_signup_open_ativa_conta_nova_e_aplica_teto_de_estados_de_login(
    db_settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth_login, "MAX_LIVE_LOGIN_STATES", 1)
    fake = FakeProviders()
    app = build_login_app(_open_login_settings(db_settings, tmp_path), fake)
    try:
        assert app.state.web_identity.signup_open is True
        with browser(app) as legitimate, browser(app) as flood:
            started = start_login(legitimate, "google")
            assert_login_failed(flood.get("/auth/login/google"))
            finished = legitimate.get(fake.consent(started.headers["location"]))
            assert finished.status_code == 303
            assert finished.headers["location"] == "/"

            me = legitimate.get("/api/v1/me")
            assert me.status_code == 200, me.text
            assert me.json()["terms"]["acceptance_required"] is True

        stored = accounts(app.state.session_factory)
        assert len(stored) == 1
        assert stored[0]["status"] == "active"
        with unit_of_work(app.state.session_factory) as session:
            awaiting = session.execute(select(app_user.c.awaiting_approval)).scalar_one()
            assert awaiting is False
    finally:
        app.state.engine.dispose()


@pytest.mark.integration
def test_signup_open_aplica_rate_limit_por_conta_sem_bloquear_outra_conta(
    db_settings: Settings, tmp_path: Path
) -> None:
    fake = FakeProviders()
    app = build_login_app(_open_login_settings(db_settings, tmp_path), fake)
    app.dependency_overrides[current_time] = lambda: NOW
    try:
        with ExitStack() as stack:
            first_client, first_headers = _signup_and_accept_terms(
                stack, app, fake, provider="google", subject="open-rate-1"
            )
            second_client, second_headers = _signup_and_accept_terms(
                stack, app, fake, provider="github", subject="10002"
            )
            payload = {"recipe_id": "csv-janitor", "recipe_version": 1, "parameters": {}}
            for _ in range(10):
                ok = first_client.post(
                    "/api/v1/runs?validate_only=true",
                    json=payload,
                    headers={**first_headers, "Idempotency-Key": uuid.uuid4().hex},
                )
                assert ok.status_code == 200, ok.text

            limited = first_client.post(
                "/api/v1/runs?validate_only=true",
                json=payload,
                headers={**first_headers, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert_problem(limited, 429, "RATE_LIMITED")
            assert int(limited.headers["Retry-After"]) >= 1

            other = second_client.post(
                "/api/v1/runs?validate_only=true",
                json=payload,
                headers={**second_headers, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert other.status_code == 200, other.text
    finally:
        app.state.engine.dispose()


@pytest.mark.integration
def test_signup_open_aplica_cota_diaria_de_execucoes_e_bytes(
    db_settings: Settings, tmp_path: Path
) -> None:
    fake = FakeProviders()
    app = build_login_app(
        _open_login_settings(
            db_settings,
            tmp_path,
            quota_runs_per_24h=2,
            quota_input_bytes_per_24h=12,
        ),
        fake,
    )
    factory: sessionmaker[Session] = app.state.session_factory
    try:
        with ExitStack() as stack:
            first_client, first_headers = _signup_and_accept_terms(
                stack, app, fake, provider="google", subject="open-quota-1"
            )
            second_client, second_headers = _signup_and_accept_terms(
                stack, app, fake, provider="github", subject="20002"
            )
            stored = accounts(factory)
            first_owner = next(a["id"] for a in stored if a["subject"] == "open-quota-1")

            content = b"a,b\n1,2\n"  # 8 bytes: 2x cabe em runs=2, mas 8+8=16 > 12 bytes
            item1 = create_upload(first_client, first_headers, size=len(content))
            send_content(first_client, first_headers, item1, content)
            run1 = first_client.post(
                "/api/v1/runs",
                json={
                    "recipe_id": "csv-janitor",
                    "recipe_version": 1,
                    "input_upload_ids": [item1["id"]],
                    "parameters": {},
                },
                headers={**first_headers, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert run1.status_code == 202, run1.text
            finish_run(factory, uuid.UUID(run1.json()["id"]))

            item2 = create_upload(first_client, first_headers, size=len(content))
            send_content(first_client, first_headers, item2, content)
            bytes_exhausted = first_client.post(
                "/api/v1/runs",
                json={
                    "recipe_id": "csv-janitor",
                    "recipe_version": 1,
                    "input_upload_ids": [item2["id"]],
                    "parameters": {},
                },
                headers={**first_headers, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert_problem(bytes_exhausted, 429, "QUOTA_EXCEEDED")
            assert int(bytes_exhausted.headers["Retry-After"]) >= 60

            # Esgota também a cota de execuções por 24h (2/2) com outra entrada pequena.
            with factory() as session:
                db_now = transaction_now(session)
            insert_finished_run(factory, first_owner, db_now - timedelta(minutes=30))
            tiny = b"a\n"  # 2 bytes: caberia em 12 bytes (8 + 2 = 10 <= 12), mas runs=2 esgotou
            item3 = create_upload(first_client, first_headers, size=len(tiny))
            send_content(first_client, first_headers, item3, tiny)
            runs_exhausted = first_client.post(
                "/api/v1/runs",
                json={
                    "recipe_id": "csv-janitor",
                    "recipe_version": 1,
                    "input_upload_ids": [item3["id"]],
                    "parameters": {},
                },
                headers={**first_headers, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert_problem(runs_exhausted, 429, "QUOTA_EXCEEDED")
            assert int(runs_exhausted.headers["Retry-After"]) >= 60

            # Segunda conta recém-cadastrada mantém cota independente.
            other_item = create_upload(second_client, second_headers, size=len(tiny))
            send_content(second_client, second_headers, other_item, tiny)
            other_run = second_client.post(
                "/api/v1/runs",
                json={
                    "recipe_id": "csv-janitor",
                    "recipe_version": 1,
                    "input_upload_ids": [other_item["id"]],
                    "parameters": {},
                },
                headers={**second_headers, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert other_run.status_code == 202, other_run.text
            assert str(first_owner) not in other_run.text
    finally:
        app.state.engine.dispose()


@pytest.mark.integration
def test_livez_e_readyz_saudaveis_com_signup_open_e_banco_pronto(
    db_settings: Settings, tmp_path: Path
) -> None:
    fake = FakeProviders()
    app = build_login_app(_open_login_settings(db_settings, tmp_path), fake)
    try:
        with browser(app) as client:
            live = client.get("/livez")
            ready = client.get("/readyz")
            # Garante também que o ambiente global tem capacidade positiva no pool de testes.
            with unit_of_work(app.state.session_factory) as session:
                session.execute(
                    update(capacity_pool)
                    .where(capacity_pool.c.scope == "global")
                    .values(reserved=0)
                )
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready"}
    finally:
        app.state.engine.dispose()
