"""Premissas do tráfego e da release que tornam a Alternativa A do ADR 050 segura.

Estes testes travam as condições que impedem `unhealthy` na `api` ou no `nginx` de derrubar o
tráfego e mantêm explícita a escolha atual da release (`healthy` + GET único `200` em
`receiver.py`). Mudar qualquer uma destas premissas exige revisitar o ADR 050.
"""

import http.client
import importlib.util
import json
import re
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
COOLIFY_APP = ROOT / "deploy" / "coolify" / "app.json"
COMPOSE_BASE = ROOT / "compose.yaml"
COMPOSE_PROD = ROOT / "compose.prod.yaml"
GATEWAY_SITES = ROOT / "docker" / "gateway" / "sites"
RECEIVER_PATH = ROOT / "deploy" / "coolify" / "release" / "receiver.py"

_FORBIDDEN_CADDY_HEALTH_DIRECTIVES = re.compile(r"\b(?:health_uri|health_port|fail_duration)\b")
_DIGEST = "sha256:" + "b" * 64
_SHA = "a" * 40


def _load_receiver() -> ModuleType:
    spec = importlib.util.spec_from_file_location("coolify_release_receiver", RECEIVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _coolify_services() -> dict[str, dict[str, Any]]:
    services: dict[str, dict[str, Any]] = json.loads(COOLIFY_APP.read_text(encoding="utf-8"))[
        "services"
    ]
    return services


def _labels_as_pairs(raw_labels: Any) -> list[tuple[str, str]]:
    if isinstance(raw_labels, dict):
        return [(str(k), str(v)) for k, v in raw_labels.items()]
    if isinstance(raw_labels, list):
        pairs: list[tuple[str, str]] = []
        for item in raw_labels:
            key, _, value = str(item).partition("=")
            pairs.append((key, value))
        return pairs
    return []


@pytest.mark.parametrize("name", ["api", "nginx"])
def test_api_e_nginx_nao_sao_roteados_pelo_traefik(name: str) -> None:
    service = _coolify_services()[name]
    labels = dict(_labels_as_pairs(service.get("labels")))

    assert labels.get("traefik.enable") == "false"


@pytest.mark.parametrize("name", ["api", "nginx"])
def test_api_e_nginx_reiniciam_apenas_na_saida_do_processo(name: str) -> None:
    service = _coolify_services()[name]

    assert service.get("restart") == "unless-stopped"


def test_nenhum_servico_usa_autoheal_por_imagem_nome_ou_rotulo() -> None:
    sources: list[tuple[str, dict[str, Any]]] = [
        ("app.json", _coolify_services()),
        (
            "compose.yaml",
            yaml.safe_load(COMPOSE_BASE.read_text(encoding="utf-8"))["services"],
        ),
        (
            "compose.prod.yaml",
            yaml.safe_load(COMPOSE_PROD.read_text(encoding="utf-8"))["services"],
        ),
    ]
    for source_name, services in sources:
        for service_name, service in services.items():
            assert "autoheal" not in service_name.lower(), source_name
            image = str(service.get("image", ""))
            assert "autoheal" not in image.lower(), f"{source_name}:{service_name}"
            for key, value in _labels_as_pairs(service.get("labels")):
                assert "autoheal" not in key.lower(), f"{source_name}:{service_name}"
                assert "autoheal" not in value.lower(), f"{source_name}:{service_name}"


def test_gateway_caddy_nao_faz_healthcheck_ativo_nem_quarentena_de_upstream() -> None:
    caddy_files = sorted(GATEWAY_SITES.glob("*.caddy"))
    assert {path.name for path in caddy_files} >= {"goblinshift.dev.caddy", "stillon.tech.caddy"}

    for path in caddy_files:
        active_lines = "\n".join(
            line.split("#", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()
        )
        match = _FORBIDDEN_CADDY_HEALTH_DIRECTIVES.search(active_lines)
        assert match is None, f"{path.name} ganhou diretiva proibida pelo ADR 050: {match[0]}"


def test_receiver_exige_container_healthy_em_validate_runtime() -> None:
    receiver = _load_receiver()

    healthy_record = {
        "Image": _DIGEST,
        "State": {"Status": "running", "Health": {"Status": "healthy"}},
        "Config": {"Labels": {"coolify.applicationUuid": "app-uuid"}},
    }
    receiver.validate_runtime(healthy_record, "app-uuid", _DIGEST)

    for bad_health in ("unhealthy", "starting"):
        bad_record = {
            "Image": _DIGEST,
            "State": {"Status": "running", "Health": {"Status": bad_health}},
            "Config": {"Labels": {"coolify.applicationUuid": "app-uuid"}},
        }
        with pytest.raises(ValueError, match="not healthy"):
            receiver.validate_runtime(bad_record, "app-uuid", _DIGEST)


def test_receiver_readiness_exige_200_em_get_unico_sem_aceitar_503() -> None:
    receiver = _load_receiver()
    attempts: list[tuple[str, str]] = []

    class FakeResponse:
        def __init__(self, status: int, body: bytes) -> None:
            self.status = status
            self._body = body

        def read(self) -> bytes:
            return self._body

    class Single503Connection:
        def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
            self.host = host
            self.port = port

        def request(self, method: str, path: str) -> None:
            attempts.append((method, path))

        def getresponse(self) -> FakeResponse:
            return FakeResponse(503, b"Service Unavailable")

        def close(self) -> None:
            pass

    def fake_api(path: str, method: str = "GET", payload: Any = None) -> Any:
        if path.startswith("deployments/applications/"):
            return {"deployments": [], "count": 0}
        if path.endswith("/start"):
            return {"deployment_uuid": "dep-1"}
        return {"status": "finished"}

    inspect_payload = json.dumps(
        [
            {
                "Image": _DIGEST,
                "State": {"Status": "running", "Health": {"Status": "healthy"}},
                "Config": {"Labels": {"coolify.applicationUuid": "app-uuid"}},
                "NetworkSettings": {"Networks": {"internal": {"IPAddress": "172.30.0.10"}}},
            }
        ]
    ).encode()

    release = {
        "project": "duora",
        "commit": _SHA,
        "images": {"edge": "ghcr.io/bipoxdxd/duora-edge@" + _DIGEST},
    }
    config = {
        "uuid": "app-uuid",
        "containers": ["api"],
        "image_roles": {"api": "edge"},
        "readiness": [{"container": "api", "network": "internal", "port": 8000, "path": "/readyz"}],
    }

    with (
        tempfile.TemporaryDirectory() as temp_dir,
        patch.object(receiver, "api", side_effect=fake_api),
        patch.object(receiver, "configure_duora"),
        patch.object(receiver, "command", return_value=inspect_payload),
        patch.object(http.client, "HTTPConnection", Single503Connection),
        pytest.raises(ValueError, match="Application readiness failed"),
    ):
        receiver.deploy(release, {}, config, Path(temp_dir), {"edge": _DIGEST})

    assert attempts == [("GET", "/readyz")]
