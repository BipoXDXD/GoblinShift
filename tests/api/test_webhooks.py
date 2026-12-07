"""Rotas REST `/api/v1/webhooks`: CRUD, rotação de segredo, ping de teste e entregas (ADR 076)."""

import socket
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid7

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.entrypoints.api import webhooks as webhooks_route
from goblinshift.entrypoints.api.dependencies import current_time
from goblinshift.identity import ExternalIdentity, resolve_login
from goblinshift.identity.tables import audit_event
from goblinshift.platform.db import unit_of_work
from goblinshift.webhooks import ssrf as webhooks_ssrf
from goblinshift.webhooks.store import WebhookEvent, create_endpoint
from goblinshift.webhooks.tables import webhook_endpoint
from tests.api.files_support import bearer
from tests.api.session_support import open_session, session_headers
from tests.api.simulated_session import SimulatedSessions
from tests.api.support import assert_problem
from tests.identity.support import ALL_SCOPES, new_key, new_user

pytestmark = pytest.mark.integration

WEBHOOKS = "/api/v1/webhooks"
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
VALID_URL = "https://hooks.example.com/events"
VALID_BODY = {"url": VALID_URL, "events": ["run.succeeded", "run.failed"]}
_MAX_ACTIVE = 5
_MAX_STORED = 20

ENDPOINT_KEYS = {
    "id",
    "url",
    "events",
    "enabled",
    "secret_prefix",
    "created_at",
    "last_delivery",
}
DELIVERY_KEYS = {
    "id",
    "event_type",
    "status",
    "attempt_count",
    "http_status",
    "error_code",
    "latency_ms",
    "run_id",
    "created_at",
    "delivered_at",
}


def _public_addrinfo(
    host: str, port: int, *_args: object
) -> list[tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]]:
    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", port))]


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Evita DNS real, preservando `validate_webhook_url` e `resolve_and_validate_ips`."""
    real_resolve = webhooks_ssrf.resolve_and_validate_ips
    monkeypatch.setattr(
        webhooks_route,
        "resolve_and_validate_ips",
        lambda host, port=443: real_resolve(host, port, resolver=_public_addrinfo),
    )


@pytest.fixture
def sessions(app: FastAPI) -> SimulatedSessions:
    return SimulatedSessions(app, NOW, persisted=True)


def _create_webhook(
    client: TestClient,
    body: object = VALID_BODY,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = client.post(WEBHOOKS, json=body, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def _endpoint_count(factory: sessionmaker[Session], owner_id: UUID) -> int:
    with factory() as session:
        count: int = session.execute(
            select(func.count())
            .select_from(webhook_endpoint)
            .where(webhook_endpoint.c.owner_id == owner_id)
        ).scalar_one()
    return count


def _audit_events(factory: sessionmaker[Session], owner_id: UUID) -> list[tuple[str, str]]:
    with factory() as session:
        rows = session.execute(
            select(audit_event.c.event_type, audit_event.c.outcome)
            .where(audit_event.c.user_id == owner_id)
            .order_by(audit_event.c.id)
        ).all()
    return [(row.event_type, row.outcome) for row in rows]


def _external_account(factory: sessionmaker[Session]) -> UUID:
    identity = ExternalIdentity(
        issuer="https://accounts.google.com", subject=uuid7().hex, display_name="Sem termos"
    )
    with unit_of_work(factory) as session:
        result = resolve_login(session, identity, signup_open=True, now=NOW)
    assert isinstance(result, UUID)
    return result


# --- Criação, listagem e segredo único --------------------------------------------------------


def test_post_cria_webhook_e_devolve_segredo_uma_vez_com_no_store(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner)

    response = client.post(WEBHOOKS, json=VALID_BODY)

    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == ENDPOINT_KEYS | {"signing_secret"}
    assert body["url"] == VALID_URL
    assert set(body["events"]) == {"run.succeeded", "run.failed"}
    assert body["enabled"] is True
    assert body["last_delivery"] is None
    assert body["signing_secret"].startswith("whsec_")
    assert body["secret_prefix"] == body["signing_secret"][:12]
    assert _audit_events(factory, owner) == [("WEBHOOK_CREATED", "success")]


def test_get_lista_webhooks_sem_expor_segredo_nem_campos_internos(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    sessions.sign_in(new_user(factory))
    created = _create_webhook(client)

    response = client.get(WEBHOOKS)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) == {"data"}
    [listed] = payload["data"]
    assert set(listed) == ENDPOINT_KEYS
    assert listed["id"] == created["id"]
    assert listed["secret_prefix"] == created["secret_prefix"]
    assert created["signing_secret"] not in response.text
    for internal in ("owner_id", "secret_hash", "secret_ciphertext", "secret_nonce"):
        assert internal not in response.text


def test_post_normaliza_url_https_e_deduplica_eventos(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    sessions.sign_in(new_user(factory))

    created = _create_webhook(
        client,
        {
            "url": "HTTPS://Hooks.Example.COM:443/v1/hook?x=1",
            "events": ["run.failed", "run.succeeded", "run.failed"],
        },
    )

    assert created["url"] == "https://hooks.example.com/v1/hook?x=1"
    assert sorted(created["events"]) == ["run.failed", "run.succeeded"]


# --- Autorização, login recente e isolamento entre contas -------------------------------------


def test_post_e_rotate_secret_exigem_login_recente_401_reauth_required(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner, minutes_ago=11)

    stale_create = client.post(WEBHOOKS, json=VALID_BODY)

    assert_problem(stale_create, 401, "REAUTH_REQUIRED")
    assert _endpoint_count(factory, owner) == 0

    sessions.sign_in(owner, minutes_ago=10)
    created = _create_webhook(client)

    sessions.sign_in(owner, minutes_ago=11)
    stale_rotate = client.post(f"{WEBHOOKS}/{created['id']}/rotate-secret")

    assert_problem(stale_rotate, 401, "REAUTH_REQUIRED")
    sessions.sign_in(owner, minutes_ago=1)
    [listed] = client.get(WEBHOOKS).json()["data"]
    assert listed["secret_prefix"] == created["secret_prefix"]


@pytest.mark.parametrize(
    ("method", "path_suffix", "json_body"),
    [
        ("GET", "", None),
        ("POST", "", VALID_BODY),
        ("PATCH", "/{id}", {"enabled": False}),
        ("DELETE", "/{id}", None),
        ("POST", "/{id}/rotate-secret", None),
        ("POST", "/{id}/test", None),
        ("GET", "/{id}/deliveries", None),
    ],
)
def test_chave_de_api_e_bloqueada_com_403_em_todas_as_rotas_de_webhook(
    client: TestClient,
    factory: sessionmaker[Session],
    method: str,
    path_suffix: str,
    json_body: dict[str, Any] | None,
) -> None:
    owner = new_user(factory)
    token = new_key(factory, owner, scopes=ALL_SCOPES).token
    path = f"{WEBHOOKS}{path_suffix.replace('{id}', str(uuid7()))}"

    response = client.request(method, path, headers=bearer(token), json=json_body)

    assert_problem(response, 403, "FORBIDDEN")


def test_isolamento_entre_contas_responde_404_sem_alterar_recurso_alheio(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    owner, intruder = new_user(factory), new_user(factory)
    sessions.sign_in(owner)
    created = _create_webhook(client)
    webhook_id = created["id"]

    sessions.sign_in(intruder)
    assert client.get(WEBHOOKS).json() == {"data": []}
    for method, suffix, body in [
        ("PATCH", f"/{webhook_id}", {"enabled": False}),
        ("DELETE", f"/{webhook_id}", None),
        ("POST", f"/{webhook_id}/rotate-secret", None),
        ("POST", f"/{webhook_id}/test", None),
        ("GET", f"/{webhook_id}/deliveries", None),
    ]:
        response = client.request(method, f"{WEBHOOKS}{suffix}", json=body)
        problem = assert_problem(response, 404, "NOT_FOUND")
        assert problem.pop("instance") == f"{WEBHOOKS}{suffix}"
        for sensitive in (webhook_id, VALID_URL, created["secret_prefix"], str(owner)):
            assert sensitive not in str(problem)

    sessions.sign_in(owner)
    [still_intact] = client.get(WEBHOOKS).json()["data"]
    assert still_intact["enabled"] is True
    assert still_intact["secret_prefix"] == created["secret_prefix"]
    assert still_intact["last_delivery"] is None


# --- Validação de URL, anti-SSRF e corpo JSON -------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://hooks.example.com/events",
        "https://hooks.example.com:8443/events",
        "https://127.0.0.1/events",
        "https://localhost/events",
        "https://api.internal/events",
        "https://169.254.169.254/latest/meta-data",
        "https://user:pass@hooks.example.com/events",
        "https://hooks.example.com/events#frag",
    ],
)
def test_post_recusa_url_invalida_com_422_sem_gravar(
    client: TestClient,
    factory: sessionmaker[Session],
    sessions: SimulatedSessions,
    bad_url: str,
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner)

    response = client.post(WEBHOOKS, json={"url": bad_url, "events": ["run.succeeded"]})

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert problem["errors"][0]["field"] == "body.url"
    assert _endpoint_count(factory, owner) == 0


@pytest.mark.parametrize(
    "private_ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::ffff:127.0.0.1"]
)
def test_post_recusa_dns_nao_publico_com_422_sem_vazar_ip(
    client: TestClient,
    factory: sessionmaker[Session],
    sessions: SimulatedSessions,
    monkeypatch: pytest.MonkeyPatch,
    private_ip: str,
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner)
    real_resolve = webhooks_ssrf.resolve_and_validate_ips
    family = socket.AF_INET6 if ":" in private_ip else socket.AF_INET

    def bad_resolver(_host: str, port: int, *_args: object) -> list[tuple[Any, ...]]:
        sockaddr = (private_ip, port, 0, 0) if family == socket.AF_INET6 else (private_ip, port)
        return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]

    monkeypatch.setattr(
        webhooks_route,
        "resolve_and_validate_ips",
        lambda host, port=443: real_resolve(host, port, resolver=bad_resolver),
    )

    response = client.post(
        WEBHOOKS,
        json={"url": "https://rebind.example.com/hook", "events": ["run.succeeded"]},
    )

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    assert problem["errors"][0]["field"] == "body.url"
    assert private_ip not in response.text
    assert _endpoint_count(factory, owner) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"url": VALID_URL, "events": []},
        {"url": VALID_URL, "events": ["run.unknown"]},
        {"url": "https://a", "events": ["run.succeeded"]},
        {"url": "https://hooks.example.com/" + ("a" * 500), "events": ["run.succeeded"]},
        {**VALID_BODY, "owner_id": "00000000-0000-0000-0000-000000000001"},
        {**VALID_BODY, "enabled": False},
    ],
    ids=[
        "eventos-vazios",
        "evento-invalido",
        "url-curta",
        "url-longa",
        "extra-owner",
        "extra-enabled",
    ],
)
def test_post_payload_invalido_422_e_nul_400(
    client: TestClient,
    factory: sessionmaker[Session],
    sessions: SimulatedSessions,
    payload: dict[str, Any],
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner)

    assert_problem(client.post(WEBHOOKS, json=payload), 422, "VALIDATION_FAILED")
    assert_problem(
        client.post(WEBHOOKS, json={"url": VALID_URL + "\u0000", "events": ["run.succeeded"]}),
        400,
        "JSON_INVALID",
    )
    assert _endpoint_count(factory, owner) == 0


# --- Idempotência e limites -------------------------------------------------------------------


def test_post_idempotency_key_repetida_responde_409_com_id_sem_reexibir_segredo(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    owner, other = new_user(factory), new_user(factory)
    idem = {"Idempotency-Key": "webhook-idem-0001"}
    sessions.sign_in(owner)
    first = _create_webhook(client, headers=idem)

    replay = client.post(WEBHOOKS, json=VALID_BODY, headers=idem)

    body = assert_problem(replay, 409, "STATE_CONFLICT")
    assert first["id"] in body["detail"]
    assert first["signing_secret"] not in replay.text
    assert _endpoint_count(factory, owner) == 1
    assert _audit_events(factory, owner) == [("WEBHOOK_CREATED", "success")]

    sessions.sign_in(other)
    other_created = _create_webhook(client, headers=idem)
    assert other_created["id"] != first["id"]

    malformed = client.post(WEBHOOKS, json=VALID_BODY, headers={"Idempotency-Key": "short"})
    assert_problem(malformed, 400, "IDEMPOTENCY_KEY_INVALID")


def test_post_acima_do_limite_de_5_ativos_e_20_guardados_responde_409(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner)

    created_ids = [_create_webhook(client)["id"] for _ in range(_MAX_ACTIVE)]
    over_active = client.post(WEBHOOKS, json=VALID_BODY)
    assert_problem(over_active, 409, "STATE_CONFLICT")

    for endpoint_id in created_ids:
        assert client.delete(f"{WEBHOOKS}/{endpoint_id}").status_code == 204
    for _ in range(_MAX_STORED - _MAX_ACTIVE):
        new_id = _create_webhook(client)["id"]
        assert client.delete(f"{WEBHOOKS}/{new_id}").status_code == 204

    over_stored = client.post(WEBHOOKS, json=VALID_BODY)
    assert_problem(over_stored, 409, "STATE_CONFLICT")
    assert _endpoint_count(factory, owner) == _MAX_STORED


# --- Edição, exclusão lógica, rotação, ping de teste e entregas -------------------------------


def test_patch_pausa_reativa_atualiza_eventos_e_recusa_vazio_com_422(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    sessions.sign_in(new_user(factory))
    webhook_id = _create_webhook(client)["id"]

    assert_problem(client.patch(f"{WEBHOOKS}/{webhook_id}", json={}), 422, "VALIDATION_FAILED")
    assert_problem(
        client.patch(f"{WEBHOOKS}/{webhook_id}", json={"enabled": None, "events": None}),
        422,
        "VALIDATION_FAILED",
    )

    paused = client.patch(f"{WEBHOOKS}/{webhook_id}", json={"enabled": False})
    assert paused.status_code == 200, paused.text
    assert paused.json()["enabled"] is False
    assert set(paused.json()["events"]) == {"run.succeeded", "run.failed"}

    reconfigured = client.patch(
        f"{WEBHOOKS}/{webhook_id}",
        json={"enabled": True, "events": ["run.canceled"]},
    )
    assert reconfigured.status_code == 200, reconfigured.text
    assert reconfigured.json()["enabled"] is True
    assert reconfigured.json()["events"] == ["run.canceled"]

    missing = client.patch(f"{WEBHOOKS}/{uuid7()}", json={"enabled": False})
    assert_problem(missing, 404, "NOT_FOUND")


def test_delete_faz_soft_delete_audita_e_rotas_seguintes_respondem_404(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner)
    webhook_id = _create_webhook(client)["id"]

    deleted = client.delete(f"{WEBHOOKS}/{webhook_id}")
    assert deleted.status_code == 204
    assert deleted.content == b""

    assert client.get(WEBHOOKS).json() == {"data": []}
    assert _endpoint_count(factory, owner) == 1
    assert _audit_events(factory, owner) == [
        ("WEBHOOK_CREATED", "success"),
        ("WEBHOOK_DELETED", "success"),
    ]

    for method, suffix, body in [
        ("DELETE", f"/{webhook_id}", None),
        ("PATCH", f"/{webhook_id}", {"enabled": True}),
        ("POST", f"/{webhook_id}/rotate-secret", None),
        ("POST", f"/{webhook_id}/test", None),
        ("GET", f"/{webhook_id}/deliveries", None),
    ]:
        assert_problem(client.request(method, f"{WEBHOOKS}{suffix}", json=body), 404, "NOT_FOUND")


def test_rotate_secret_devolve_novo_segredo_com_no_store_e_audita(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    owner = new_user(factory)
    sessions.sign_in(owner)
    created = _create_webhook(client)
    webhook_id = created["id"]

    rotated = client.post(f"{WEBHOOKS}/{webhook_id}/rotate-secret")

    assert rotated.status_code == 200, rotated.text
    assert rotated.headers["cache-control"] == "no-store"
    body = rotated.json()
    assert set(body) == {"id", "secret_prefix", "signing_secret"}
    assert body["id"] == webhook_id
    assert body["signing_secret"].startswith("whsec_")
    assert body["signing_secret"] != created["signing_secret"]
    assert body["secret_prefix"] == body["signing_secret"][:12]

    [listed] = client.get(WEBHOOKS).json()["data"]
    assert listed["secret_prefix"] == body["secret_prefix"]
    assert body["signing_secret"] not in client.get(WEBHOOKS).text
    assert _audit_events(factory, owner) == [
        ("WEBHOOK_CREATED", "success"),
        ("WEBHOOK_SECRET_ROTATED", "success"),
    ]


def test_test_ping_enfileira_entrega_202_e_recusa_409_quando_pausado(
    client: TestClient, factory: sessionmaker[Session], sessions: SimulatedSessions
) -> None:
    sessions.sign_in(new_user(factory))
    webhook_id = _create_webhook(client)["id"]

    ping = client.post(f"{WEBHOOKS}/{webhook_id}/test")

    assert ping.status_code == 202, ping.text
    delivery = ping.json()
    assert set(delivery) == DELIVERY_KEYS
    assert delivery["event_type"] == "webhook.test"
    assert delivery["status"] == "pending"
    assert delivery["attempt_count"] == 0
    assert delivery["run_id"] is None

    deliveries = client.get(f"{WEBHOOKS}/{webhook_id}/deliveries")
    assert deliveries.status_code == 200, deliveries.text
    assert deliveries.json() == {"data": [delivery]}

    [listed] = client.get(WEBHOOKS).json()["data"]
    assert listed["last_delivery"] == delivery

    assert client.patch(f"{WEBHOOKS}/{webhook_id}", json={"enabled": False}).status_code == 200
    assert_problem(client.post(f"{WEBHOOKS}/{webhook_id}/test"), 409, "STATE_CONFLICT")


# --- Isenção de termos (ADR 029) e indisponibilidade de chave ---------------------------------


def test_terms_exempt_routes_permite_get_e_delete_sem_aceite_e_bloqueia_mutacoes(
    app: FastAPI, client: TestClient, factory: sessionmaker[Session]
) -> None:
    app.dependency_overrides[current_time] = lambda: NOW
    owner = _external_account(factory)
    with unit_of_work(factory) as session:
        created = create_endpoint(
            session,
            owner_id=owner,
            url=VALID_URL,
            events=[WebhookEvent.RUN_SUCCEEDED],
            encryption_key=app.state.settings.webhook_encryption_key(),
            now=NOW,
        )
    webhook_id = created.endpoint.id
    headers = session_headers(app, open_session(app, owner, authenticated_at=NOW, now=NOW))

    listed = client.get(WEBHOOKS, headers=headers)
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["data"]) == 1

    for method, suffix, body in [
        ("POST", "", VALID_BODY),
        ("PATCH", f"/{webhook_id}", {"enabled": False}),
        ("POST", f"/{webhook_id}/rotate-secret", None),
        ("POST", f"/{webhook_id}/test", None),
        ("GET", f"/{webhook_id}/deliveries", None),
    ]:
        assert_problem(
            client.request(method, f"{WEBHOOKS}{suffix}", headers=headers, json=body),
            403,
            "TERMS_NOT_ACCEPTED",
        )

    deleted = client.delete(f"{WEBHOOKS}/{webhook_id}", headers=headers)
    assert deleted.status_code == 204


def test_missing_encryption_key_responde_503_com_retry_after(
    app: FastAPI,
    client: TestClient,
    factory: sessionmaker[Session],
    sessions: SimulatedSessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions.sign_in(new_user(factory))
    webhook_id = _create_webhook(client)["id"]

    monkeypatch.setattr(
        app.state,
        "settings",
        app.state.settings.model_copy(
            update={
                "environment": "production",
                "webhook_secret_key": None,
                "webhook_secret_key_file": None,
            }
        ),
    )

    for suffix, body in [("", VALID_BODY), (f"/{webhook_id}/rotate-secret", None)]:
        response = client.post(f"{WEBHOOKS}{suffix}", json=body)
        assert_problem(response, 503, "SERVICE_UNAVAILABLE")
        assert response.headers["Retry-After"].isdigit()
