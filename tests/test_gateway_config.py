"""Configuração estática do gateway Caddy: rotação de logs e filtro de privacidade.

Valida a rotação explícita de logs em ``deploy/coolify/gateway.json`` (driver ``json-file`` com
``max-size: "10m"`` e ``max-file: "3"``) e as diretivas de filtro/privacidade em
``docker/gateway/Caddyfile`` sem depender de Docker.
"""

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
GATEWAY_JSON = ROOT / "deploy" / "coolify" / "gateway.json"
CADDYFILE = ROOT / "docker" / "gateway" / "Caddyfile"


def _gateway_proxy() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(GATEWAY_JSON.read_text(encoding="utf-8"))
    proxy: dict[str, Any] = document["services"]["proxy"]
    return proxy


def _caddyfile_without_comments() -> str:
    return "\n".join(
        line.split("#", 1)[0] for line in CADDYFILE.read_text(encoding="utf-8").splitlines()
    )


def test_gateway_json_configura_rotacao_de_logs_json_file() -> None:
    logging = _gateway_proxy().get("logging")

    assert logging == {
        "driver": "json-file",
        "options": {
            "max-size": "10m",
            "max-file": "3",
        },
    }


def test_gateway_caddyfile_filtra_logs_sem_query_ip_completo_ou_cabecalhos() -> None:
    text = _caddyfile_without_comments()

    assert "format filter {" in text
    assert "wrap json" in text
    assert re.search(r'request>uri\s+regexp\s+\\\?\.\*\$\s+""', text)
    assert re.search(r"request>remote_ip\s+ip_mask\s*\{\s*ipv4\s+24\s+ipv6\s+48\s*\}", text)
    assert re.search(r"request>client_ip\s+ip_mask\s*\{\s*ipv4\s+24\s+ipv6\s+48\s*\}", text)
    assert "request>headers delete" in text


def test_gateway_caddyfile_mantem_proxy_protocol_e_redirecionamento_https() -> None:
    text = _caddyfile_without_comments()

    assert "proxy_protocol {" in text
    assert "fallback_policy reject" in text
    assert "trusted_proxies_strict" in text
    assert "redir https://{host}{uri} 308" in text
    assert "import /etc/caddy/conf.d/*.caddy" in text
