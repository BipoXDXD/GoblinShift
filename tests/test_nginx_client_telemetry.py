"""O receptor tem teto real de 4 KiB e zona que não consome operações do produto."""

import json
import math
import shlex
import time

import pytest

from tests.test_nginx_edge_limits import _burst_command, _parse
from tests.test_nginx_edge_limits import stack as stack
from tests.test_nginx_logs import NginxLogs, Response

pytestmark = pytest.mark.nginx
PATH = "/api/v1/telemetry/client"


def test_rajada_analitica_nao_gasta_zona_api(stack: NginxLogs) -> None:
    address = "198.51.100.170"
    started = time.monotonic()
    hits = _parse(stack.shell(stack.edge, _burst_command(PATH, 40, address, method="POST")))
    elapsed = time.monotonic() - started
    accepted = sum(hit.status == 204 for hit in hits)
    limited = [hit for hit in hits if hit.status == 429]
    assert 11 <= accepted <= 11 + math.ceil(elapsed)
    assert len(limited) == 40 - accepted > 0
    assert all(hit.retry_after == "1" for hit in limited)
    assert all(json.loads(hit.body)["code"] == "RATE_LIMITED" for hit in limited)
    product = _parse(stack.shell(stack.edge, _burst_command("/api/v1/me", 41, address)))
    assert len(product) == 41
    assert all(hit.status == 204 for hit in product)


@pytest.mark.parametrize(("size", "status"), [(4096, 204), (4097, 413)])
def test_teto_de_corpo_real_da_telemetria(stack: NginxLogs, size: int, status: int) -> None:
    curl = shlex.join(
        [
            "curl",
            "-sS",
            "-i",
            "-X",
            "POST",
            "-H",
            "X-Forwarded-For: 198.51.100.171",
            "--data-binary",
            "@-",
            f"http://nginx{PATH}",
        ]
    )
    response = Response.parse(stack.shell(stack.edge, f"head -c {size} /dev/zero | {curl}"))
    assert response.status == status
    if status == 413:
        assert response.header_values("Content-Type") == ["application/problem+json"]
        assert json.loads(response.body)["code"] == "BODY_TOO_LARGE"
