"""IP do cliente no gateway Caddy compartilhado, atrás da Cloudflare (ADR 041 e ADR 043).

Sobe a imagem do `gateway.json` com a configuração versionada. A origem de cada conexão vem do
PROXY protocol v2, como o Traefik faz em produção: é ela, e não o que o cliente escreve nos
cabeçalhos, que decide se o `CF-Connecting-IP` vale. A cópia da configuração só troca o que depende
do ambiente (emissor ACME -> local_certs no teste, IP do Traefik, destinos); as regras de IP e o
`caddy validate` sobre a configuração versionada sem arquivos externos seguem o repositório.
"""

import json
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Any

import pytest

from tests.gateway_support import (
    COOLIFY,
    DOCKER_TIMEOUT_SECONDS,
    GATEWAY,
    SITES,
    Gateway,
    copy_gateway_config,
    docker,
    gateway_image,
    gateway_proxy,
    gateway_security_args,
)

CLOUDFLARE_LIST = SITES / "cloudflare-ips.conf"
GOBLINSHIFT = "goblinshift.dev"
STILLON = "stillon.tech"
SITES_BEHIND_CLOUDFLARE = (GOBLINSHIFT, STILLON)
READY_TIMEOUT_SECONDS = 30
READY_POLL_SECONDS = 0.2

CLOUDFLARE_V4 = "173.245.48.10"
CLOUDFLARE_V6 = "2400:cb00::10"
# Primeiro endereço depois de faixas da lista.
JUST_OUTSIDE_V4 = "173.245.64.0"
JUST_OUTSIDE_V6 = "2400:cb01::"
LAST_INSIDE_V4 = "173.245.63.255"
LAST_INSIDE_V6 = "2400:cb00:ffff:ffff:ffff:ffff:ffff:ffff"
DIRECT_V4 = "198.51.100.20"
DIRECT_V6 = "2001:db8:bad::1"
RETIRED_VPS = "179.197.70.102"
CLIENT_V4 = "203.0.113.7"
CLIENT_V6 = "2001:db8:abcd:12::77"
FORGED = "192.0.2.66"
IPV6_GROUPS = 8
# Formatos que uma classe de caracteres deixaria passar. O Nginx não entende os sem porta: sem IP,
# o $remote_addr seria o gateway, e todos que os enviassem cairiam no mesmo balde do limit_req.
NOT_AN_ADDRESS = (
    "....",
    "deadbeef",
    "203.0.113.7:80",
    "256.1.1.1",
    "203.0.113",
    "203.0.113.07",
    "1:2",
    ":::",
    "2001:db8::1::2",
    "1:2:3:4:5:6:7:8:9",
    "12345::1",
)
ECHO_CADDYFILE = """\
:80 {
 respond "xff={header.X-Forwarded-For} cf={header.CF-Connecting-IP}"
}
"""
EDGE_INGRESS_NETWORK = "edge-ingress"
EDGE_GATEWAY_IP = "10.64.250.2"
TRAEFIK_EDGE_INGRESS_IP = "10.64.250.3"
ORIGIN_CERT_DIR = "/data/origin-ca"


def _wait_until_ready(gateway: Gateway) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while True:
        try:
            gateway.echo(GOBLINSHIFT, DIRECT_V4)
            gateway.echo(STILLON, DIRECT_V4)
            gateway.request(f"www.{STILLON}", DIRECT_V4)
            return
        except OSError, AssertionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(READY_POLL_SECONDS)


@pytest.fixture(scope="module")
def gateway(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Gateway]:
    workdir = tmp_path_factory.mktemp("gateway")
    suffix = uuid.uuid4().hex[:8]
    network = f"gs-test-gateway-{suffix}"
    echo = f"gs-test-echo-{suffix}"
    proxy = f"gs-test-proxy-{suffix}"
    image = gateway_image()
    (workdir / "eco").mkdir()
    (workdir / "eco" / "Caddyfile").write_text(ECHO_CADDYFILE)
    docker("network", "create", network)
    try:
        subnet = docker(
            "network", "inspect", "-f", "{{(index .IPAM.Config 0).Subnet}}", network
        ).strip()
        copy_gateway_config(workdir / "caddy", subnet)
        docker(
            "run", "-d", "--name", echo, "--network", network, "--network-alias", "eco",
            "-v", f"{workdir / 'eco'}:/etc/caddy:ro", image,
        )  # fmt: skip
        docker(
            "run", "-d", "--name", proxy, "--network", network, "-p", "127.0.0.1::443",
            *gateway_security_args(),
            "-v", f"{workdir / 'caddy'}:/etc/caddy:ro", image,
        )  # fmt: skip
        published = docker("port", proxy, "443/tcp").splitlines()[0].rsplit(":", 1)[1]
        running = Gateway(proxy, int(published))
        _wait_until_ready(running)
        yield running
    finally:
        subprocess.run(  # noqa: S603 - nomes gerados pelo teste, sem shell
            ["docker", "rm", "--force", echo, proxy],  # noqa: S607
            capture_output=True,
            check=False,
            timeout=DOCKER_TIMEOUT_SECONDS,
        )
        docker("network", "rm", network)


def _cloudflare_ranges() -> list[Any]:
    lines = [
        line
        for line in CLOUDFLARE_LIST.read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert all(line.startswith("remote_ip ") for line in lines), lines
    return [ip_network(line.removeprefix("remote_ip ")) for line in lines]


# --- Contrato dos arquivos ---------------------------------------------------------------------


def test_lista_versionada_tem_as_duas_familias_e_so_faixas_publicas() -> None:
    ranges = _cloudflare_ranges()

    assert {network.version for network in ranges} == {4, 6}
    assert all(network.is_global for network in ranges)
    assert ip_network("173.245.48.0/20") in ranges
    assert ip_network("2400:cb00::/32") in ranges


def test_lista_nao_e_importada_como_site_pelo_glob_do_gateway() -> None:
    assert "import /etc/caddy/conf.d/*.caddy" in (GATEWAY / "Caddyfile").read_text()
    assert CLOUDFLARE_LIST.suffix != ".caddy"


def test_lista_so_vale_nos_sites_atras_da_cloudflare() -> None:
    for host in SITES_BEHIND_CLOUDFLARE:
        site = (SITES / f"{host}.caddy").read_text()
        assert "import cloudflare-ips.conf\n" in site, host
        assert "header_up -CF-Connecting-IP\n" in site, host
    for path in [GATEWAY / "Caddyfile", COOLIFY / "gateway.json"]:
        text = path.read_text()
        assert "cloudflare-ips.conf" not in text, path
        assert "CF-Connecting-IP" not in text, path


# Cabeçalhos de resposta que só o site do GoblinShift emite (tests/test_caddy_headers.py).
CABECALHOS_DO_GOBLINSHIFT = (
    "header -Server",
    'header Strict-Transport-Security "max-age=63072000; includeSubDomains"',
)


def _sem_cabecalhos_de_resposta(site: str) -> str:
    """Tira as linhas de `CABECALHOS_DO_GOBLINSHIFT` e o comentário logo acima de cada uma."""
    linhas = site.splitlines(keepends=True)
    fica = [True] * len(linhas)
    for i, linha in enumerate(linhas):
        if linha.strip() in CABECALHOS_DO_GOBLINSHIFT:
            fica[i] = False
            j = i - 1
            while j >= 0 and linhas[j].startswith(" #"):
                fica[j] = False
                j -= 1
    return "".join(linha for linha, manter in zip(linhas, fica, strict=True) if manter)


def test_site_do_stillon_tem_a_mesma_regra_do_site_do_goblinshift() -> None:
    # Os cabeçalhos de resposta (HSTS do www, `header -Server`) são do GoblinShift
    # (tests/test_caddy_headers.py); a regra comparada é a da Cloudflare e do proxy.
    goblinshift = _sem_cabecalhos_de_resposta((SITES / "goblinshift.dev.caddy").read_text())
    expected = goblinshift.replace(GOBLINSHIFT, STILLON).replace("172.31.0.4:80", "172.31.0.3:80")

    assert (SITES / "stillon.tech.caddy").read_text() == expected


def test_site_do_stillon_mantem_destino_tentativas_e_redirect() -> None:
    site = (SITES / "stillon.tech.caddy").read_text()

    assert "reverse_proxy 172.31.0.3:80 {\n" in site
    assert "lb_try_duration 5s\n" in site
    assert "lb_try_interval 250ms\n" in site
    assert site.endswith("www.stillon.tech {\n redir https://stillon.tech{uri} 308\n}\n")


def test_gateway_fixa_ip_do_traefik_em_rede_dedicada() -> None:
    caddyfile = (GATEWAY / "Caddyfile").read_text()
    gateway_doc = json.loads((COOLIFY / "gateway.json").read_text())
    proxy = gateway_doc["services"]["proxy"]

    assert RETIRED_VPS not in caddyfile
    assert "172.16.1.6" not in caddyfile
    assert f"allow {TRAEFIK_EDGE_INGRESS_IP}/32\n" in caddyfile
    assert f"trusted_proxies static {TRAEFIK_EDGE_INGRESS_IP}/32\n" in caddyfile
    assert proxy["networks"] == {
        "edge": {"ipv4_address": "172.31.0.2"},
        EDGE_INGRESS_NETWORK: {"ipv4_address": EDGE_GATEWAY_IP},
    }
    assert f"traefik.docker.network={EDGE_INGRESS_NETWORK}" in proxy["labels"]
    assert "coolify" not in proxy["networks"]
    assert EDGE_INGRESS_NETWORK in gateway_doc["networks"]


def test_sites_usam_acme_sem_certificado_de_origem() -> None:
    caddyfile = (GATEWAY / "Caddyfile").read_text()

    assert "cert_issuer acme {\n  disable_http_challenge\n }" in caddyfile
    assert ORIGIN_CERT_DIR not in caddyfile
    assert ORIGIN_CERT_DIR not in (COOLIFY / "gateway.json").read_text()
    for host in SITES_BEHIND_CLOUDFLARE:
        site = (SITES / f"{host}.caddy").read_text()
        assert ORIGIN_CERT_DIR not in site
        assert "\n tls " not in site


def _address_pattern() -> re.Pattern[str]:
    site = (SITES / "goblinshift.dev.caddy").read_text()
    match = re.search(r"vars_regexp \{header\.CF-Connecting-IP\} `(?P<regex>[^`]+)`", site)
    assert match is not None
    return re.compile(match["regex"])


def _every_compression() -> list[str]:
    """Todo `::` possível num endereço de 8 grupos: a parte difícil da regex de IPv6."""
    groups = [f"{index:x}" for index in range(1, IPV6_GROUPS + 1)]
    return [
        ":".join(groups[:start]) + "::" + ":".join(groups[start + length :])
        for length in range(1, IPV6_GROUPS + 1)
        for start in range(IPV6_GROUPS - length + 1)
    ]


@pytest.mark.parametrize("address", _every_compression())
def test_regex_aceita_toda_forma_comprimida_de_ipv6(address: str) -> None:
    assert ip_address(address).version == 6
    assert _address_pattern().search(address)


@pytest.mark.parametrize(
    "address", ["0.1.2.3", "9.9.9.9", "10.99.100.199", "200.249.250.255", "255.255.255.255"]
)
def test_regex_aceita_ipv4_nas_fronteiras_dos_octetos(address: str) -> None:
    assert _address_pattern().search(address)


@pytest.mark.parametrize("value", NOT_AN_ADDRESS)
def test_regex_recusa_o_que_nao_e_endereco(value: str) -> None:
    assert _address_pattern().search(value) is None


# --- Gateway real ------------------------------------------------------------------------------

each_site = pytest.mark.parametrize("host", SITES_BEHIND_CLOUDFLARE)


@pytest.mark.gateway
def test_configuracao_versionada_e_valida_no_caddy_sem_arquivos_externos(tmp_path: Path) -> None:
    caddy_dir = tmp_path / "caddy"
    caddy_dir.mkdir()
    shutil.copyfile(GATEWAY / "Caddyfile", caddy_dir / "Caddyfile")
    shutil.copytree(SITES, caddy_dir / "conf.d")
    command = [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        *gateway_security_args(),
        "-v",
        f"{caddy_dir}:/etc/caddy:ro",
        gateway_image(),
        "caddy",
        "validate",
        "--config",
        "/etc/caddy/Caddyfile",
        "--adapter",
        "caddyfile",
    ]
    result = subprocess.run(  # noqa: S603 - argumentos montados pelo teste, sem shell
        command, capture_output=True, text=True, check=False, timeout=DOCKER_TIMEOUT_SECONDS
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.gateway
@each_site
@pytest.mark.parametrize(
    ("edge", "client"),
    [
        (CLOUDFLARE_V4, CLIENT_V4),
        (CLOUDFLARE_V4, CLIENT_V6),
        (CLOUDFLARE_V6, CLIENT_V4),
        (CLOUDFLARE_V6, CLIENT_V6),
        (LAST_INSIDE_V4, CLIENT_V4),
        (LAST_INSIDE_V6, CLIENT_V6),
        (CLOUDFLARE_V4, "2001:DB8:ABCD:12::77"),
        (CLOUDFLARE_V4, "::1"),
        (CLOUDFLARE_V4, "1:2:3:4:5:6:7:8"),
    ],
)
def test_ip_informado_pela_cloudflare_vale(
    gateway: Gateway, host: str, edge: str, client: str
) -> None:
    received = gateway.echo(host, edge, f"CF-Connecting-IP: {client}")

    assert received["xff"] == client


@pytest.mark.gateway
@each_site
def test_cadeia_do_x_forwarded_for_nao_substitui_o_ip_da_cloudflare(
    gateway: Gateway, host: str
) -> None:
    received = gateway.echo(
        host,
        CLOUDFLARE_V4,
        f"CF-Connecting-IP: {CLIENT_V4}",
        f"X-Forwarded-For: {FORGED}, {CLIENT_V4}",
    )

    assert received["xff"] == CLIENT_V4


@pytest.mark.gateway
@each_site
def test_cabecalho_da_cloudflare_nao_segue_ao_destino(gateway: Gateway, host: str) -> None:
    received = gateway.echo(host, CLOUDFLARE_V4, f"CF-Connecting-IP: {CLIENT_V4}")

    assert received["cf"] == ""


@pytest.mark.gateway
@each_site
@pytest.mark.parametrize(
    "source", [DIRECT_V4, DIRECT_V6, JUST_OUTSIDE_V4, JUST_OUTSIDE_V6, RETIRED_VPS]
)
@pytest.mark.parametrize("header", ["CF-Connecting-IP", "X-Forwarded-For"])
def test_ip_forjado_de_fora_da_faixa_e_ignorado(
    gateway: Gateway, host: str, source: str, header: str
) -> None:
    received = gateway.echo(host, source, f"{header}: {FORGED}")

    assert received == {"xff": source, "cf": ""}


@pytest.mark.gateway
def test_x_forwarded_for_vindo_da_vps_aposentada_nao_vale_no_stillon(gateway: Gateway) -> None:
    received = gateway.echo(STILLON, RETIRED_VPS, f"X-Forwarded-For: {FORGED}")

    assert received["xff"] == RETIRED_VPS


@pytest.mark.gateway
@each_site
@pytest.mark.parametrize(
    "headers",
    [
        pytest.param((), id="sem-cabecalho"),
        pytest.param((f"X-Forwarded-For: {FORGED}",), id="so-x-forwarded-for"),
        pytest.param(("CF-Connecting-IP: <script>",), id="valor-que-nao-e-ip"),
        pytest.param((f"CF-Connecting-IP: {FORGED}, {CLIENT_V4}",), id="lista-de-ips"),
        pytest.param(
            (f"CF-Connecting-IP: {CLIENT_V4}", f"CF-Connecting-IP: {FORGED}"),
            id="dois-cabecalhos",
        ),
        *[pytest.param((f"CF-Connecting-IP: {value}",), id=value) for value in NOT_AN_ADDRESS],
    ],
)
def test_borda_da_cloudflare_sem_ip_utilizavel_vale_como_quem_conectou(
    gateway: Gateway, host: str, headers: tuple[str, ...]
) -> None:
    received = gateway.echo(host, CLOUDFLARE_V4, *headers)

    assert received == {"xff": CLOUDFLARE_V4, "cf": ""}


@pytest.mark.gateway
def test_www_do_stillon_redireciona_para_o_dominio(gateway: Gateway) -> None:
    response = gateway.request(f"www.{STILLON}", DIRECT_V4)

    assert response.startswith("HTTP/1.1 308 ")
    assert "location: https://stillon.tech/\r\n" in response.lower()


@pytest.mark.gateway
def test_healthcheck_do_json_passa_no_gateway_real(gateway: Gateway) -> None:
    kind, *command = gateway_proxy()["healthcheck"]["test"]

    assert kind == "CMD"
    docker("exec", gateway.container, *command)
