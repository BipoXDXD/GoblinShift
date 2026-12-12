"""Âncora do digest do executor no Compose do Coolify (proteção contra image prune).

Os containers de tentativa do executor são efêmeros (`executor-ctl` os remove ao fim da Run).
Sem um container do Compose referenciando `GS_EXECUTOR_IMAGE`, o Docker Cleanup forçado do
Coolify (`CleanupDocker.php`) e o cron `/etc/cron.d/docker-image-prune` removem a imagem do
daemon após a publicação, fazendo todas as Runs seguintes falharem com `INFRA_POISON`.

O serviço `executor-pin` no `deploy/coolify/app.json` replica o padrão one-shot de `migrate` e
`storage-init`: termina imediatamente com código 0 (`restart: "no"`), herda
`coolify.type=application` (preservado pelo cleanup de containers do Coolify) e mantém a imagem
da release atual em uso pelo daemon até a próxima release substituí-la pelo novo digest.
"""

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
COOLIFY_APP = ROOT / "deploy" / "coolify" / "app.json"
REQUIRED_EXECUTOR_IMAGE = re.compile(r"\$\{GS_EXECUTOR_IMAGE:\?[^}]+\}")


def _app_document() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(COOLIFY_APP.read_text(encoding="utf-8"))
    return document


def test_executor_pin_ancora_a_mesma_imagem_do_executor_da_release() -> None:
    services = _app_document()["services"]
    pin = services["executor-pin"]

    expected_image = services["worker"]["environment"]["GS_EXECUTOR_IMAGE"]
    assert REQUIRED_EXECUTOR_IMAGE.fullmatch(expected_image) is not None
    assert services["api"]["environment"]["GS_EXECUTOR_IMAGE"] == expected_image
    assert services["maintenance"]["environment"]["GS_EXECUTOR_IMAGE"] == expected_image
    assert pin["image"] == expected_image
    assert pin["pull_policy"] == "never"
    assert pin["restart"] == "no"
    assert pin["container_name"] == "goblinshift-executor-pin-1"
    assert pin["entrypoint"] == ["python", "-c", "pass"]


def test_executor_pin_e_totalmente_confinado_e_sem_segredos_ou_dependencias() -> None:
    services = _app_document()["services"]
    pin = services["executor-pin"]

    assert pin["user"] == "61000:61001"
    assert pin["cap_drop"] == ["ALL"]
    assert pin["security_opt"] == ["no-new-privileges:true"]
    assert pin["read_only"] is True
    assert pin["network_mode"] == "none"
    assert pin["labels"] == ["traefik.enable=false"]
    assert pin["logging"] == {
        "driver": "local",
        "options": {"max-file": "2", "max-size": "1m"},
    }
    assert pin["deploy"]["resources"]["limits"] == {
        "memory": "64M",
        "cpus": "0.10",
        "pids": 32,
    }
    for forbidden in (
        "networks",
        "ports",
        "volumes",
        "secrets",
        "depends_on",
        "env_file",
        "build",
        "environment",
        "command",
    ):
        assert forbidden not in pin, forbidden
    for name, other in services.items():
        if name != "executor-pin":
            assert "executor-pin" not in (other.get("depends_on") or {}), name
