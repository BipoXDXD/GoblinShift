"""Compose de produção: o login web recebe a configuração e os segredos (fatia 6, 3.6).

Lê o `docker compose config` renderizado com os mesmos arquivos do deploy/compose.sh, e não o
YAML cru: assim a herança das âncoras, a fusão dos dois arquivos e a interpolação entram na
prova. Só a API faz login, então só ela recebe os segredos web (menor privilégio). Sem uma
variável obrigatória, o Compose recusa o arquivo antes de qualquer comando, inclusive o
`migrate`, e o deploy para sem mexer no banco.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from goblinshift.platform.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
PROD_FILES = ("compose.yaml", "compose.prod.yaml")
DEV_FILES = ("compose.yaml", "compose.override.yaml")
COMPOSE_TIMEOUT_SECONDS = 60
MOUNT_ROOT = "/run/secrets"
DB_PASSWORD_PATH = f"{MOUNT_ROOT}/db_password"
# `storage-init` fica de fora: só roda `install` e não recebe segredo
# (test_storage_init_nao_monta_segredo).
APP_SERVICES = ("api", "maintenance", "migrate", "worker")
# ADR 055 (#366): dono só no migrate; runtime usa papéis e senhas próprios no Coolify.
COOLIFY_DB_ROLES = {
    "api": ("gs_app", "db_password_app"),
    "worker": ("gs_app", "db_password_app"),
    "maintenance": ("gs_maintenance", "db_password_maintenance"),
    "migrate": ("goblinshift", "db_password"),
}
WEB_SECRETS = {
    "google_client_secret": "GS_GOOGLE_CLIENT_SECRET_FILE",
    "github_client_secret": "GS_GITHUB_CLIENT_SECRET_FILE",
    "csrf_secret": "GS_CSRF_SECRET_FILE",
    "login_cookie_secret": "GS_LOGIN_COOKIE_SECRET_FILE",
}
REQUIRED_WEB_VARS = {
    "GS_PUBLIC_ORIGIN": "https://goblinshift.dev",
    "GS_GOOGLE_CLIENT_ID": "id-google.apps.googleusercontent.com",
    "GS_GITHUB_CLIENT_ID": "id-github",
}
WEB_VARS = {*REQUIRED_WEB_VARS, "GS_SIGNUP_MODE", *WEB_SECRETS.values()}
BASE_ENV = {"OPENOBSERVE_ROOT_EMAIL": "x@example.com"}
PROD_ENV = {
    **BASE_ENV,
    "GS_ENVIRONMENT": "production",
    "GS_IMAGE_TAG": "sha-0123456789ab",
    "GS_EXECUTOR_IMAGE": f"ghcr.io/bipoxdxd/goblinshift-executor@sha256:{'a' * 64}",
    **REQUIRED_WEB_VARS,
}


def _docker_client_env() -> dict[str, str]:
    """Só o que o cliente do Docker precisa para achar o plugin do Compose e o daemon."""
    return {
        name: value
        for name, value in os.environ.items()
        if name in {"PATH", "HOME"} or name.startswith("DOCKER_")
    }


def compose_config(files: tuple[str, ...], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    file_args = [arg for name in files for arg in ("-f", str(ROOT / name))]
    # Ambiente mínimo e explícito: nada do shell de quem roda o teste entra na interpolação.
    return subprocess.run(  # noqa: S603 - argumentos montados pelo teste, sem shell
        ["docker", "compose", "--project-directory", str(ROOT), *file_args,  # noqa: S607
         "config", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=COMPOSE_TIMEOUT_SECONDS,
        env={**_docker_client_env(), **env},
        cwd=ROOT,
    )  # fmt: skip


@pytest.fixture
def secrets_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "secrets"
    directory.mkdir()
    return directory


@pytest.fixture
def production(secrets_dir: Path) -> dict[str, Any]:
    result = compose_config(PROD_FILES, {**PROD_ENV, "GS_SECRETS_DIR": str(secrets_dir)})
    assert result.returncode == 0, result.stderr
    rendered: dict[str, Any] = json.loads(result.stdout)
    return rendered


def secret_targets(service: dict[str, Any]) -> dict[str, str]:
    return {secret["source"]: secret["target"] for secret in service.get("secrets", [])}


def test_todo_servico_da_aplicacao_recebe_o_arquivo_de_senha_do_banco(
    production: dict[str, Any],
) -> None:
    """Sem o arquivo, a aplicação não sobe em produção (`Settings.database_password`)."""
    for name in APP_SERVICES:
        service = production["services"][name]
        assert service["environment"]["GS_DB_PASSWORD_FILE"] == DB_PASSWORD_PATH, name
        assert secret_targets(service)["db_password"] == DB_PASSWORD_PATH, name


def test_todo_servico_da_aplicacao_no_coolify_recebe_o_arquivo_de_senha_do_banco() -> None:
    """A produção publicada: o `app.json` não passa pela fusão dos arquivos do Compose."""
    published = json.loads((ROOT / "deploy/coolify/app.json").read_text(encoding="utf-8"))
    app_services = {
        name: service
        for name, service in published["services"].items()
        if "GS_APP_IMAGE" in service["image"]
    }

    assert set(app_services) == {*APP_SERVICES, "storage-init", "ci-telemetry"}
    assert set(COOLIFY_DB_ROLES) == set(APP_SERVICES)
    all_db_secrets = {secret for _, secret in COOLIFY_DB_ROLES.values()}
    for name, (expected_user, expected_secret) in COOLIFY_DB_ROLES.items():
        service = app_services[name]
        environment = service["environment"]
        expected_path = f"{MOUNT_ROOT}/{expected_secret}"
        assert environment["GS_ENVIRONMENT"] == "production", name
        if name == "migrate":
            assert (
                environment.get("GS_DB_USER", Settings.model_fields["db_user"].default)
                == expected_user
            ), name
        else:
            assert environment["GS_DB_USER"] == expected_user, name
        assert environment["GS_DB_PASSWORD_FILE"] == expected_path, name
        targets = secret_targets(service)
        assert targets[expected_secret] == expected_path, name
        assert not (set(targets) & (all_db_secrets - {expected_secret})), name

    for secret_name in sorted(all_db_secrets):
        assert published["secrets"][secret_name] == {
            "file": f"/srv/goblinshift/secrets/{secret_name}",
            "name": f"goblinshift_{secret_name}",
        }, secret_name


def test_folha_ci_no_coolify_recebe_so_github_e_otlp_sem_configuracao_do_banco() -> None:
    service = _coolify_services("app.json")["ci-telemetry"]
    assert "GS_APP_IMAGE" in service["image"]
    assert secret_targets(service) == {
        "ci_github_token": "/run/secrets/ci_github_token",
        "otlp_token": "/run/secrets/otlp_token",
    }
    environment = service.get("environment") or {}
    assert not any(name.startswith("GS_DB_") for name in environment)
    assert not set(environment) & WEB_VARS


def test_api_recebe_a_origem_publica_e_os_ids_de_cliente(production: dict[str, Any]) -> None:
    environment = production["services"]["api"]["environment"]
    for name, value in REQUIRED_WEB_VARS.items():
        assert environment[name] == value, name


def test_cadastro_fica_fechado_sem_configuracao(production: dict[str, Any]) -> None:
    assert production["services"]["api"]["environment"]["GS_SIGNUP_MODE"] == "closed"


def test_modo_de_cadastro_vem_do_app_env(secrets_dir: Path) -> None:
    env = {**PROD_ENV, "GS_SECRETS_DIR": str(secrets_dir), "GS_SIGNUP_MODE": "open"}
    result = compose_config(PROD_FILES, env)
    assert result.returncode == 0, result.stderr
    api = json.loads(result.stdout)["services"]["api"]
    assert api["environment"]["GS_SIGNUP_MODE"] == "open"


def test_api_monta_cada_segredo_web_no_caminho_da_variavel(production: dict[str, Any]) -> None:
    api = production["services"]["api"]
    targets = secret_targets(api)
    for secret, variable in WEB_SECRETS.items():
        assert targets[secret] == f"{MOUNT_ROOT}/{secret}", secret
        assert api["environment"][variable] == f"{MOUNT_ROOT}/{secret}", variable


def test_segredos_web_vem_de_arquivos_no_diretorio_de_segredos_do_host(
    production: dict[str, Any], secrets_dir: Path
) -> None:
    for secret in WEB_SECRETS:
        assert production["secrets"][secret]["file"] == str(secrets_dir / secret), secret


def test_so_a_api_recebe_os_segredos_e_a_configuracao_do_login(
    production: dict[str, Any],
) -> None:
    for name, service in production["services"].items():
        if name == "api":
            continue
        assert not set(secret_targets(service)) & set(WEB_SECRETS), name
        assert not set(service.get("environment") or {}) & WEB_VARS, name


@pytest.mark.parametrize("missing", sorted(REQUIRED_WEB_VARS))
def test_producao_sem_variavel_do_login_nao_interpola(secrets_dir: Path, missing: str) -> None:
    env = {**PROD_ENV, "GS_SECRETS_DIR": str(secrets_dir)}
    del env[missing]

    result = compose_config(PROD_FILES, env)

    assert result.returncode != 0
    assert missing in result.stderr


def test_producao_sem_diretorio_de_segredos_nao_interpola() -> None:
    result = compose_config(PROD_FILES, PROD_ENV)

    assert result.returncode != 0
    assert "GS_SECRETS_DIR" in result.stderr


def test_ambiente_renderizado_sobe_o_login_com_os_segredos_montados(
    production: dict[str, Any], secrets_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Os nomes do Compose são os que a configuração lê: a API sobe com o ambiente renderizado.

    O `/run/secrets/<nome>` do container é trocado pelo arquivo do host que o Compose monta ali.
    """
    for secret in WEB_SECRETS:
        (secrets_dir / secret).write_text(f"{secret}-{'v' * 32}\n")
    host_file = {
        f"{MOUNT_ROOT}/{secret}": production["secrets"][secret]["file"] for secret in WEB_SECRETS
    }
    for name, value in production["services"]["api"]["environment"].items():
        monkeypatch.setenv(name, host_file.get(value, value))

    web = Settings().web_identity()

    assert web.public_origin == REQUIRED_WEB_VARS["GS_PUBLIC_ORIGIN"]
    assert web.google is not None
    assert web.google.client_secret == f"google_client_secret-{'v' * 32}"
    assert web.github is not None
    assert web.github.client_id == REQUIRED_WEB_VARS["GS_GITHUB_CLIENT_ID"]
    assert web.csrf_key == f"csrf_secret-{'v' * 32}".encode()
    assert not web.signup_open


def test_desenvolvimento_sobe_sem_a_configuracao_do_login() -> None:
    """Fora de produção os provedores ficam desligados e as chaves têm valor de desenvolvimento."""
    result = compose_config(DEV_FILES, BASE_ENV)

    assert result.returncode == 0, result.stderr
    api = json.loads(result.stdout)["services"]["api"]
    assert not set(api["environment"]) & WEB_VARS
    assert set(secret_targets(api)) == {"db_password", "otlp_token", "webhook_secret_key"}


def test_producao_sem_ambiente_declarado_nao_interpola(secrets_dir: Path) -> None:
    # Sem GS_ENVIRONMENT, a aplicação cairia no padrão `development` e pularia as validações de
    # produção (origem https, segredos, executor-ctl).
    env = {**PROD_ENV, "GS_SECRETS_DIR": str(secrets_dir)}
    del env["GS_ENVIRONMENT"]

    result = compose_config(PROD_FILES, env)

    assert result.returncode != 0
    assert "GS_ENVIRONMENT" in result.stderr


@pytest.mark.parametrize("service", ["api", "maintenance", "worker"])
def test_servico_continuo_da_producao_exige_o_ambiente(service: str) -> None:
    # No YAML cru, e não no renderizado: com a variável definida, `:-development` e `:?` renderizam
    # igual. A migração herda o `:-development` da base, mas o Compose recusa o arquivo inteiro
    # quando falta uma variável obrigatória de qualquer serviço.
    production_file = yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))

    declared = production_file["services"][service]["environment"]["GS_ENVIRONMENT"]

    assert declared.startswith("${GS_ENVIRONMENT:?")


# Segredo em variável de ambiente aparece no `docker inspect` e na UI do Coolify (#442, 34a; D3).
# Nos destinos de produção, todo segredo chega por arquivo montado (`*_FILE`).
SECRET_NAME = re.compile(r"SECRET|PASSWORD|TOKEN|BASIC_AUTH")
ENV_SECRET_ALLOWLIST: dict[str, str] = {}


def _coolify_services(name: str) -> dict[str, Any]:
    services: dict[str, Any] = json.loads((ROOT / "deploy" / "coolify" / name).read_text())[
        "services"
    ]
    return services


def _secrets_in_environment(services: dict[str, Any]) -> dict[str, list[str]]:
    found = {}
    for service, config in services.items():
        keys = [
            key
            for key in config.get("environment") or {}
            if SECRET_NAME.search(key)
            and not key.endswith("_FILE")
            and key not in ENV_SECRET_ALLOWLIST
        ]
        if keys:
            found[service] = keys
    return found


@pytest.mark.parametrize("destination", ["app.json", "infra.json", "compose.prod"])
def test_nenhum_segredo_em_variavel_de_ambiente_nos_destinos(
    production: dict[str, Any], destination: str
) -> None:
    services = (
        production["services"] if destination == "compose.prod" else _coolify_services(destination)
    )

    assert _secrets_in_environment(services) == {}


def test_storage_init_nao_monta_segredo(production: dict[str, Any]) -> None:
    """Só cria a pasta dos objetos com o dono certo: não fala com o banco."""
    for config in (
        production["services"]["storage-init"],
        _coolify_services("app.json")["storage-init"],
    ):
        assert not config.get("secrets")
        assert "GS_DB_PASSWORD_FILE" not in (config.get("environment") or {})


# Token do OTLP (#442, 31j): quem exporta manda, o Collector confere.
OTLP_TOKEN_PATH = f"{MOUNT_ROOT}/otlp_token"
OTLP_ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"


def _destinations(secrets_dir: Path) -> dict[str, dict[str, Any]]:
    local = compose_config(("compose.yaml",), {**BASE_ENV, "GS_SECRETS_DIR": str(secrets_dir)})
    assert local.returncode == 0, local.stderr
    prod = compose_config(PROD_FILES, {**PROD_ENV, "GS_SECRETS_DIR": str(secrets_dir)})
    assert prod.returncode == 0, prod.stderr
    return {
        "local": json.loads(local.stdout)["services"],
        "producao": json.loads(prod.stdout)["services"],
        "coolify": {**_coolify_services("app.json"), **_coolify_services("infra.json")},
    }


@pytest.mark.parametrize("destination", ["local", "producao", "coolify"])
def test_quem_exporta_otlp_recebe_o_arquivo_do_token(secrets_dir: Path, destination: str) -> None:
    services = _destinations(secrets_dir)[destination]
    exporters = {
        name
        for name, config in services.items()
        if OTLP_ENDPOINT in (config.get("environment") or {}) and name != "storage-init"
    }

    assert {"api", "worker", "maintenance"} <= exporters, destination
    for name in exporters:
        config = services[name]
        assert config["environment"]["GS_OTLP_TOKEN_FILE"] == OTLP_TOKEN_PATH, (destination, name)
        assert secret_targets(config)["otlp_token"] == OTLP_TOKEN_PATH, (destination, name)
    assert secret_targets(services["otel-collector"])["otlp_token"] == OTLP_TOKEN_PATH


WEBHOOK_SECRET_KEY = "webhook_secret_key"  # noqa: S105 - nome do segredo no Compose
WEBHOOK_SECRET_KEY_ENV = "GS_WEBHOOK_SECRET_KEY_FILE"  # noqa: S105 - nome da variável de arquivo
WEBHOOK_SECRET_KEY_PATH = f"{MOUNT_ROOT}/{WEBHOOK_SECRET_KEY}"
WEBHOOK_SECRET_SERVICES = frozenset({"api", "maintenance"})


@pytest.mark.parametrize("destination", ["local", "producao", "coolify"])
def test_so_api_e_manutencao_montam_webhook_secret_key(secrets_dir: Path, destination: str) -> None:
    services = _destinations(secrets_dir)[destination]
    assert set(services) >= WEBHOOK_SECRET_SERVICES
    for name, config in services.items():
        targets = secret_targets(config)
        environment = config.get("environment") or {}
        if name in WEBHOOK_SECRET_SERVICES:
            assert targets[WEBHOOK_SECRET_KEY] == WEBHOOK_SECRET_KEY_PATH, (destination, name)
            assert environment[WEBHOOK_SECRET_KEY_ENV] == WEBHOOK_SECRET_KEY_PATH, (
                destination,
                name,
            )
        else:
            assert WEBHOOK_SECRET_KEY not in targets, (destination, name)
            assert WEBHOOK_SECRET_KEY_ENV not in environment, (destination, name)


def test_webhook_secret_key_no_coolify_e_compose_vem_do_arquivo_esperado(
    production: dict[str, Any], secrets_dir: Path
) -> None:
    expected_file = str(secrets_dir / WEBHOOK_SECRET_KEY)
    assert production["secrets"][WEBHOOK_SECRET_KEY]["file"] == expected_file
    published = json.loads((ROOT / "deploy/coolify/app.json").read_text(encoding="utf-8"))
    assert published["secrets"][WEBHOOK_SECRET_KEY] == {
        "file": "/srv/goblinshift/secrets/webhook_secret_key",
        "name": "goblinshift_webhook_secret_key",
    }
