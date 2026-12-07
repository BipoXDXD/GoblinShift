"""Configuração e segredos da identidade web (docs/GoblinShiftPlan.md, 3.6; fatia 6).

Em produção, a API não sobe sem qualquer segredo ou identificador de que o login dependa: a falha
aparece no deploy, e não no primeiro login. Fora de produção, as chaves do servidor têm um valor
de desenvolvimento, e o provedor sem cliente configurado fica desligado.
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from goblinshift.entrypoints.api.app import create_app
from goblinshift.files.missing import DEFAULT_MAX_ABSENT_RATIO
from goblinshift.platform.settings import (
    MissingSecretError,
    Settings,
    WebConfigError,
    describe_config_error,
)

SECRET = "s" * 32
EXECUTOR_IMAGE = "ghcr.io/bipoxdxd/goblinshift-executor@sha256:" + "a" * 64
ORIGIN = "https://goblinshift.dev"
BOOT_TIMEOUT_SECONDS = 60
ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
PASSWORD_CANARY = "CANARY-senha-do-banco-na-variavel"  # noqa: S105 (valor de teste)
PASSWORD_IN_FILE = "senha-do-arquivo"  # noqa: S105 (valor de teste)
DEV_PASSWORD = "goblinshift"  # noqa: S105 (padrão da pilha local, não é segredo)
ADMIN_COMMAND = [sys.executable, "-m", "goblinshift.entrypoints.admin_cli"]
WORKER_COMMAND = [sys.executable, "-m", "goblinshift.entrypoints.worker"]
MAINTENANCE_COMMAND = [sys.executable, "-m", "goblinshift.entrypoints.maintenance"]
MIGRATE_COMMAND = [sys.executable, "-m", "alembic", "upgrade", "head"]
# Segredo abaixo do mínimo, com marca própria: se aparecer na saída, o valor vazou.
SHORT_CANARY = "CANARY-curto"
SECOND_CANARY = "CANARY-hash-curto"
API_COMMAND = [
    sys.executable, "-m", "uvicorn", "goblinshift.entrypoints.api.app:create_app",
    "--factory", "--host", "127.0.0.1", "--port", "0",
]  # fmt: skip

SECRET_FILES = (
    "google_client_secret_file",
    "github_client_secret_file",
    "csrf_secret_file",
    "login_cookie_secret_file",
)
CLIENT_IDS = ("google_client_id", "github_client_id")


def _secret_file(tmp_path: Path, name: str, value: str) -> Path:
    path = tmp_path / name
    path.write_text(value + "\n")
    return path


def _production(tmp_path: Path, **overrides: Any) -> Settings:
    """Configuração de produção completa; cada teste tira ou troca uma peça."""
    values: dict[str, Any] = {
        "environment": "production",
        "db_port": 1,
        "db_password_file": _secret_file(tmp_path, "db_password", PASSWORD_IN_FILE),
        "cursor_secret": SecretStr(SECRET),
        "user_hash_secret": SecretStr(SECRET),
        "webhook_secret_key": SecretStr(SECRET),
        "runner": "executor_ctl",
        "executor_image": EXECUTOR_IMAGE,
        "public_origin": ORIGIN,
        "google_client_id": "id-google.apps.googleusercontent.com",
        "github_client_id": "id-github",
        "google_client_secret_file": _secret_file(tmp_path, "google", "segredo-google"),
        "github_client_secret_file": _secret_file(tmp_path, "github", "segredo-github"),
        "csrf_secret_file": _secret_file(tmp_path, "csrf", "c" * 64),
        "login_cookie_secret_file": _secret_file(tmp_path, "login", "l" * 64),
    }
    values.update(overrides)
    return Settings.model_validate(values)


def _production_env(settings: Settings) -> dict[str, str]:
    """O ambiente de produção de um processo real, sem o arquivo de senha do banco."""
    return {
        "PATH": os.environ["PATH"],
        "GS_ENVIRONMENT": "production",
        # Porta fechada: numa regressão, a falha é imediata e não alcança outro Postgres da máquina.
        "GS_DB_HOST": "127.0.0.1",
        "GS_DB_PORT": str(settings.db_port),
        "GS_CURSOR_SECRET": SECRET,
        "GS_USER_HASH_SECRET": SECRET,
        "GS_WEBHOOK_SECRET_KEY": SECRET,
        "GS_RUNNER": "executor_ctl",
        "GS_EXECUTOR_IMAGE": EXECUTOR_IMAGE,
        "GS_PUBLIC_ORIGIN": ORIGIN,
        "GS_GOOGLE_CLIENT_ID": "id-google",
        "GS_GITHUB_CLIENT_ID": "id-github",
        "GS_GOOGLE_CLIENT_SECRET_FILE": str(settings.google_client_secret_file),
        "GS_GITHUB_CLIENT_SECRET_FILE": str(settings.github_client_secret_file),
        "GS_CSRF_SECRET_FILE": str(settings.csrf_secret_file),
        "GS_LOGIN_COOKIE_SECRET_FILE": str(settings.login_cookie_secret_file),
    }


def _checkout_pythonpath() -> str:
    """O src deste checkout à frente: o editable da .venv pode apontar para outro clone."""
    inherited = os.environ.get("PYTHONPATH")
    return os.pathsep.join([str(SRC), inherited]) if inherited else str(SRC)


def _run_process(command: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - comando fixo do próprio teste, sem shell
        command,
        capture_output=True,
        text=True,
        env={**env, "PYTHONPATH": _checkout_pythonpath()},
        check=False,
        timeout=BOOT_TIMEOUT_SECONDS,
        cwd=ROOT,
    )


def test_producao_completa_sobe(tmp_path: Path) -> None:
    app = create_app(_production(tmp_path))

    assert app.state.web_identity.public_origin == ORIGIN


def test_producao_le_segredos_dos_arquivos_sem_a_quebra_de_linha(tmp_path: Path) -> None:
    web = _production(tmp_path).web_identity()

    assert web.google is not None
    assert web.github is not None
    secrets = (web.google.client_secret, web.github.client_secret)
    assert secrets == ("segredo-google", "segredo-github")
    assert web.csrf_key == b"c" * 64
    assert web.login_cookie_key == b"l" * 64


@pytest.mark.parametrize("missing", SECRET_FILES)
def test_producao_sem_segredo_nao_sobe(tmp_path: Path, missing: str) -> None:
    with pytest.raises(MissingSecretError, match=f"GS_{missing.upper()}"):
        create_app(_production(tmp_path, **{missing: None}))


@pytest.mark.parametrize("missing", SECRET_FILES)
def test_arquivo_de_segredo_inexistente_nao_sobe(tmp_path: Path, missing: str) -> None:
    with pytest.raises(MissingSecretError, match=f"GS_{missing.upper()}"):
        _production(tmp_path, **{missing: tmp_path / "nao-existe"}).web_identity()


@pytest.mark.parametrize("missing", SECRET_FILES)
def test_arquivo_de_segredo_vazio_nao_sobe(tmp_path: Path, missing: str) -> None:
    empty = _secret_file(tmp_path, "vazio", "  ")

    with pytest.raises(MissingSecretError, match=f"GS_{missing.upper()}"):
        _production(tmp_path, **{missing: empty}).web_identity()


@pytest.mark.skipif(os.geteuid() == 0, reason="root lê qualquer arquivo")
@pytest.mark.parametrize("missing", SECRET_FILES)
def test_arquivo_de_segredo_ilegivel_nao_sobe_e_diz_qual(tmp_path: Path, missing: str) -> None:
    """No host o arquivo precisa de modo 644: com 600 o UID da API não o lê (README)."""
    unreadable = _secret_file(tmp_path, "ilegivel", "s" * 64)
    unreadable.chmod(0)

    with pytest.raises(MissingSecretError, match=f"GS_{missing.upper()}.*644"):
        _production(tmp_path, **{missing: unreadable}).web_identity()


@pytest.mark.parametrize("missing", SECRET_FILES)
def test_caminho_de_segredo_que_e_diretorio_nao_sobe(tmp_path: Path, missing: str) -> None:
    directory = tmp_path / "diretorio"
    directory.mkdir()

    with pytest.raises(MissingSecretError, match=f"GS_{missing.upper()}"):
        _production(tmp_path, **{missing: directory}).web_identity()


def test_boot_real_sem_segredo_sai_com_erro_que_nomeia_a_variavel(tmp_path: Path) -> None:
    """O mesmo comando da imagem: o processo termina, e a última linha diz o que falta."""
    settings = _production(tmp_path, github_client_secret_file=tmp_path / "nao-existe")
    env = {**_production_env(settings), "GS_DB_PASSWORD_FILE": str(settings.db_password_file)}

    result = _run_process(API_COMMAND, env)

    assert result.returncode != 0
    last_line = result.stderr.strip().splitlines()[-1]
    assert last_line.startswith("goblinshift.platform.settings.MissingSecretError:")
    assert "GS_GITHUB_CLIENT_SECRET_FILE" in last_line


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(API_COMMAND, id="api"),
        pytest.param(MIGRATE_COMMAND, id="migrate"),
        pytest.param(WORKER_COMMAND, id="worker"),
        pytest.param(MAINTENANCE_COMMAND, id="maintenance"),
        pytest.param(
            [*ADMIN_COMMAND, "create-user", "--display-name", "Sem arquivo"], id="gs-admin"
        ),
    ],
)  # fmt: skip
def test_processo_real_em_producao_sem_o_arquivo_de_senha_nao_sobe(
    tmp_path: Path, command: list[str]
) -> None:
    """Todo processo que abre o banco para antes de conectar, sem mostrar a senha da variável."""
    env = {**_production_env(_production(tmp_path)), "GS_DB_PASSWORD": PASSWORD_CANARY}

    result = _run_process(command, env)

    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "GS_DB_PASSWORD_FILE é obrigatório em produção" in output
    assert PASSWORD_CANARY not in output


def test_ambiente_dos_processos_reais_aponta_para_uma_porta_fechada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Numa regressão, o processo falha rápido em vez de achar o Postgres de outro projeto."""
    for name, value in _production_env(_production(tmp_path)).items():
        monkeypatch.setenv(name, value)

    settings = Settings()

    assert (settings.db_host, settings.db_port) == ("127.0.0.1", 1)


def test_gs_admin_sem_o_arquivo_de_senha_sai_com_uma_linha_e_sem_a_senha(tmp_path: Path) -> None:
    env = {**_production_env(_production(tmp_path)), "GS_DB_PASSWORD": PASSWORD_CANARY}

    result = _run_process([*ADMIN_COMMAND, "create-user", "--display-name", "Sem arquivo"], env)

    assert result.returncode == 3
    assert result.stdout == ""
    assert result.stderr.splitlines() == ["gs-admin: GS_DB_PASSWORD_FILE é obrigatório em produção"]


def test_gs_admin_sem_segredo_pedido_pelo_comando_sai_com_uma_linha(tmp_path: Path) -> None:
    """O segredo que só o comando usa falta depois de o engine existir, e sai do mesmo jeito."""
    settings = _production(tmp_path)
    env = {**_production_env(settings), "GS_DB_PASSWORD_FILE": str(settings.db_password_file)}
    del env["GS_USER_HASH_SECRET"]

    result = _run_process([*ADMIN_COMMAND, "find-user", "--user-hash", "a" * 64], env)

    assert result.returncode == 3
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        "gs-admin: GS_USER_HASH_SECRET_FILE é obrigatório em produção"
    ]


def test_producao_le_a_senha_do_banco_do_arquivo_sem_a_quebra_de_linha(tmp_path: Path) -> None:
    assert _production(tmp_path).database_url.password == PASSWORD_IN_FILE


def test_producao_sem_o_arquivo_de_senha_nao_sobe(tmp_path: Path) -> None:
    with pytest.raises(MissingSecretError, match="GS_DB_PASSWORD_FILE"):
        create_app(_production(tmp_path, db_password_file=None))


def test_producao_nao_aceita_a_senha_em_variavel_no_lugar_do_arquivo(tmp_path: Path) -> None:
    settings = _production(tmp_path, db_password_file=None, db_password=PASSWORD_CANARY)

    with pytest.raises(MissingSecretError, match="GS_DB_PASSWORD_FILE") as caught:
        _ = settings.database_url

    assert PASSWORD_CANARY not in str(caught.value)


@pytest.mark.skipif(os.geteuid() == 0, reason="root lê qualquer arquivo")
def test_arquivo_de_senha_ilegivel_nao_sobe_e_nao_culpa_a_api(tmp_path: Path) -> None:
    """A API, o worker e a migração leem o mesmo arquivo: a mensagem não cita um processo só."""
    unreadable = _secret_file(tmp_path, "ilegivel", PASSWORD_IN_FILE)
    unreadable.chmod(0)
    settings = _production(tmp_path, db_password_file=unreadable)

    with pytest.raises(MissingSecretError) as caught:
        _ = settings.database_url

    assert str(caught.value) == (
        "GS_DB_PASSWORD_FILE aponta para um arquivo que o processo não pode ler "
        "(no host, use modo 644)"
    )


@pytest.mark.parametrize("environment", ["development", "test", "production"])
def test_arquivo_de_senha_inexistente_nao_sobe(tmp_path: Path, environment: str) -> None:
    settings = Settings.model_validate(
        {"environment": environment, "db_password_file": tmp_path / "nao-existe"}
    )

    with pytest.raises(MissingSecretError, match="GS_DB_PASSWORD_FILE"):
        _ = settings.database_url


@pytest.mark.parametrize("environment", ["development", "test", "production"])
def test_arquivo_de_senha_vazio_nao_sobe(tmp_path: Path, environment: str) -> None:
    empty = _secret_file(tmp_path, "vazio", "  ")
    settings = Settings.model_validate({"environment": environment, "db_password_file": empty})

    with pytest.raises(MissingSecretError, match="GS_DB_PASSWORD_FILE"):
        _ = settings.database_url


@pytest.mark.parametrize("environment", ["development", "test"])
def test_fora_de_producao_o_banco_usa_a_senha_padrao_sem_o_arquivo(
    environment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GS_DB_PASSWORD", raising=False)
    monkeypatch.delenv("GS_DB_PASSWORD_FILE", raising=False)

    settings = Settings.model_validate({"environment": environment})

    assert settings.database_url.password == DEV_PASSWORD


@pytest.mark.parametrize("environment", ["development", "test"])
def test_fora_de_producao_o_arquivo_de_senha_vence_a_senha_padrao(
    tmp_path: Path, environment: str
) -> None:
    password_file = _secret_file(tmp_path, "db_password", PASSWORD_IN_FILE)

    settings = Settings.model_validate(
        {"environment": environment, "db_password_file": password_file}
    )

    assert settings.database_url.password == PASSWORD_IN_FILE


@pytest.mark.parametrize("key_file", ["csrf_secret_file", "login_cookie_secret_file"])
def test_chave_do_servidor_curta_nao_sobe(tmp_path: Path, key_file: str) -> None:
    short = _secret_file(tmp_path, "curta", "k" * 31)

    with pytest.raises(WebConfigError, match="32"):
        _production(tmp_path, **{key_file: short}).web_identity()


def test_chave_do_servidor_com_32_caracteres_e_aceita(tmp_path: Path) -> None:
    exact = _secret_file(tmp_path, "exata", "k" * 32)

    web = _production(tmp_path, csrf_secret_file=exact).web_identity()

    assert web.csrf_key == b"k" * 32


def test_segredo_anterior_do_csrf_e_lido_do_arquivo(tmp_path: Path) -> None:
    previous = _secret_file(tmp_path, "csrf-anterior", "p" * 64)

    web = _production(tmp_path, csrf_secret_previous_file=previous).web_identity()

    assert web.csrf_previous_key == b"p" * 64


def test_segredo_anterior_curto_demais_e_recusado(tmp_path: Path) -> None:
    short = _secret_file(tmp_path, "csrf-anterior", "p" * 31)

    with pytest.raises(WebConfigError, match=r"GS_CSRF_SECRET_PREVIOUS_FILE.*32"):
        _production(tmp_path, csrf_secret_previous_file=short).web_identity()


def test_segredo_anterior_inexistente_nao_sobe(tmp_path: Path) -> None:
    with pytest.raises(MissingSecretError, match="GS_CSRF_SECRET_PREVIOUS_FILE"):
        _production(tmp_path, csrf_secret_previous_file=tmp_path / "nao-existe").web_identity()


@pytest.mark.parametrize("environment", ["production", "development"])
def test_sem_segredo_anterior_a_config_fica_none(tmp_path: Path, environment: str) -> None:
    settings = (
        _production(tmp_path)
        if environment == "production"
        else Settings.model_validate({"environment": environment})
    )

    assert settings.web_identity().csrf_previous_key is None


def test_segredo_anterior_nao_aparece_no_repr(tmp_path: Path) -> None:
    previous = _secret_file(tmp_path, "csrf-anterior", "p" * 64)

    web = _production(tmp_path, csrf_secret_previous_file=previous).web_identity()

    assert "p" * 64 not in repr(web)


@pytest.mark.parametrize("missing", CLIENT_IDS)
def test_producao_sem_id_de_cliente_nao_sobe(tmp_path: Path, missing: str) -> None:
    with pytest.raises(WebConfigError, match=f"GS_{missing.upper()}"):
        create_app(_production(tmp_path, **{missing: None}))


def test_producao_sem_origem_publica_nao_sobe(tmp_path: Path) -> None:
    with pytest.raises(WebConfigError, match="GS_PUBLIC_ORIGIN"):
        create_app(_production(tmp_path, public_origin=None))


def test_producao_com_origem_http_nao_sobe(tmp_path: Path) -> None:
    with pytest.raises(WebConfigError, match="https"):
        _production(tmp_path, public_origin="http://goblinshift.dev").web_identity()


@pytest.mark.parametrize(
    "origin",
    [
        "goblinshift.dev",
        "https://",
        "https://goblinshift.dev/",
        "https://goblinshift.dev/app",
        "https://goblinshift.dev?x=1",
        "https://goblinshift.dev#x",
        "https://user@goblinshift.dev",
        "ftp://goblinshift.dev",
    ],
)
def test_origem_publica_fora_do_formato_e_recusada(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(public_origin=origin)


@pytest.mark.parametrize("origin", ["https://goblinshift.dev", "http://localhost:8080"])
def test_origem_publica_no_formato_e_aceita(origin: str) -> None:
    assert Settings(public_origin=origin).web_identity().public_origin == origin


@pytest.mark.parametrize("environment", ["development", "test"])
def test_fora_de_producao_tem_chaves_padrao_e_provedores_desligados(environment: str) -> None:
    web = Settings.model_validate({"environment": environment}).web_identity()

    assert web.public_origin == "http://localhost"
    assert len(web.csrf_key) >= 32
    assert len(web.login_cookie_key) >= 32
    assert web.csrf_key != web.login_cookie_key
    assert web.google is None
    assert web.github is None


def test_fora_de_producao_provedor_com_id_e_segredo_fica_ligado(tmp_path: Path) -> None:
    settings = Settings(
        environment="development",
        github_client_id="id-dev",
        github_client_secret_file=_secret_file(tmp_path, "github", "segredo-dev"),
    )

    web = settings.web_identity()

    assert web.github is not None
    assert web.github.client_id == "id-dev"
    assert web.google is None


def test_provedor_configurado_pela_metade_nao_sobe() -> None:
    with pytest.raises(WebConfigError, match="GS_GOOGLE_CLIENT_SECRET_FILE"):
        Settings(environment="development", google_client_id="id-dev").web_identity()


def test_cadastro_fechado_por_padrao() -> None:
    assert Settings().web_identity().signup_open is False


def test_cadastro_aberto_por_configuracao() -> None:
    assert Settings(signup_mode="open").web_identity().signup_open is True


def test_modo_de_cadastro_desconhecido_e_recusado() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"signup_mode": "invite"})


def test_timeout_dos_provedores_padrao_de_5_segundos() -> None:
    assert Settings().web_identity().oauth_http_timeout_s == 5.0


def test_segredos_nao_aparecem_no_repr(tmp_path: Path) -> None:
    web = _production(tmp_path).web_identity()

    text = repr(web)

    for secret in ("segredo-google", "segredo-github", "c" * 64, "l" * 64):
        assert secret not in text


def test_producao_deixa_o_hsts_para_o_nginx(tmp_path: Path) -> None:
    """O Nginx já manda o HSTS; a API repetir o header daria dois valores na resposta."""
    client = TestClient(create_app(_production(tmp_path)))

    response = client.get("/livez")

    assert response.status_code == 200
    assert "strict-transport-security" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


def test_limitador_de_ausentes_tem_o_mesmo_default_do_modulo_de_arquivos() -> None:
    assert Settings().missing_sweep_max_absent_ratio == DEFAULT_MAX_ABSENT_RATIO


def test_describe_config_error_lista_campo_e_tipo_sem_valor() -> None:
    with pytest.raises(ValidationError) as caught:
        Settings.model_validate({"cursor_secret": SHORT_CANARY, "worker_lease_s": "nan"})

    described = describe_config_error(caught.value)

    assert sorted(described) == ["cursor_secret:too_short", "worker_lease_s:finite_number"]
    assert SHORT_CANARY not in repr(described)


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(API_COMMAND, id="api"),
        pytest.param(WORKER_COMMAND, id="worker"),
        pytest.param(MAINTENANCE_COMMAND, id="maintenance"),
    ],
)
def test_segredo_curto_sai_com_2_sem_o_valor(tmp_path: Path, command: list[str]) -> None:
    """O código de saída diz "configuração", e a linha nomeia o campo sem trazer o valor."""
    env = {**_production_env(_production(tmp_path)), "GS_CURSOR_SECRET": SHORT_CANARY}

    result = _run_process(command, env)

    output = result.stdout + result.stderr
    assert result.returncode == 2
    assert SHORT_CANARY not in output
    assert "cursor_secret:too_short" in output


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(MIGRATE_COMMAND, id="migrate"),
        pytest.param([*ADMIN_COMMAND, "create-user", "--display-name", "Curto"], id="gs-admin"),
    ],
)
def test_segredo_curto_nao_aparece_nos_outros_processos(tmp_path: Path, command: list[str]) -> None:
    env = {**_production_env(_production(tmp_path)), "GS_CURSOR_SECRET": SHORT_CANARY}

    result = _run_process(command, env)

    assert result.returncode != 0
    assert SHORT_CANARY not in result.stdout + result.stderr


@pytest.mark.parametrize("lease", ["nan", "inf"])
def test_varios_campos_invalidos_saem_juntos(tmp_path: Path, lease: str) -> None:
    """Dois segredos curtos e a duração não finita: a linha lista os três, sem nenhum valor."""
    env = {
        **_production_env(_production(tmp_path)),
        "GS_CURSOR_SECRET": SHORT_CANARY,
        "GS_USER_HASH_SECRET": SECOND_CANARY,
        "GS_WORKER_LEASE_S": lease,
    }

    result = _run_process(WORKER_COMMAND, env)

    output = result.stdout + result.stderr
    assert result.returncode == 2
    assert SHORT_CANARY not in output
    assert SECOND_CANARY not in output
    assert "cursor_secret:too_short" in output
    assert "user_hash_secret:too_short" in output
    assert "worker_lease_s:finite_number" in output


# Chaves HMAC lidas da variável ou do arquivo montado (#442, 34a; D3): no `docker inspect`, só o
# caminho aparece.
HMAC_KEYS = [("cursor", "cursor_signing_key"), ("user_hash", "user_hash_key")]


@pytest.mark.parametrize(("name", "method"), HMAC_KEYS)
def test_settings_le_o_segredo_do_arquivo_igual_ao_da_variavel(
    tmp_path: Path, name: str, method: str
) -> None:
    by_variable = _production(tmp_path)
    by_file = _production(
        tmp_path,
        **{f"{name}_secret": None, f"{name}_secret_file": _secret_file(tmp_path, name, SECRET)},
    )

    assert getattr(by_file, method)() == getattr(by_variable, method)() == SECRET.encode()


@pytest.mark.parametrize(("name", "method"), HMAC_KEYS)
def test_variavel_e_arquivo_juntos_sao_recusados(tmp_path: Path, name: str, method: str) -> None:
    with pytest.raises(ValidationError) as caught:
        _production(tmp_path, **{f"{name}_secret_file": _secret_file(tmp_path, name, SECRET)})

    assert describe_config_error(caught.value) == [f"{name}_secret_file:value_error"]
    assert SECRET not in str(caught.value)


@pytest.mark.parametrize(("name", "method"), HMAC_KEYS)
def test_producao_sem_nenhum_dos_dois_falha_nomeando_o_arquivo(
    tmp_path: Path, name: str, method: str
) -> None:
    settings = _production(tmp_path, **{f"{name}_secret": None})

    with pytest.raises(MissingSecretError, match=f"GS_{name.upper()}_SECRET_FILE"):
        getattr(settings, method)()


@pytest.mark.parametrize(("name", "method"), HMAC_KEYS)
def test_arquivo_da_chave_hmac_curto_nao_sobe(tmp_path: Path, name: str, method: str) -> None:
    settings = _production(
        tmp_path,
        **{
            f"{name}_secret": None,
            f"{name}_secret_file": _secret_file(tmp_path, name, SHORT_CANARY),
        },
    )

    with pytest.raises(WebConfigError, match=f"GS_{name.upper()}_SECRET_FILE") as caught:
        getattr(settings, method)()
    assert SHORT_CANARY not in str(caught.value)


def test_producao_sem_segredo_de_webhook_nao_sobe(tmp_path: Path) -> None:
    with pytest.raises(MissingSecretError, match="GS_WEBHOOK_SECRET_KEY_FILE"):
        create_app(_production(tmp_path, webhook_secret_key=None))
