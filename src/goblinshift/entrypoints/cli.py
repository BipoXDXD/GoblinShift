"""CLI pública do GoblinShift (`gs`) sobre a API HTTP `/api/v1`.

Conversa exclusivamente por HTTP via `httpx2`, sem importar módulos internos de domínio ou
processamento. Lê `GS_API_KEY` (obrigatória nos comandos autenticados) e `GS_API_URL` (padrão
`https://goblinshift.dev`) e nunca expõe `GS_API_KEY` em saída padrão, erros, JSON ou `repr`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import Any
from urllib.parse import urljoin, urlsplit
from uuid import UUID, uuid4

import httpx2

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2

DEFAULT_API_URL = "https://goblinshift.dev"
API_PREFIX = "/api/v1"
DEFAULT_TIMEOUT = httpx2.Timeout(60.0, connect=10.0, write=300.0)
MAX_RETRY_ATTEMPTS = 3
RETRYABLE_STATUSES = frozenset({429, 503})
DEFAULT_RETRY_AFTER_S = 1.0
MAX_RETRY_AFTER_S = 120.0
DEFAULT_POLL_INTERVAL_S = 2.0
MAX_POLL_INTERVAL_S = 60.0
DEFAULT_POLL_TIMEOUT_S = 1800.0

TERMINAL_RUN_STATUSES = frozenset({"succeeded", "succeeded_with_warnings", "canceled", "failed"})
SUCCESS_RUN_STATUSES = frozenset({"succeeded", "succeeded_with_warnings"})

_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_MIN_RECIPE_VERSION = 1
_MAX_RECIPE_VERSION = 999


class UsageError(Exception):
    """Erro de uso, argumentos ou configuração (código de saída 2)."""


class ApiError(Exception):
    """Erro retornado pela API ou falha de execução/rede (código de saída 1)."""


class _SecretKey:
    """Contêiner opaco para `GS_API_KEY`: nunca revela o segredo em `repr` ou `str`."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def header_value(self) -> str:
        return f"Bearer {self._value}"

    def redact(self, text: str) -> str:
        if not self._value:
            return text
        return text.replace(self._value, "[REDACTED]")

    def __repr__(self) -> str:
        return "[REDACTED]"

    def __str__(self) -> str:
        return "[REDACTED]"


class _ApiClient:
    """Cliente HTTP fino com timeout explícito, retry limitado em 429/503 e proteção de segredo."""

    def __init__(
        self,
        origin_url: str,
        api_prefix: str,
        api_key: _SecretKey | None,
        *,
        transport: httpx2.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        timeout: httpx2.Timeout = DEFAULT_TIMEOUT,
    ) -> None:
        self._origin_url = origin_url
        self._origin_parts = urlsplit(origin_url)
        self._api_prefix = api_prefix
        self._api_key = api_key
        self._sleeper = sleeper
        self._client = httpx2.Client(base_url=origin_url, timeout=timeout, transport=transport)

    def __repr__(self) -> str:
        return f"_ApiClient(origin_url={self._origin_url!r})"

    def __enter__(self) -> _ApiClient:
        self._client.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self._client.__exit__(exc_type, exc_val, exc_tb)

    @property
    def has_api_key(self) -> bool:
        return self._api_key is not None

    @property
    def openapi_path(self) -> str:
        prefix = self._api_prefix.removesuffix(API_PREFIX)
        return f"{prefix}/openapi.json"

    def api_path(self, path: str) -> str:
        if path.startswith(self._api_prefix):
            return path
        if not path.startswith("/"):
            path = f"/{path}"
        return f"{self._api_prefix}{path}"

    def redact(self, text: str) -> str:
        if self._api_key is None:
            return text
        return self._api_key.redact(text)

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json_body: object | None = None,
        content: bytes | None = None,
        authenticated: bool = True,
    ) -> httpx2.Response:
        target = self._resolve_same_origin_target(url)
        req_headers = dict(headers or {})
        if authenticated and self._api_key is not None:
            req_headers["Authorization"] = self._api_key.header_value()

        for attempt in range(1, MAX_RETRY_ATTEMPTS + 1):
            try:
                response = self._client.request(
                    method,
                    target,
                    headers=req_headers,
                    json=json_body,
                    content=content,
                )
            except httpx2.HTTPError as error:
                raise ApiError(self.redact(f"falha de comunicação HTTP: {error}")) from None

            if response.status_code in RETRYABLE_STATUSES and attempt < MAX_RETRY_ATTEMPTS:
                delay = _parse_retry_after(response.headers.get("Retry-After"))
                self._sleeper(delay)
                continue
            return response

        raise ApiError("limite de tentativas HTTP excedido")  # pragma: no cover

    def expect_json(
        self,
        method: str,
        url: str,
        *,
        expected_statuses: Collection[int] = (200,),
        headers: Mapping[str, str] | None = None,
        json_body: object | None = None,
        authenticated: bool = True,
    ) -> dict[str, Any]:
        response = self.request(
            method,
            url,
            headers=headers,
            json_body=json_body,
            authenticated=authenticated,
        )
        return self.decode_json_response(response, expected_statuses=expected_statuses)

    def decode_json_response(
        self, response: httpx2.Response, *, expected_statuses: Collection[int]
    ) -> dict[str, Any]:
        if response.status_code not in expected_statuses:
            raise _error_from_response(response, self.redact)
        try:
            payload = response.json()
        except ValueError:
            raise ApiError("resposta JSON inválida recebida da API") from None
        if not isinstance(payload, dict):
            raise ApiError("resposta JSON inesperada recebida da API")
        return payload

    def _resolve_same_origin_target(self, url: str) -> str:
        if url.startswith("/"):
            return url
        parts = urlsplit(url)
        if not parts.scheme and not parts.netloc:
            return f"/{url.lstrip('/')}"
        if (parts.scheme, parts.netloc) != (self._origin_parts.scheme, self._origin_parts.netloc):
            raise ApiError("URL devolvida pelo servidor aponta para outra origem")
        return urljoin(f"{self._origin_url}/", url)


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: httpx2.BaseTransport | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    env: Mapping[str, str] | None = None,
    poll_timeout_s: float = DEFAULT_POLL_TIMEOUT_S,
) -> int:
    """Ponto de entrada da CLI pública `gs`."""
    environ = os.environ if env is None else env
    parser = _argument_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_exc:
        code = exit_exc.code
        return code if isinstance(code, int) else EXIT_USAGE

    api_key: _SecretKey | None = None
    try:
        origin_url, api_prefix = _resolve_api_url(environ)
        requires_key = args.command != "recipes"
        api_key = _resolve_api_key(environ, command=args.command, required=requires_key)
        with _ApiClient(
            origin_url,
            api_prefix,
            api_key,
            transport=transport,
            sleeper=sleeper,
        ) as client:
            return _dispatch(args, client, sleeper=sleeper, poll_timeout_s=poll_timeout_s)
    except UsageError as error:
        message = api_key.redact(str(error)) if api_key is not None else str(error)
        print(f"gs: {message}", file=sys.stderr)
        return EXIT_USAGE
    except ApiError as error:
        message = api_key.redact(str(error)) if api_key is not None else str(error)
        print(f"gs: {message}", file=sys.stderr)
        return EXIT_FAILURE


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gs",
        description="CLI pública do GoblinShift sobre a API HTTP /api/v1.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    recipes_parser = subparsers.add_parser("recipes", help="Lista receitas e versões disponíveis.")
    recipes_parser.add_argument("--json", action="store_true", help="Imprime a resposta em JSON.")

    run_parser = subparsers.add_parser("run", help="Envia arquivos e executa uma receita.")
    run_parser.add_argument("recipe", help="Identificador da receita (ex.: image-forge).")
    run_parser.add_argument("files", nargs="+", type=Path, help="Arquivos locais de entrada.")
    run_parser.add_argument("--version", type=int, default=None, help="Versão da receita.")
    run_parser.add_argument("--preset", default=None, help="UUID de um preset salvo da conta.")
    run_parser.add_argument(
        "--param",
        action="append",
        default=[],
        metavar="k=v",
        help="Parâmetro da receita no formato chave=valor (repetível).",
    )
    run_parser.add_argument(
        "--wait",
        action="store_true",
        help="Aguarda a execução terminar antes de encerrar.",
    )
    run_parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Diretório de saída para baixar os resultados (implica --wait).",
    )
    run_parser.add_argument("--json", action="store_true", help="Imprime a resposta em JSON.")

    status_parser = subparsers.add_parser("status", help="Consulta o estado de uma execução.")
    status_parser.add_argument("run_id", help="UUID da execução.")
    status_parser.add_argument("--json", action="store_true", help="Imprime a resposta em JSON.")

    download_parser = subparsers.add_parser("download", help="Baixa os resultados de uma execução.")
    download_parser.add_argument("run_id", help="UUID da execução.")
    download_parser.add_argument(
        "--out",
        type=Path,
        default=Path(),
        help="Diretório de destino (padrão: diretório atual).",
    )
    download_parser.add_argument(
        "--all",
        action="store_true",
        dest="download_all",
        help="Baixa todos os artefatos publicados (relatório, manifesto, pacote e saídas).",
    )

    reuse_parser = subparsers.add_parser(
        "reuse", help="Reaproveita um artefato de saída como novo upload sem cópia."
    )
    reuse_parser.add_argument("artifact_id", help="UUID do artefato de saída.")
    reuse_parser.add_argument(
        "--filename",
        default=None,
        help="Nome opcional para o upload reutilizado.",
    )
    reuse_parser.add_argument("--json", action="store_true", help="Imprime a resposta em JSON.")

    return parser


def _dispatch(
    args: argparse.Namespace,
    client: _ApiClient,
    *,
    sleeper: Callable[[float], None],
    poll_timeout_s: float,
) -> int:
    match args.command:
        case "recipes":
            return _cmd_recipes(client, as_json=bool(args.json))
        case "run":
            return _cmd_run(
                client,
                recipe=str(args.recipe),
                files=list(args.files),
                version=args.version,
                preset=args.preset,
                raw_params=list(args.param),
                wait=bool(args.wait) or args.out is not None,
                out_dir=args.out,
                as_json=bool(args.json),
                sleeper=sleeper,
                poll_timeout_s=poll_timeout_s,
            )
        case "status":
            return _cmd_status(client, run_id=str(args.run_id), as_json=bool(args.json))
        case "download":
            return _cmd_download(
                client,
                run_id=str(args.run_id),
                out_dir=args.out,
                download_all=bool(args.download_all),
            )
        case "reuse":
            return _cmd_reuse(
                client,
                artifact_id=str(args.artifact_id),
                filename=args.filename,
                as_json=bool(args.json),
            )
        case _:
            raise UsageError(f"subcomando desconhecido: {args.command}")


def _cmd_recipes(client: _ApiClient, *, as_json: bool) -> int:
    response = client.request("GET", client.api_path("/catalog"), authenticated=True)
    if response.status_code in {401, 403} and not client.has_api_key:
        openapi_resp = client.request("GET", client.openapi_path, authenticated=False)
        if openapi_resp.status_code == 200:
            openapi = client.decode_json_response(openapi_resp, expected_statuses=(200,))
            payload = _recipes_from_openapi(openapi)
        else:
            raise _error_from_response(response, client.redact)
    else:
        payload = client.decode_json_response(response, expected_statuses=(200,))

    if as_json:
        _print_json(payload, client.redact)
        return EXIT_OK

    recipes = payload.get("recipes")
    if not isinstance(recipes, list) or not recipes:
        print("Nenhuma receita disponível.")
        return EXIT_OK

    for recipe in recipes:
        if not isinstance(recipe, dict):
            continue
        recipe_id = recipe.get("recipe_id", "<desconhecida>")
        versions = recipe.get("versions")
        if not isinstance(versions, list):
            print(recipe_id)
            continue
        formatted_versions: list[str] = []
        for entry in versions:
            if not isinstance(entry, dict):
                continue
            ver = entry.get("version", "?")
            status = entry.get("status")
            label = f"v{ver} ({status})" if isinstance(status, str) else f"v{ver}"
            formatted_versions.append(label)
        print(f"{recipe_id}: {', '.join(formatted_versions)}")
    return EXIT_OK


def _cmd_run(
    client: _ApiClient,
    *,
    recipe: str,
    files: list[Path],
    version: int | None,
    preset: str | None,
    raw_params: list[str],
    wait: bool,
    out_dir: Path | None,
    as_json: bool,
    sleeper: Callable[[float], None],
    poll_timeout_s: float,
) -> int:
    preset_id: str | None = None
    if preset is not None:
        preset_id = _validate_uuid(preset, label="--preset")
        if version is not None or raw_params:
            raise UsageError("--preset não pode ser combinado com --version nem --param")

    if version is not None and not (_MIN_RECIPE_VERSION <= version <= _MAX_RECIPE_VERSION):
        raise UsageError(
            f"--version deve estar entre {_MIN_RECIPE_VERSION} e {_MAX_RECIPE_VERSION}"
        )

    parameters = _parse_params(raw_params)
    local_files = _read_local_files(files)

    resolved_version = version
    if preset_id is None and resolved_version is None:
        resolved_version = _resolve_current_version(client, recipe)

    upload_ids = _upload_batch(client, local_files)

    run_key = _new_idempotency_key()
    if preset_id is not None:
        accepted = client.expect_json(
            "POST",
            client.api_path(f"/presets/{preset_id}/runs"),
            expected_statuses=(200, 201, 202),
            headers={"Idempotency-Key": run_key},
            json_body={"input_upload_ids": upload_ids},
        )
    else:
        accepted = client.expect_json(
            "POST",
            client.api_path("/runs"),
            expected_statuses=(200, 201, 202),
            headers={"Idempotency-Key": run_key},
            json_body={
                "recipe_id": recipe,
                "recipe_version": resolved_version,
                "input_upload_ids": upload_ids,
                "parameters": parameters,
            },
        )

    run_id = accepted.get("id")
    if not isinstance(run_id, str) or not run_id:
        raise ApiError("resposta da API sem id da execução")

    if not wait:
        if as_json:
            _print_json(accepted, client.redact)
        else:
            print(f"Run {run_id}: {accepted.get('status', 'queued')}")
        return EXIT_OK

    final_run = _poll_until_terminal(
        client,
        run_id,
        initial_status=str(accepted.get("status", "queued")),
        sleeper=sleeper,
        poll_timeout_s=poll_timeout_s,
    )
    final_status = str(final_run.get("status", ""))
    downloaded: list[Path] = []
    if final_status in SUCCESS_RUN_STATUSES and out_dir is not None:
        downloaded = _download_run_outputs(client, run_id, out_dir, download_all=False)

    if as_json:
        output_payload = dict(final_run)
        if out_dir is not None:
            output_payload["downloaded_files"] = [str(path) for path in downloaded]
        _print_json(output_payload, client.redact)
    else:
        _print_run_status(final_run)
        for path in downloaded:
            print(f"saved: {path}")

    return EXIT_OK if final_status in SUCCESS_RUN_STATUSES else EXIT_FAILURE


def _cmd_status(client: _ApiClient, *, run_id: str, as_json: bool) -> int:
    normalized_id = _validate_uuid(run_id, label="run_id")
    payload = client.expect_json("GET", client.api_path(f"/runs/{normalized_id}"))
    if as_json:
        _print_json(payload, client.redact)
    else:
        _print_run_status(payload)
    return EXIT_OK


def _cmd_download(
    client: _ApiClient,
    *,
    run_id: str,
    out_dir: Path,
    download_all: bool,
) -> int:
    normalized_id = _validate_uuid(run_id, label="run_id")
    saved = _download_run_outputs(client, normalized_id, out_dir, download_all=download_all)
    for path in saved:
        print(path)
    return EXIT_OK


def _cmd_reuse(
    client: _ApiClient,
    *,
    artifact_id: str,
    filename: str | None,
    as_json: bool,
) -> int:
    normalized_id = _validate_uuid(artifact_id, label="artifact_id")
    body: dict[str, str] = {}
    if filename is not None:
        if not filename.strip():
            raise UsageError("--filename não pode ser vazio")
        body["filename"] = filename

    payload = client.expect_json(
        "POST",
        client.api_path(f"/artifacts/{normalized_id}/reuse"),
        expected_statuses=(200, 201),
        headers={"Idempotency-Key": _new_idempotency_key()},
        json_body=body,
    )
    if as_json:
        _print_json(payload, client.redact)
    else:
        upload_id = payload.get("id") or payload.get("upload_id") or "?"
        name = payload.get("name") or "-"
        state = payload.get("state") or "-"
        size = payload.get("size")
        size_text = f" ({size} bytes)" if isinstance(size, int) else ""
        print(f"Upload {upload_id}: {name} [{state}]{size_text}")
    return EXIT_OK


def _resolve_api_url(env: Mapping[str, str]) -> tuple[str, str]:
    raw = env.get("GS_API_URL", DEFAULT_API_URL).strip()
    if not raw:
        raise UsageError("GS_API_URL não pode ser vazia")
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise UsageError(f"GS_API_URL inválida: {raw}")
    origin = f"{parts.scheme}://{parts.netloc}"
    base_path = parts.path.rstrip("/")
    if base_path.endswith(API_PREFIX):
        return origin, base_path
    return origin, f"{base_path}{API_PREFIX}"


def _resolve_api_key(env: Mapping[str, str], *, command: str, required: bool) -> _SecretKey | None:
    raw = env.get("GS_API_KEY", "").strip()
    if not raw:
        if required:
            raise UsageError(f"GS_API_KEY é obrigatória para o subcomando '{command}'.")
        return None
    return _SecretKey(raw)


def _validate_uuid(value: str, *, label: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        raise UsageError(f"{label} deve ser um UUID válido") from None


def _reject_constant(name: str) -> object:
    raise ValueError(f"constante JSON não aceita: {name}")


def _parse_params(raw_params: Sequence[str]) -> dict[str, Any]:
    parsed: dict[str, Any] = {}
    for entry in raw_params:
        key, sep, raw_value = entry.partition("=")
        if not sep or not key.strip():
            raise UsageError(f"--param inválido (use chave=valor): {entry}")
        parsed[key.strip()] = _parse_param_value(raw_value)
    return parsed


def _parse_param_value(raw_value: str) -> Any:
    try:
        return json.loads(raw_value, parse_constant=_reject_constant)
    except ValueError:
        return raw_value


def _read_local_files(paths: Sequence[Path]) -> list[tuple[Path, bytes, str]]:
    loaded: list[tuple[Path, bytes, str]] = []
    for path in paths:
        if not path.exists():
            raise UsageError(f"arquivo não encontrado: {path}")
        if not path.is_file():
            raise UsageError(f"caminho não é um arquivo regular: {path}")
        try:
            data = path.read_bytes()
        except OSError as error:
            raise UsageError(f"não foi possível ler {path}: {error}") from None
        digest = hashlib.sha256(data).hexdigest()
        loaded.append((path, data, digest))
    return loaded


def _resolve_current_version(client: _ApiClient, recipe_id: str) -> int:
    catalog = client.expect_json("GET", client.api_path("/catalog"))
    recipes = catalog.get("recipes")
    if not isinstance(recipes, list):
        raise ApiError("catálogo inválido retornado pela API")
    for recipe in recipes:
        if not isinstance(recipe, dict) or recipe.get("recipe_id") != recipe_id:
            continue
        versions = recipe.get("versions")
        if not isinstance(versions, list) or not versions:
            break
        current = [
            int(v["version"])
            for v in versions
            if isinstance(v, dict)
            and v.get("status") == "current"
            and isinstance(v.get("version"), int)
        ]
        if current:
            return current[0]
        available = [
            int(v["version"])
            for v in versions
            if isinstance(v, dict)
            and v.get("status") != "retired"
            and isinstance(v.get("version"), int)
        ]
        if available:
            return max(available)
    raise UsageError(f"receita '{recipe_id}' não encontrada no catálogo")


def _upload_batch(client: _ApiClient, local_files: Sequence[tuple[Path, bytes, str]]) -> list[str]:
    create_body = {
        "items": [{"name": path.name, "size": len(data)} for path, data, _ in local_files]
    }
    created = client.expect_json(
        "POST",
        client.api_path("/uploads"),
        expected_statuses=(200, 201),
        headers={"Idempotency-Key": _new_idempotency_key()},
        json_body=create_body,
    )
    items = created.get("items")
    if not isinstance(items, list) or len(items) != len(local_files):
        raise ApiError("quantidade de intenções de upload diverge das entradas enviadas")

    upload_ids: list[str] = []
    for item, (path, data, local_sha256) in zip(items, local_files, strict=True):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ApiError("intenção de upload inválida retornada pela API")
        upload_id = item["id"]
        content_meta = item.get("content")
        method = "PUT"
        url = client.api_path(f"/uploads/{upload_id}/content")
        headers: dict[str, str] = {"Content-Type": "application/octet-stream"}
        if isinstance(content_meta, dict):
            if isinstance(content_meta.get("method"), str):
                method = content_meta["method"]
            if isinstance(content_meta.get("url"), str):
                url = content_meta["url"]
            raw_headers = content_meta.get("headers")
            if isinstance(raw_headers, dict):
                headers = {
                    str(k): str(v)
                    for k, v in raw_headers.items()
                    if str(k).lower() != "authorization"
                }
                headers.setdefault("Content-Type", "application/octet-stream")

        put_response = client.request(method, url, headers=headers, content=data)
        received = client.decode_json_response(put_response, expected_statuses=(200, 201))
        state = received.get("state")
        if state is not None and state != "ready":
            raise ApiError(f"upload de {path.name} não ficou pronto: {state}")
        remote_sha256 = received.get("sha256")
        if isinstance(remote_sha256, str) and remote_sha256 != local_sha256:
            raise ApiError(f"SHA-256 do upload de {path.name} difere do arquivo local")
        upload_ids.append(upload_id)
    return upload_ids


def _poll_until_terminal(
    client: _ApiClient,
    run_id: str,
    *,
    initial_status: str,
    sleeper: Callable[[float], None],
    poll_timeout_s: float,
) -> dict[str, Any]:
    elapsed_s = 0.0
    latest: dict[str, Any] = {"id": run_id, "status": initial_status}
    if initial_status in TERMINAL_RUN_STATUSES:
        return client.expect_json("GET", client.api_path(f"/runs/{run_id}"))

    while True:
        response = client.request("GET", client.api_path(f"/runs/{run_id}"))
        latest = client.decode_json_response(response, expected_statuses=(200,))
        status = str(latest.get("status", ""))
        if status in TERMINAL_RUN_STATUSES:
            return latest
        interval = _parse_poll_interval(response.headers.get("Retry-After"))
        if elapsed_s + interval > poll_timeout_s:
            raise ApiError(f"tempo limite excedido aguardando execução {run_id} ({status})")
        sleeper(interval)
        elapsed_s += interval


def _download_run_outputs(
    client: _ApiClient,
    run_id: str,
    out_dir: Path,
    *,
    download_all: bool,
) -> list[Path]:
    results = client.expect_json("GET", client.api_path(f"/runs/{run_id}/results"))
    if results.get("published") is False:
        raise ApiError(f"resultados da execução {run_id} ainda não foram publicados")
    artifacts = results.get("artifacts")
    if not isinstance(artifacts, list):
        raise ApiError("lista de artefatos inválida retornada pela API")

    selected: list[dict[str, Any]] = []
    for entry in artifacts:
        if not isinstance(entry, dict):
            continue
        if entry.get("availability") not in (None, "available"):
            continue
        role = entry.get("role")
        if download_all or role == "output":
            selected.append(entry)

    if not selected:
        raise ApiError(f"nenhum artefato disponível para download na execução {run_id}")

    _ensure_safe_directory(out_dir)
    saved: list[Path] = []
    for entry in selected:
        artifact_id = entry.get("artifact_id") or entry.get("id")
        if not isinstance(artifact_id, str) or not artifact_id:
            raise ApiError("artefato sem artifact_id na resposta de resultados")
        raw_name = _artifact_target_name(entry, artifact_id)
        dest = _safe_output_path(out_dir, raw_name, artifact_id)

        response = client.request("GET", client.api_path(f"/artifacts/{artifact_id}/download"))
        if response.status_code != 200:
            raise _error_from_response(response, client.redact)

        _write_output_file(out_dir, dest, response.content)
        saved.append(dest)
    return saved


def _artifact_target_name(entry: Mapping[str, Any], artifact_id: str) -> str:
    logical = entry.get("logical_name")
    if isinstance(logical, str) and logical:
        return logical
    file_name = entry.get("file_name")
    if isinstance(file_name, str) and file_name:
        return file_name
    return f"artifact-{artifact_id}"


def _ensure_safe_directory(out_dir: Path) -> None:
    if out_dir.is_symlink():
        raise ApiError(f"diretório de saída não pode ser symlink: {out_dir}")
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ApiError(f"não foi possível criar diretório {out_dir}: {error}") from None


def _safe_output_path(out_dir: Path, raw_name: str, artifact_id: str) -> Path:
    """Resolve destino estritamente dentro de `out_dir`, neutralizando path traversal."""
    cleaned = "".join(ch for ch in raw_name if ch != "\x00" and ord(ch) >= 0x20 and ord(ch) != 0x7F)
    normalized = cleaned.replace("\\", "/").strip()
    is_absolute = normalized.startswith("/") or bool(_DRIVE_PREFIX_RE.match(normalized))
    without_drive = _DRIVE_PREFIX_RE.sub("", normalized).lstrip("/")
    raw_parts = [part for part in without_drive.split("/") if part not in {"", "."}]
    has_traversal = ".." in raw_parts

    if is_absolute or has_traversal:
        safe_segments = [part for part in raw_parts if part != ".."]
        parts = [safe_segments[-1]] if safe_segments else [f"artifact-{artifact_id}"]
    else:
        parts = raw_parts if raw_parts else [f"artifact-{artifact_id}"]

    safe_parts = [_sanitize_segment(part, artifact_id) for part in parts]
    candidate = out_dir.joinpath(*safe_parts)
    out_resolved = out_dir.resolve()
    try:
        candidate_resolved = candidate.resolve()
    except OSError as error:
        raise ApiError(f"caminho de saída inválido para {raw_name!r}: {error}") from None

    if candidate_resolved == out_resolved or not candidate_resolved.is_relative_to(out_resolved):
        raise ApiError(f"caminho de saída inseguro recusado: {raw_name!r}")
    return candidate


def _sanitize_segment(segment: str, artifact_id: str) -> str:
    if segment in {"", ".", ".."}:
        return f"artifact-{artifact_id}"
    return PurePosixPath(segment).name


def _write_output_file(out_dir: Path, dest: Path, content: bytes) -> None:
    out_resolved = out_dir.resolve()
    rel_parts = dest.relative_to(out_dir).parts
    cursor = out_dir
    for part in rel_parts[:-1]:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ApiError(f"subdiretório symlink recusado em {cursor}")
        cursor.mkdir(exist_ok=True)
    if dest.is_symlink():
        raise ApiError(f"destino symlink recusado em {dest}")
    resolved_parent = dest.parent.resolve()
    if not resolved_parent.is_relative_to(out_resolved):
        raise ApiError(f"destino fora do diretório de saída recusado: {dest}")
    try:
        dest.write_bytes(content)
    except OSError as error:
        raise ApiError(f"falha ao gravar {dest}: {error}") from None


def _recipes_from_openapi(spec: Mapping[str, Any]) -> dict[str, Any]:
    paths = spec.get("paths")
    if not isinstance(paths, Mapping):
        return {"recipes": []}
    runs_path = paths.get("/api/v1/runs")
    if not isinstance(runs_path, Mapping):
        return {"recipes": []}
    post = runs_path.get("post")
    if not isinstance(post, Mapping):
        return {"recipes": []}
    req_body = post.get("requestBody")
    if not isinstance(req_body, Mapping):
        return {"recipes": []}
    content = req_body.get("content")
    if not isinstance(content, Mapping):
        return {"recipes": []}
    app_json = content.get("application/json")
    if not isinstance(app_json, Mapping):
        return {"recipes": []}
    schema = app_json.get("schema")
    if not isinstance(schema, Mapping):
        return {"recipes": []}
    all_of = schema.get("allOf")
    if not isinstance(all_of, list):
        return {"recipes": []}

    variants: list[Any] = []
    for part in all_of:
        if isinstance(part, Mapping) and isinstance(part.get("oneOf"), list):
            variants = part["oneOf"]
            break

    by_recipe: dict[str, list[dict[str, Any]]] = {}
    for variant in variants:
        if not isinstance(variant, Mapping):
            continue
        props = variant.get("properties")
        if not isinstance(props, Mapping):
            continue
        rid_node = props.get("recipe_id")
        ver_node = props.get("recipe_version")
        params_node = props.get("parameters")
        if not isinstance(rid_node, Mapping) or not isinstance(ver_node, Mapping):
            continue
        recipe_id = rid_node.get("const")
        version = ver_node.get("const")
        if not isinstance(recipe_id, str) or not isinstance(version, int):
            continue
        entry: dict[str, Any] = {"version": version}
        if isinstance(params_node, Mapping):
            entry["parameters_schema"] = dict(params_node)
        by_recipe.setdefault(recipe_id, []).append(entry)

    return {
        "recipes": [{"recipe_id": rid, "versions": versions} for rid, versions in by_recipe.items()]
    }


def _parse_retry_after(raw: str | None) -> float:
    if raw is None or not raw.strip():
        return DEFAULT_RETRY_AFTER_S
    text = raw.strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            target = parsedate_to_datetime(text)
        except TypeError, ValueError:
            return DEFAULT_RETRY_AFTER_S
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        seconds = (target - datetime.now(UTC)).total_seconds()
    return max(0.0, min(seconds, MAX_RETRY_AFTER_S))


def _parse_poll_interval(raw: str | None) -> float:
    if raw is None or not raw.strip():
        return DEFAULT_POLL_INTERVAL_S
    try:
        seconds = float(raw.strip())
    except ValueError:
        return DEFAULT_POLL_INTERVAL_S
    return max(0.0, min(seconds, MAX_POLL_INTERVAL_S))


def _error_from_response(response: httpx2.Response, redact: Callable[[str], str]) -> ApiError:
    status = response.status_code
    try:
        payload = response.json()
    except ValueError:
        body = response.text.strip()
        suffix = f": {body}" if body else ""
        return ApiError(redact(f"erro HTTP {status}{suffix}"))

    if isinstance(payload, dict):
        code = payload.get("code")
        detail = payload.get("detail") or payload.get("title")
        code_part = f" ({code})" if isinstance(code, str) and code else ""
        detail_part = f": {detail}" if isinstance(detail, str) and detail else ""
        lines = [f"erro HTTP {status}{code_part}{detail_part}"]
        errors = payload.get("errors")
        if isinstance(errors, list):
            for err in errors[:10]:
                if isinstance(err, dict):
                    field = err.get("field", "")
                    msg = err.get("message", "")
                    lines.append(f"  - {field}: {msg}")
        request_id = payload.get("request_id")
        if isinstance(request_id, str) and request_id:
            lines.append(f"  request_id: {request_id}")
        return ApiError(redact("\n".join(lines)))

    return ApiError(redact(f"erro HTTP {status}"))


def _print_json(payload: object, redact: Callable[[str], str]) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    print(redact(rendered))


def _print_run_status(run: Mapping[str, Any]) -> None:
    run_id = run.get("id", "?")
    recipe = run.get("recipe_id", "?")
    version = run.get("recipe_version", "?")
    status = run.get("status", "?")
    print(f"Run {run_id} ({recipe} v{version}): {status}")

    progress = run.get("progress")
    if isinstance(progress, Mapping):
        phase = progress.get("phase")
        processed = progress.get("processed", 0)
        total = progress.get("total", 0)
        if phase or total:
            phase_text = f"{phase} " if phase else ""
            print(f"  progress: {phase_text}{processed}/{total}")

    queue_ahead = run.get("queue_ahead")
    if status == "queued" and isinstance(queue_ahead, int):
        print(f"  queue_ahead: {queue_ahead}")

    summary = run.get("summary")
    if isinstance(summary, Mapping):
        print(
            "  summary: "
            f"inputs={summary.get('inputs', 0)} "
            f"ok={summary.get('ok', 0)} "
            f"rejected={summary.get('rejected', 0)} "
            f"duplicates={summary.get('duplicates', 0)} "
            f"outputs={summary.get('outputs', 0)}"
        )

    error = run.get("error")
    if isinstance(error, Mapping):
        print(f"  error: {error.get('code', '')}: {error.get('message', '')}")


def _new_idempotency_key() -> str:
    return f"gs-{uuid4().hex}"


if __name__ == "__main__":
    raise SystemExit(main())
