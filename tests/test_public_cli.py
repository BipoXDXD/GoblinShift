"""Testes da CLI pública `gs` (`goblinshift.entrypoints.cli`) via `httpx2.MockTransport`."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
import pytest

from goblinshift.entrypoints.cli import (
    DEFAULT_TIMEOUT,
    EXIT_FAILURE,
    EXIT_OK,
    EXIT_USAGE,
    _ApiClient,
    _SecretKey,
    main,
)

SAMPLE_KEY = "gsk_0123456789abcdef_secret_value_for_tests"
BASE_URL = "https://api.example.test"


def _auth_env(api_key: str | None = SAMPLE_KEY, api_url: str = BASE_URL) -> dict[str, str]:
    env: dict[str, str] = {"GS_API_URL": api_url}
    if api_key is not None:
        env["GS_API_KEY"] = api_key
    return env


def _json_response(
    status_code: int, payload: object, headers: dict[str, str] | None = None
) -> httpx2.Response:
    return httpx2.Response(
        status_code,
        json=payload,
        headers=headers,
    )


def _problem_response(
    status_code: int,
    code: str,
    detail: str,
    *,
    headers: dict[str, str] | None = None,
    errors: list[dict[str, str]] | None = None,
) -> httpx2.Response:
    body: dict[str, Any] = {
        "type": f"https://goblinshift.dev/problems/{code.lower().replace('_', '-')}",
        "title": "Erro",
        "status": status_code,
        "detail": detail,
        "code": code,
        "request_id": str(uuid4()),
    }
    if errors is not None:
        body["errors"] = errors
    return httpx2.Response(
        status_code,
        json=body,
        headers={"Content-Type": "application/problem+json", **(headers or {})},
    )


def test_timeout_explicito_da_cli() -> None:
    expected = httpx2.Timeout(60.0, connect=10.0, write=300.0)
    assert expected == DEFAULT_TIMEOUT
    assert DEFAULT_TIMEOUT.connect == 10.0
    assert DEFAULT_TIMEOUT.read == 60.0
    assert DEFAULT_TIMEOUT.write == 300.0


def test_recipes_funciona_sem_api_key_via_catalog(capsys: pytest.CaptureFixture[str]) -> None:
    seen_auth: list[str | None] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_auth.append(request.headers.get("authorization"))
        assert request.method == "GET"
        assert request.url.path == "/api/v1/catalog"
        return _json_response(
            200,
            {
                "recipes": [
                    {
                        "recipe_id": "csv-janitor",
                        "versions": [
                            {"version": 1, "status": "deprecated"},
                            {"version": 2, "status": "current"},
                        ],
                    },
                    {
                        "recipe_id": "image-forge",
                        "versions": [{"version": 2, "status": "current"}],
                    },
                ]
            },
        )

    code = main(
        ["recipes"],
        transport=httpx2.MockTransport(handler),
        env=_auth_env(api_key=None),
    )

    assert code == EXIT_OK
    assert seen_auth == [None]
    out = capsys.readouterr().out
    assert "csv-janitor: v1 (deprecated), v2 (current)" in out
    assert "image-forge: v2 (current)" in out


def test_recipes_sem_api_key_faz_fallback_para_openapi_quando_catalog_exige_auth(
    capsys: pytest.CaptureFixture[str],
) -> None:
    paths_seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        paths_seen.append(request.url.path)
        if request.url.path == "/api/v1/catalog":
            return _problem_response(401, "AUTHENTICATION_REQUIRED", "Autenticação necessária.")
        if request.url.path == "/openapi.json":
            return _json_response(
                200,
                {
                    "paths": {
                        "/api/v1/runs": {
                            "post": {
                                "requestBody": {
                                    "content": {
                                        "application/json": {
                                            "schema": {
                                                "allOf": [
                                                    {"type": "object"},
                                                    {
                                                        "oneOf": [
                                                            {
                                                                "properties": {
                                                                    "recipe_id": {
                                                                        "const": "image-forge"
                                                                    },
                                                                    "recipe_version": {"const": 2},
                                                                    "parameters": {
                                                                        "type": "object",
                                                                        "properties": {
                                                                            "fit": {
                                                                                "type": "string"
                                                                            }
                                                                        },
                                                                    },
                                                                }
                                                            }
                                                        ]
                                                    },
                                                ]
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                },
            )
        raise AssertionError(f"rota inesperada: {request.url.path}")

    code = main(
        ["recipes", "--json"],
        transport=httpx2.MockTransport(handler),
        env=_auth_env(api_key=None),
    )

    assert code == EXIT_OK
    assert paths_seen == ["/api/v1/catalog", "/openapi.json"]
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["recipes"][0]["recipe_id"] == "image-forge"
    assert parsed["recipes"][0]["versions"][0]["version"] == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "csv-janitor", "a.csv"],
        ["status", str(uuid4())],
        ["download", str(uuid4())],
        ["reuse", str(uuid4())],
    ],
)
def test_comandos_autenticados_exigem_api_key_com_exit_2(
    argv: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if argv[0] == "run":
        target = tmp_path / "a.csv"
        target.write_bytes(b"a,b\n1,2\n")
        argv = ["run", "csv-janitor", str(target)]

    called = False

    def handler(_request: httpx2.Request) -> httpx2.Response:
        nonlocal called
        called = True
        return _json_response(200, {})

    code = main(
        argv,
        transport=httpx2.MockTransport(handler),
        env={"GS_API_URL": BASE_URL},
    )

    assert code == EXIT_USAGE
    assert called is False
    assert "GS_API_KEY" in capsys.readouterr().err


def test_run_fluxo_completo_upload_put_run_poll_download(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    input_file = tmp_path / "foto.png"
    input_bytes = b"\x89PNG\r\n\x1a\nfake-image-bytes"
    input_file.write_bytes(input_bytes)
    input_sha = hashlib.sha256(input_bytes).hexdigest()

    out_dir = tmp_path / "saida"
    upload_id = str(uuid4())
    run_id = str(uuid4())
    output_artifact_id = str(uuid4())
    report_artifact_id = str(uuid4())
    output_bytes = b"processed-webp-bytes"

    calls: list[tuple[str, str]] = []
    sleeps: list[float] = []
    poll_count = 0
    seen_run_body: dict[str, Any] = {}
    seen_idempotency_keys: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal poll_count
        calls.append((request.method, request.url.path))
        assert request.headers.get("authorization") == f"Bearer {SAMPLE_KEY}"

        if request.method == "GET" and request.url.path == "/api/v1/catalog":
            return _json_response(
                200,
                {
                    "recipes": [
                        {
                            "recipe_id": "image-forge",
                            "versions": [
                                {"version": 1, "status": "deprecated"},
                                {"version": 2, "status": "current"},
                            ],
                        }
                    ]
                },
            )
        if request.method == "POST" and request.url.path == "/api/v1/uploads":
            key = request.headers.get("idempotency-key")
            assert key and 16 <= len(key) <= 64
            seen_idempotency_keys.append(key)
            body = json.loads(request.content)
            assert body == {"items": [{"name": "foto.png", "size": len(input_bytes)}]}
            return _json_response(
                201,
                {
                    "items": [
                        {
                            "id": upload_id,
                            "name": "foto.png",
                            "size": len(input_bytes),
                            "state": "created",
                            "expires_at": "2026-12-07T00:00:00Z",
                            "content": {
                                "method": "PUT",
                                "url": f"/api/v1/uploads/{upload_id}/content",
                                "headers": {"Content-Type": "application/octet-stream"},
                            },
                        }
                    ]
                },
            )
        if request.method == "PUT" and request.url.path == f"/api/v1/uploads/{upload_id}/content":
            assert request.headers.get("content-type") == "application/octet-stream"
            assert request.content == input_bytes
            return _json_response(
                200,
                {
                    "id": upload_id,
                    "state": "ready",
                    "size": len(input_bytes),
                    "sha256": input_sha,
                },
            )
        if request.method == "POST" and request.url.path == "/api/v1/runs":
            key = request.headers.get("idempotency-key")
            assert key and 16 <= len(key) <= 64
            seen_idempotency_keys.append(key)
            seen_run_body.update(json.loads(request.content))
            return _json_response(
                202,
                {
                    "id": run_id,
                    "recipe_id": "image-forge",
                    "recipe_version": 2,
                    "status": "queued",
                },
            )
        if request.method == "GET" and request.url.path == f"/api/v1/runs/{run_id}":
            poll_count += 1
            if poll_count == 1:
                return _json_response(
                    200,
                    {
                        "id": run_id,
                        "recipe_id": "image-forge",
                        "recipe_version": 2,
                        "status": "running",
                        "progress": {"phase": "processing", "processed": 0, "total": 1},
                    },
                    headers={"Retry-After": "1"},
                )
            return _json_response(
                200,
                {
                    "id": run_id,
                    "recipe_id": "image-forge",
                    "recipe_version": 2,
                    "status": "succeeded",
                    "progress": {"phase": None, "processed": 1, "total": 1},
                    "summary": {"inputs": 1, "ok": 1, "rejected": 0, "duplicates": 0, "outputs": 1},
                },
            )
        if request.method == "GET" and request.url.path == f"/api/v1/runs/{run_id}/results":
            return _json_response(
                200,
                {
                    "published": True,
                    "expires_at": "2026-12-08T00:00:00Z",
                    "artifacts": [
                        {
                            "artifact_id": output_artifact_id,
                            "logical_name": "foto.webp",
                            "role": "output",
                            "file_name": "foto.webp",
                            "availability": "available",
                            "source_artifact_id": None,
                        },
                        {
                            "artifact_id": report_artifact_id,
                            "logical_name": "report.json",
                            "role": "report",
                            "file_name": "report.json",
                            "availability": "available",
                            "source_artifact_id": None,
                        },
                    ],
                },
            )
        if (
            request.method == "GET"
            and request.url.path == f"/api/v1/artifacts/{output_artifact_id}/download"
        ):
            return httpx2.Response(200, content=output_bytes)
        raise AssertionError(f"requisição inesperada: {request.method} {request.url.path}")

    code = main(
        [
            "run",
            "image-forge",
            str(input_file),
            "--param",
            "output_format=webp",
            "--param",
            "max_width=1600",
            "--param",
            "webp_lossless=false",
            "--param",
            'tags=["a","b"]',
            "--wait",
            "--out",
            str(out_dir),
            "--json",
        ],
        transport=httpx2.MockTransport(handler),
        sleeper=sleeps.append,
        env=_auth_env(),
    )

    assert code == EXIT_OK
    assert calls == [
        ("GET", "/api/v1/catalog"),
        ("POST", "/api/v1/uploads"),
        ("PUT", f"/api/v1/uploads/{upload_id}/content"),
        ("POST", "/api/v1/runs"),
        ("GET", f"/api/v1/runs/{run_id}"),
        ("GET", f"/api/v1/runs/{run_id}"),
        ("GET", f"/api/v1/runs/{run_id}/results"),
        ("GET", f"/api/v1/artifacts/{output_artifact_id}/download"),
    ]
    assert sleeps == [1.0]
    assert len(set(seen_idempotency_keys)) == 2
    assert seen_run_body == {
        "recipe_id": "image-forge",
        "recipe_version": 2,
        "input_upload_ids": [upload_id],
        "parameters": {
            "output_format": "webp",
            "max_width": 1600,
            "webp_lossless": False,
            "tags": ["a", "b"],
        },
    }
    assert (out_dir / "foto.webp").read_bytes() == output_bytes
    assert not (out_dir / "report.json").exists()
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["status"] == "succeeded"
    assert out_json["downloaded_files"] == [str(out_dir / "foto.webp")]


def test_run_com_preset_usa_rota_de_preset_e_sem_wait_retorna_imediato(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_file = tmp_path / "dados.csv"
    csv_bytes = b"a,b\n1,2\n"
    csv_file.write_bytes(csv_bytes)
    csv_sha = hashlib.sha256(csv_bytes).hexdigest()
    preset_id = str(uuid4())
    upload_id = str(uuid4())
    run_id = str(uuid4())

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST" and request.url.path == "/api/v1/uploads":
            return _json_response(
                201,
                {
                    "items": [
                        {
                            "id": upload_id,
                            "name": "dados.csv",
                            "size": len(csv_bytes),
                            "state": "created",
                            "content": {
                                "method": "PUT",
                                "url": f"/api/v1/uploads/{upload_id}/content",
                                "headers": {"Content-Type": "application/octet-stream"},
                            },
                        }
                    ]
                },
            )
        if request.method == "PUT" and request.url.path == f"/api/v1/uploads/{upload_id}/content":
            return _json_response(
                200, {"id": upload_id, "state": "ready", "size": len(csv_bytes), "sha256": csv_sha}
            )
        if request.method == "POST" and request.url.path == f"/api/v1/presets/{preset_id}/runs":
            assert json.loads(request.content) == {"input_upload_ids": [upload_id]}
            return _json_response(202, {"id": run_id, "status": "queued"})
        raise AssertionError(f"rota inesperada: {request.method} {request.url.path}")

    code = main(
        ["run", "csv-janitor", str(csv_file), "--preset", preset_id],
        transport=httpx2.MockTransport(handler),
        env=_auth_env(),
    )

    assert code == EXIT_OK
    assert f"Run {run_id}: queued" in capsys.readouterr().out


def test_run_wait_falha_quando_execucao_termina_failed(
    tmp_path: Path,
) -> None:
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"%PDF-1.7\n")
    f_sha = hashlib.sha256(b"%PDF-1.7\n").hexdigest()
    upload_id = str(uuid4())
    run_id = str(uuid4())

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST" and request.url.path == "/api/v1/uploads":
            return _json_response(201, {"items": [{"id": upload_id}]})
        if request.method == "PUT":
            return _json_response(200, {"id": upload_id, "state": "ready", "sha256": f_sha})
        if request.method == "POST" and request.url.path == "/api/v1/runs":
            return _json_response(202, {"id": run_id, "status": "queued"})
        if request.method == "GET" and request.url.path == f"/api/v1/runs/{run_id}":
            return _json_response(
                200,
                {
                    "id": run_id,
                    "recipe_id": "pdf-press",
                    "recipe_version": 2,
                    "status": "failed",
                    "error": {"code": "PDF_INVALID", "message": "PDF danificado."},
                },
            )
        raise AssertionError(f"rota inesperada: {request.method} {request.url.path}")

    code = main(
        ["run", "pdf-press", str(f), "--version", "2", "--wait"],
        transport=httpx2.MockTransport(handler),
        env=_auth_env(),
    )

    assert code == EXIT_FAILURE


def test_status_e_validacao_uuid(capsys: pytest.CaptureFixture[str]) -> None:
    run_id = str(uuid4())

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET"
        assert request.url.path == f"/api/v1/runs/{run_id}"
        return _json_response(
            200,
            {
                "id": run_id,
                "recipe_id": "csv-janitor",
                "recipe_version": 2,
                "status": "running",
                "progress": {"phase": "processing", "processed": 1, "total": 2},
                "items": [],
            },
        )

    code = main(["status", run_id], transport=httpx2.MockTransport(handler), env=_auth_env())
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert run_id in out
    assert "running" in out
    assert "processing 1/2" in out

    bad_code = main(
        ["status", "nao-e-uuid"],
        transport=httpx2.MockTransport(handler),
        env=_auth_env(),
    )
    assert bad_code == EXIT_USAGE


def test_download_all_e_defesa_contra_path_traversal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = str(uuid4())
    out_dir = tmp_path / "downloads"
    outside_sentinel = tmp_path / "escaped.txt"

    a1, a2, a3, a4, a5 = (str(uuid4()) for _ in range(5))
    payloads = {
        a1: b"evil-1",
        a2: b"evil-2",
        a3: b"evil-3",
        a4: b"clean-image",
        a5: b'{"ok":true}',
    }

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == f"/api/v1/runs/{run_id}/results":
            return _json_response(
                200,
                {
                    "published": True,
                    "expires_at": "2026-12-08T00:00:00Z",
                    "artifacts": [
                        {
                            "artifact_id": a1,
                            "logical_name": "../../escaped.txt",
                            "role": "output",
                            "file_name": "../../escaped.txt",
                            "availability": "available",
                        },
                        {
                            "artifact_id": a2,
                            "logical_name": "/etc/passwd",
                            "role": "output",
                            "file_name": "/etc/passwd",
                            "availability": "available",
                        },
                        {
                            "artifact_id": a3,
                            "logical_name": "..\\..\\win-evil.txt",
                            "role": "output",
                            "file_name": "..\\..\\win-evil.txt",
                            "availability": "available",
                        },
                        {
                            "artifact_id": a4,
                            "logical_name": "images/foto.jpg",
                            "role": "output",
                            "file_name": "foto.jpg",
                            "availability": "available",
                        },
                        {
                            "artifact_id": a5,
                            "logical_name": "report.json",
                            "role": "report",
                            "file_name": "report.json",
                            "availability": "available",
                        },
                    ],
                },
            )
        for aid, content in payloads.items():
            if request.url.path == f"/api/v1/artifacts/{aid}/download":
                return httpx2.Response(200, content=content)
        raise AssertionError(f"rota inesperada: {request.url.path}")

    code = main(
        ["download", run_id, "--out", str(out_dir), "--all"],
        transport=httpx2.MockTransport(handler),
        env=_auth_env(),
    )

    assert code == EXIT_OK
    assert not outside_sentinel.exists()
    assert (out_dir / "escaped.txt").read_bytes() == b"evil-1"
    assert (out_dir / "passwd").read_bytes() == b"evil-2"
    assert (out_dir / "win-evil.txt").read_bytes() == b"evil-3"
    assert (out_dir / "images" / "foto.jpg").read_bytes() == b"clean-image"
    assert (out_dir / "report.json").read_bytes() == b'{"ok":true}'
    assert "report.json" in capsys.readouterr().out


def test_download_recusa_symlink_escapando_de_out(tmp_path: Path) -> None:
    run_id = str(uuid4())
    artifact_id = str(uuid4())
    outside = tmp_path / "fora"
    outside.mkdir()
    out_dir = tmp_path / "downloads"
    out_dir.mkdir()
    (out_dir / "images").symlink_to(outside)

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == f"/api/v1/runs/{run_id}/results":
            return _json_response(
                200,
                {
                    "published": True,
                    "artifacts": [
                        {
                            "artifact_id": artifact_id,
                            "logical_name": "images/foto.jpg",
                            "role": "output",
                            "file_name": "foto.jpg",
                            "availability": "available",
                        }
                    ],
                },
            )
        return httpx2.Response(200, content=b"data")

    code = main(
        ["download", run_id, "--out", str(out_dir)],
        transport=httpx2.MockTransport(handler),
        env=_auth_env(),
    )

    assert code == EXIT_FAILURE
    assert not (outside / "foto.jpg").exists()


def test_reuse_envia_post_e_aceita_filename_opcional(capsys: pytest.CaptureFixture[str]) -> None:
    artifact_id = str(uuid4())
    upload_id = str(uuid4())
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "POST"
        assert request.url.path == f"/api/v1/artifacts/{artifact_id}/reuse"
        assert request.headers.get("idempotency-key")
        body: dict[str, Any] = json.loads(request.content)
        seen_bodies.append(body)
        return _json_response(
            201,
            {
                "id": upload_id,
                "name": body.get("filename", "saida.jpg"),
                "size": 512,
                "state": "ready",
                "availability": "available",
                "sha256": "a" * 64,
                "created_at": "2026-12-06T00:00:00Z",
                "ready_at": "2026-12-06T00:00:00Z",
                "expires_at": "2026-12-07T00:00:00Z",
            },
        )

    transport = httpx2.MockTransport(handler)
    code1 = main(["reuse", artifact_id], transport=transport, env=_auth_env())
    assert code1 == EXIT_OK
    assert upload_id in capsys.readouterr().out

    code2 = main(
        ["reuse", artifact_id, "--filename", "nova.jpg", "--json"],
        transport=transport,
        env=_auth_env(),
    )
    assert code2 == EXIT_OK
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["id"] == upload_id
    assert parsed["name"] == "nova.jpg"
    assert seen_bodies == [{}, {"filename": "nova.jpg"}]


def test_retry_em_429_e_503_respeita_retry_after_e_limita_em_3_tentativas() -> None:
    artifact_id = str(uuid4())
    upload_id = str(uuid4())
    attempts = 0
    seen_keys: list[str | None] = []
    sleeps: list[float] = []

    def flaky_handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        seen_keys.append(request.headers.get("idempotency-key"))
        if attempts == 1:
            return _problem_response(
                429, "RATE_LIMITED", "Muitas requisições.", headers={"Retry-After": "3"}
            )
        if attempts == 2:
            return _problem_response(
                503, "SERVICE_UNAVAILABLE", "Ocupado.", headers={"Retry-After": "1.5"}
            )
        return _json_response(201, {"upload_id": upload_id, "name": "ok.csv", "state": "ready"})

    code = main(
        ["reuse", artifact_id],
        transport=httpx2.MockTransport(flaky_handler),
        sleeper=sleeps.append,
        env=_auth_env(),
    )
    assert code == EXIT_OK
    assert attempts == 3
    assert sleeps == [3.0, 1.5]
    assert len(set(seen_keys)) == 1 and seen_keys[0] is not None

    always_503_attempts = 0
    always_503_sleeps: list[float] = []

    def failing_handler(_request: httpx2.Request) -> httpx2.Response:
        nonlocal always_503_attempts
        always_503_attempts += 1
        return _problem_response(
            503, "SERVICE_UNAVAILABLE", "Indisponível.", headers={"Retry-After": "2"}
        )

    fail_code = main(
        ["reuse", artifact_id],
        transport=httpx2.MockTransport(failing_handler),
        sleeper=always_503_sleeps.append,
        env=_auth_env(),
    )
    assert fail_code == EXIT_FAILURE
    assert always_503_attempts == 3
    assert always_503_sleeps == [2.0, 2.0]


def test_canary_api_key_nunca_vaza_em_stdout_stderr_json_ou_repr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    canary = f"gsk_deadbeef01234567_CANARY_{uuid4().hex}"
    secret = _SecretKey(canary)
    assert canary not in repr(secret)
    assert canary not in str(secret)

    client = _ApiClient(BASE_URL, "/api/v1", secret)
    try:
        assert canary not in repr(client)
    finally:
        client._client.close()

    run_id = str(uuid4())

    def error_echo_handler(_request: httpx2.Request) -> httpx2.Response:
        return _problem_response(
            500,
            "INTERNAL_ERROR",
            f"Falha com segredo vazado: {canary}",
            errors=[{"field": "auth", "code": "leak", "message": f"token={canary}"}],
        )

    code_err = main(
        ["status", run_id],
        transport=httpx2.MockTransport(error_echo_handler),
        env=_auth_env(api_key=canary),
    )
    captured_err = capsys.readouterr()
    assert code_err == EXIT_FAILURE
    assert canary not in captured_err.out
    assert canary not in captured_err.err
    assert "[REDACTED]" in captured_err.err

    def json_echo_handler(_request: httpx2.Request) -> httpx2.Response:
        return _json_response(200, {"id": run_id, "status": "succeeded", "echo": canary})

    code_ok = main(
        ["status", run_id, "--json"],
        transport=httpx2.MockTransport(json_echo_handler),
        env=_auth_env(api_key=canary),
    )
    captured_ok = capsys.readouterr()
    assert code_ok == EXIT_OK
    assert canary not in captured_ok.out
    assert canary not in captured_ok.err

    def transport_exc_handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"falha com {canary}", request=request)

    code_exc = main(
        ["status", run_id],
        transport=httpx2.MockTransport(transport_exc_handler),
        env=_auth_env(api_key=canary),
    )
    captured_exc = capsys.readouterr()
    assert code_exc == EXIT_FAILURE
    assert canary not in captured_exc.out
    assert canary not in captured_exc.err
    assert "[REDACTED]" in captured_exc.err

    # Garante que URL de upload de outra origem é recusada sem enviar a chave.
    f = tmp_path / "x.csv"
    f.write_bytes(b"a\n1\n")
    external_called = False

    def cross_origin_handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal external_called
        if request.url.path == "/api/v1/uploads":
            return _json_response(
                201,
                {
                    "items": [
                        {
                            "id": str(uuid4()),
                            "content": {
                                "method": "PUT",
                                "url": "https://evil.example.com/steal",
                                "headers": {},
                            },
                        }
                    ]
                },
            )
        external_called = True
        return _json_response(200, {})

    code_ssrf = main(
        ["run", "csv-janitor", str(f), "--version", "2"],
        transport=httpx2.MockTransport(cross_origin_handler),
        env=_auth_env(api_key=canary),
    )
    captured_ssrf = capsys.readouterr()
    assert code_ssrf == EXIT_FAILURE
    assert external_called is False
    assert canary not in captured_ssrf.out
    assert canary not in captured_ssrf.err


def test_erros_de_uso_retornam_codigo_2(tmp_path: Path) -> None:
    missing_file = tmp_path / "nao_existe.csv"
    dummy_transport = httpx2.MockTransport(lambda _req: _json_response(200, {}))

    def call(argv: list[str]) -> int:
        return main(argv, transport=dummy_transport, env=_auth_env())

    assert call(["--opcao-invalida"]) == EXIT_USAGE
    assert call(["run", "csv-janitor", str(missing_file), "--version", "2"]) == EXIT_USAGE
    assert call(["run", "csv-janitor", str(tmp_path), "--version", "2"]) == EXIT_USAGE
    real_file = tmp_path / "ok.csv"
    real_file.write_bytes(b"a\n1\n")
    assert call(["run", "csv-janitor", str(real_file), "--param", "sem_igual"]) == EXIT_USAGE
    assert call(["run", "csv-janitor", str(real_file), "--version", "0"]) == EXIT_USAGE
    assert (
        call(
            [
                "run",
                "csv-janitor",
                str(real_file),
                "--preset",
                str(uuid4()),
                "--param",
                "a=1",
            ]
        )
        == EXIT_USAGE
    )
    assert call(["reuse", str(uuid4()), "--filename", "   "]) == EXIT_USAGE
