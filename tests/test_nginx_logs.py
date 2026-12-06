"""Logs do Nginx sem IP completo nem query string (docs/GoblinShiftPlan.md, 1.8 e 3.7).

Sobe a imagem do Nginx com a SPA (docker/web.Dockerfile), com os templates do repositório, e dois
clientes: um no papel do proxy de borda (o único de quem o X-Forwarded-For vale) e outro fora
dela. A API é um Nginx mínimo que responde 204 (ou 404, o eco do X-Forwarded-For e uma conexão
fechada sem resposta, nos caminhos dos outros testes). As requisições vão a `/api/`, que o Nginx
encaminha a ela, e não à SPA. O log de acesso é provado com respostas da API; o log de erro, com
o 413 do teto de corpo e com os 502 de upstream (conexão fechada, porta recusada, API fora do DNS),
que o cliente recebe como 503.
"""

import json
import re
import shlex
import subprocess
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.nginx

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "docker" / "nginx" / "templates"
DOCKERFILE = ROOT / "docker" / "web.Dockerfile"
# Mesma tag do tests/test_nginx_spa.py: o segundo build da suíte sai do cache.
IMAGE = "goblinshift-web:test"
BUILD_TIMEOUT_SECONDS = 900
API = "/api/v1/_log"
EDGE_IP = "172.31.0.2"
COLLECTOR_IP = "172.30.0.250"
DOCKER_TIMEOUT_SECONDS = 60
CANARY_QUERY = f"CANARY-{uuid.uuid4()}"
CANARY_IPV4 = "203.0.113.77"
CANARY_IPV6 = "2001:db8:abcd:12::77"
SPOOFED_IP = "198.51.100.23"
# A API falsa ecoa o X-Forwarded-For que recebeu (prova do IP real), tem um caminho que dá 404 e
# outro que fecha a conexão sem responder (o 444 do Nginx), para o 502 de upstream.
API_ECHO = "/api/v1/_eco"
API_CLOSE = "/api/v1/_fecha"
API_TOO_MANY = "/api/v1/_api_429"
API_STUB = (
    "printf 'server { listen 8000;"
    f' location = {API_ECHO} {{ return 200 "$http_x_forwarded_for"; }}'
    f" location = {API_CLOSE} {{ return 444; }}"
    f" location = {API_TOO_MANY} {{ return 429; }}"
    " location /api/v1/runs/ { return 404; }"
    " location / { return 204; } }' > /etc/nginx/conf.d/default.conf"
    " && exec nginx -g 'daemon off;'"
)
UDP_LISTENER = (
    "use IO::Socket::INET; "
    "$|=1; "
    "my $s = IO::Socket::INET->new(LocalPort => 5514, Proto => 'udp') or die $!; "
    'while ($s->recv(my $msg, 65535)) { print "$msg\\n"; }'
)


def nginx_read_only_args() -> list[str]:
    """`read_only` e `tmpfs` do Nginx no compose.yaml, como argumentos do `docker run`.

    Os testes sobem o Nginx com a raiz só leitura da produção: se ele precisar escrever fora dos
    tmpfs medidos, o teste falha aqui, e não só no e2e.
    """
    nginx = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]["nginx"]
    assert nginx["read_only"] is True
    return ["--read-only", *(arg for mount in nginx["tmpfs"] for arg in ("--tmpfs", mount))]


def _docker(*args: str, timeout: int = DOCKER_TIMEOUT_SECONDS) -> str:
    result = subprocess.run(  # noqa: S603 - argumentos montados pelo teste, sem shell
        ["docker", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        timeout=timeout,
    )
    return result.stdout


def _build_web_image() -> str:
    _docker(
        "build", "--quiet", "--file", str(DOCKERFILE), "--tag", IMAGE, str(ROOT),
        timeout=BUILD_TIMEOUT_SECONDS,
    )  # fmt: skip
    return IMAGE


class NginxLogs:
    """Pilha mínima: rede própria, dois clientes, API falsa e o Nginx com os templates do repo.

    A sub-rede é a que o Docker escolher, para o teste não disputar faixa com outras redes do
    host; por isso a cópia dos templates troca o IP da borda pelo do cliente que faz o papel dela.
    """

    def __init__(self, workdir: Path, *, with_syslog: bool = False) -> None:
        suffix = uuid.uuid4().hex[:8]
        self.network = f"gs-test-nginx-logs-{suffix}"
        self.api = f"gs-test-api-{suffix}"
        self.nginx = f"gs-test-nginx-{suffix}"
        self.edge = f"gs-test-edge-{suffix}"
        self.other = f"gs-test-other-{suffix}"
        self.syslog = f"gs-test-syslog-{suffix}"
        self.with_syslog = with_syslog
        self.templates = workdir / "templates"
        self.image = _build_web_image()

    def start(self) -> None:
        _docker("network", "create", self.network)
        for client in (self.edge, self.other):
            _docker(
                "run", "-d", "--name", client, "--network", self.network,
                "--entrypoint", "sleep", self.image, "infinity",
            )  # fmt: skip
        _docker(
            "run", "-d", "--name", self.api, "--network", self.network,
            "--network-alias", "api", "--entrypoint", "sh", self.image, "-c", API_STUB,
        )  # fmt: skip
        syslog_ip: str | None = None
        if self.with_syslog:
            _docker(
                "run", "-d", "--name", self.syslog, "--network", self.network,
                "--entrypoint", "perl", self.image, "-MIO::Socket::INET", "-e", UDP_LISTENER,
            )  # fmt: skip
            syslog_ip = self.ip(self.syslog)
        self._copy_templates_with_edge_ip(self.ip(self.edge), syslog_ip=syslog_ip)
        _docker(
            "run", "-d", "--name", self.nginx, "--network", self.network,
            "--network-alias", "nginx", "-e", "GS_DOMAIN=_", "-e", "NGINX_ENVSUBST_FILTER=^GS_",
            *nginx_read_only_args(),
            "-v", f"{self.templates}:/etc/nginx/templates:ro", self.image,
        )  # fmt: skip

    def _copy_templates_with_edge_ip(self, edge_ip: str, *, syslog_ip: str | None = None) -> None:
        self.templates.mkdir()
        replaced = 0
        collector_replaced = 0
        for template in TEMPLATES.glob("*.template"):
            text = template.read_text()
            replaced += text.count(EDGE_IP)
            text = text.replace(EDGE_IP, edge_ip)
            if syslog_ip is not None:
                collector_replaced += text.count(COLLECTOR_IP)
                text = text.replace(COLLECTOR_IP, syslog_ip)
            (self.templates / template.name).write_text(text)
        assert replaced, f"IP da borda {EDGE_IP} não encontrado nos templates"
        if syslog_ip is not None:
            assert collector_replaced, (
                f"IP do Collector {COLLECTOR_IP} não encontrado nos templates"
            )

    def close_api_port(self) -> None:
        """Troca a API por um container com o mesmo nome na rede, sem nada ouvindo na 8000."""
        self.remove_api()
        _docker(
            "run", "-d", "--name", self.api, "--network", self.network,
            "--network-alias", "api", "--entrypoint", "sleep", self.image, "infinity",
        )  # fmt: skip

    def remove_api(self) -> None:
        """Tira a API da rede: o nome `api` deixa de existir no DNS do Docker."""
        _docker("rm", "-f", self.api)

    def ip(self, container: str) -> str:
        return _docker(
            "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", container
        ).strip()

    def request(self, client: str, path: str, *headers: str) -> None:
        header_args = [arg for header in headers for arg in ("-H", header)]
        _docker(
            "exec", client, "curl",
            "-fsS", "-o", "/dev/null", "--retry", "30", "--retry-connrefused",
            "--retry-all-errors", "--retry-max-time", "30",
            *header_args, f"http://nginx{path}",
        )  # fmt: skip

    def fetch(self, client: str, path: str, *headers: str) -> Response:
        """Um pedido de `client` ao Nginx, sem falhar em 4xx: status, cabeçalhos e corpo."""
        return self.fetch_many(client, path, 1, *headers)[-1]

    def fetch_many(self, client: str, path: str, count: int, *headers: str) -> list[Response]:
        """`count` pedidos seguidos num só `docker exec`, para caberem no mesmo segundo."""
        header_args = " ".join(f"-H {shlex.quote(header)}" for header in headers)
        url = shlex.quote(f"http://nginx{path}")
        loop = (
            f"for i in $(seq {count}); do curl -sS -i {header_args} {url};"
            f" printf '{RESPONSE_SEPARATOR}'; done"
        )
        dump = self.shell(client, loop)
        return [Response.parse(raw) for raw in dump.split(RESPONSE_SEPARATOR)[:count]]

    def shell(self, client: str, command: str) -> str:
        """Roda `command` no shell de `client` e devolve a saída padrão."""
        return _docker("exec", client, "sh", "-c", command)

    def logs(self) -> tuple[str, str]:
        result = subprocess.run(  # noqa: S603 - argumentos montados pelo teste, sem shell
            ["docker", "logs", self.nginx],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=DOCKER_TIMEOUT_SECONDS,
        )
        return result.stdout, result.stderr

    def syslog_logs(self) -> str:
        return _docker("logs", self.syslog)

    def stop(self) -> None:
        containers = [self.nginx, self.api, self.edge, self.other]
        if self.with_syslog:
            containers.append(self.syslog)
        subprocess.run(  # noqa: S603 - argumentos montados pelo teste, sem shell
            ["docker", "rm", "-f", *containers],  # noqa: S607
            capture_output=True,
            check=False,
            timeout=DOCKER_TIMEOUT_SECONDS,
        )
        subprocess.run(  # noqa: S603 - argumentos montados pelo teste, sem shell
            ["docker", "network", "rm", self.network],  # noqa: S607
            capture_output=True,
            check=False,
            timeout=DOCKER_TIMEOUT_SECONDS,
        )


RESPONSE_SEPARATOR = "\n--gs-test-fim-da-resposta--\n"


@dataclass(frozen=True)
class Response:
    status: int
    headers: list[tuple[str, str]]
    body: str

    @classmethod
    def parse(cls, raw: str) -> Response:
        # O `text=True` do subprocess já trocou os `\r\n` do HTTP por `\n`.
        head, _, body = raw.lstrip().partition("\n\n")
        status_line, *header_lines = head.splitlines()
        headers = []
        for line in header_lines:
            name, _, value = line.partition(":")
            headers.append((name.strip().lower(), value.strip()))
        return cls(int(status_line.split()[1]), headers, body)

    def header_values(self, name: str) -> list[str]:
        return [value for header, value in self.headers if header == name.lower()]


@dataclass(frozen=True)
class Captured:
    stdout: str
    stderr: str
    other_ip: str


@pytest.fixture(scope="module")
def nginx_logs(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Captured]:
    stack = NginxLogs(tmp_path_factory.mktemp("nginx"))
    try:
        stack.start()
        # Aquecimento sem canário: as retentativas enquanto o Nginx sobe ficam fora das provas.
        stack.request(stack.other, f"{API}/aquecimento")
        stack.request(
            stack.edge,
            f"{API}/borda-v4?q={CANARY_QUERY}&token={CANARY_QUERY}",
            f"X-Forwarded-For: {CANARY_IPV4}",
            f"Referer: https://example.com/?q={CANARY_QUERY}",
        )
        stack.request(stack.edge, f"{API}/borda-v6", f"X-Forwarded-For: {CANARY_IPV6}")
        stack.request(stack.other, f"{API}/direto", f"X-Forwarded-For: {SPOOFED_IP}")
        stdout, stderr = stack.logs()
        yield Captured(stdout, stderr, stack.ip(stack.other))
    finally:
        stack.stop()


def _access_entries(stdout: str) -> dict[str, dict[str, Any]]:
    entries = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
    return {entry["path"]: entry for entry in entries}


def test_ip_completo_do_cliente_nao_aparece_em_log_nenhum(nginx_logs: Captured) -> None:
    for full_ip in (CANARY_IPV4, CANARY_IPV6, SPOOFED_IP, nginx_logs.other_ip):
        assert full_ip not in nginx_logs.stdout
        assert full_ip not in nginx_logs.stderr


def test_query_string_nao_aparece_em_log_nenhum(nginx_logs: Captured) -> None:
    assert CANARY_QUERY not in nginx_logs.stdout
    assert CANARY_QUERY not in nginx_logs.stderr


def test_ipv4_vindo_da_borda_e_registrado_truncado_em_24(nginx_logs: Captured) -> None:
    entry = _access_entries(nginx_logs.stdout)[f"{API}/borda-v4"]
    assert entry["client"] == "203.0.113.0"
    assert entry["status"] == 204


def test_ipv6_vindo_da_borda_e_registrado_truncado_em_48(nginx_logs: Captured) -> None:
    assert _access_entries(nginx_logs.stdout)[f"{API}/borda-v6"]["client"] == "2001:db8:abcd::"


def test_x_forwarded_for_de_fora_da_borda_e_ignorado(nginx_logs: Captured) -> None:
    network_24 = nginx_logs.other_ip.rsplit(".", 1)[0] + ".0"
    assert _access_entries(nginx_logs.stdout)[f"{API}/direto"]["client"] == network_24


def test_log_de_acesso_traz_so_os_campos_de_diagnostico(nginx_logs: Captured) -> None:
    # Sem Referer nem User-Agent: o Referer carrega a query string da página de origem.
    assert set(_access_entries(nginx_logs.stdout)[f"{API}/borda-v4"]) == {
        "time",
        "client",
        "method",
        "path",
        "status",
        "bytes_sent",
        "request_time",
        "upstream_status",
        "upstream_response_time",
        "upstream_connect_time",
    }


# --- Log de erro: 413 e 502 sem IP nem query ---------------------------------------------------

# O log de erro do Nginx grava `client:` (IP completo) e `request:` (com a query) no 413 do teto de
# corpo e em toda falha de upstream. Ele fica só com o que é crítico (default.conf); o diagnóstico
# desses casos vem do log de acesso, que trunca o IP, descarta a query e traz o status do upstream.
# Em /api/ o 502 do upstream chega ao cliente como 503 SERVICE_UNAVAILABLE (default.conf); o log de
# acesso guarda o 502 em `upstream_status`.
ERROR_CANARY_QUERY = f"CANARY-{uuid.uuid4()}"
# Acima dos 64k de `client_max_body_size` em /api/.
LARGE_BODY_BYTES = 70_000
# Pedidos a cada meio segundo por mais tempo que o `valid=5s` do resolver: o último já sai com a
# API resolvida de novo, e não com o IP que o Nginx guardou de antes da troca.
RESOLVER_WINDOW_REQUESTS = 16
HTTP_PAYLOAD_TOO_LARGE = 413
HTTP_SERVICE_UNAVAILABLE = 503


@dataclass(frozen=True)
class ErrorCase:
    path: str
    client_ip: str


LARGE_BODY = ErrorCase(f"{API}/corpo-grande", "203.0.113.81")
UPSTREAM_CLOSED = ErrorCase(API_CLOSE, "203.0.113.82")
PORT_CLOSED = ErrorCase(f"{API}/porta-fechada", "203.0.113.83")
API_GONE = ErrorCase(f"{API}/sem-api", "203.0.113.84")


@dataclass(frozen=True)
class ErrorRun:
    stdout: str
    stderr: str
    last_status: dict[ErrorCase, int]


def _canary_curl(case: ErrorCase, *curl_args: str) -> str:
    """Um pedido da borda com o IP e a query canários; imprime só o status."""
    return shlex.join(
        [
            "curl", "-sS", "-o", "/dev/null", "-w", r"%{http_code}\n",
            "-H", f"X-Forwarded-For: {case.client_ip}", *curl_args,
            f"http://nginx{case.path}?token={ERROR_CANARY_QUERY}",
        ]
    )  # fmt: skip


def _last_status(stack: NginxLogs, command: str) -> int:
    return int(stack.shell(stack.edge, command).split()[-1])


def _large_body_status(stack: NginxLogs) -> int:
    # Com `Expect: 100-continue` o Nginx recusa pelo Content-Length, sem o curl mandar o corpo.
    curl = _canary_curl(
        LARGE_BODY, "-X", "POST", "-H", "Expect: 100-continue", "--data-binary", "@-"
    )
    return _last_status(stack, f"head -c {LARGE_BODY_BYTES} /dev/zero | {curl}")


def _status_after_resolver_window(stack: NginxLogs, case: ErrorCase) -> int:
    curl = _canary_curl(case)
    return _last_status(
        stack, f"for i in $(seq {RESOLVER_WINDOW_REQUESTS}); do {curl}; sleep 0.5; done; {curl}"
    )


@pytest.fixture(scope="module")
def error_logs(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ErrorRun]:
    stack = NginxLogs(tmp_path_factory.mktemp("nginx-erro"))
    try:
        stack.start()
        stack.request(stack.other, f"{API}/aquecimento")
        last_status = {
            LARGE_BODY: _large_body_status(stack),
            UPSTREAM_CLOSED: _last_status(stack, _canary_curl(UPSTREAM_CLOSED)),
        }
        stack.close_api_port()
        last_status[PORT_CLOSED] = _status_after_resolver_window(stack, PORT_CLOSED)
        stack.remove_api()
        last_status[API_GONE] = _status_after_resolver_window(stack, API_GONE)
        stdout, stderr = stack.logs()
        yield ErrorRun(stdout, stderr, last_status)
    finally:
        stack.stop()


@pytest.mark.parametrize(
    ("case", "status"),
    [
        (LARGE_BODY, HTTP_PAYLOAD_TOO_LARGE),
        (UPSTREAM_CLOSED, HTTP_SERVICE_UNAVAILABLE),
        (PORT_CLOSED, HTTP_SERVICE_UNAVAILABLE),
        (API_GONE, HTTP_SERVICE_UNAVAILABLE),
    ],
)
def test_caminho_de_erro_responde_com_o_status_esperado(
    error_logs: ErrorRun, case: ErrorCase, status: int
) -> None:
    # Sem o erro de verdade a prova do log não diz nada: o caminho que escreveria no log rodou.
    assert error_logs.last_status[case] == status


@pytest.mark.parametrize(
    "canary",
    [
        ERROR_CANARY_QUERY,
        *(case.client_ip for case in (LARGE_BODY, UPSTREAM_CLOSED, PORT_CLOSED, API_GONE)),
    ],
)
def test_413_e_502_nao_registram_ip_nem_query(error_logs: ErrorRun, canary: str) -> None:
    assert canary not in error_logs.stdout
    assert canary not in error_logs.stderr


def test_log_de_acesso_registra_o_413_sem_upstream(error_logs: ErrorRun) -> None:
    entry = _access_entries(error_logs.stdout)[LARGE_BODY.path]
    assert entry["status"] == HTTP_PAYLOAD_TOO_LARGE
    assert entry["client"] == "203.0.113.0"
    assert entry["upstream_status"] == ""


def test_log_de_acesso_mostra_o_502_do_upstream_que_fechou_a_conexao(error_logs: ErrorRun) -> None:
    entry = _access_entries(error_logs.stdout)[UPSTREAM_CLOSED.path]
    assert entry["status"] == HTTP_SERVICE_UNAVAILABLE
    assert entry["upstream_status"] == "502"
    # Conectou: o tempo de conexão diferencia este caso da porta recusada.
    assert entry["upstream_connect_time"] not in {"", "-"}


def test_log_de_acesso_mostra_o_502_da_porta_recusada(error_logs: ErrorRun) -> None:
    entry = _access_entries(error_logs.stdout)[PORT_CLOSED.path]
    assert entry["status"] == HTTP_SERVICE_UNAVAILABLE
    assert entry["upstream_status"] == "502"
    assert entry["upstream_connect_time"] == "-"


def test_log_de_acesso_mostra_a_falha_sem_upstream_quando_a_api_sai_do_dns(
    error_logs: ErrorRun,
) -> None:
    # Sem resolver o nome, o Nginx não contata upstream nenhum: status do upstream vazio.
    entry = _access_entries(error_logs.stdout)[API_GONE.path]
    assert entry["status"] == HTTP_SERVICE_UNAVAILABLE
    assert entry["upstream_status"] == ""


# --- Syslog UDP das recusas da borda (ADR 051, C1) ---------------------------------------------

SYSLOG_CANARY_QUERY = f"CANARY-{uuid.uuid4()}"
SYSLOG_HEADER = re.compile(r"^<\d+>[^:]+:\d{2}:\d{2}\s+\S+\s+gs_edge:\s+(\{.*\})$")
HTTP_OK = 200
HTTP_NO_CONTENT = 204
HTTP_TOO_MANY_REQUESTS = 429
PRIVACY_FIELDS = {
    "time",
    "client",
    "method",
    "path",
    "status",
    "bytes_sent",
    "request_time",
    "upstream_status",
    "upstream_response_time",
    "upstream_connect_time",
}


@dataclass(frozen=True)
class SyslogRun:
    raw_lines: list[str]
    expected_counts: dict[str, int]
    canary_ips: tuple[str, ...]


def _burst_statuses(stack: NginxLogs, path: str, count: int, client_ip: str) -> list[int]:
    separator = "&" if "?" in path else "?"
    curl = shlex.join(
        [
            "curl", "-sS", "-Z", "--parallel-immediate", "--parallel-max", str(count),
            "-H", f"X-Forwarded-For: {client_ip}", "-o", "/dev/null", "-w", r"%{http_code}\n",
            f"http://nginx{path}{separator}n=[1-{count}]",
        ]
    )  # fmt: skip
    return [int(code) for code in stack.shell(stack.edge, curl).splitlines()]


def _wait_syslog_lines(stack: NginxLogs, expected: int, timeout_s: float = 5.0) -> list[str]:
    deadline = time.monotonic() + timeout_s
    while True:
        lines = stack.syslog_logs().splitlines()
        if len(lines) >= expected or time.monotonic() >= deadline:
            return lines
        time.sleep(0.05)


@pytest.fixture(scope="module")
def syslog_run(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SyslogRun]:
    stack = NginxLogs(tmp_path_factory.mktemp("nginx-syslog"), with_syslog=True)
    try:
        stack.start()
        stack.request(stack.other, f"{API}/aquecimento")

        # Casos que NÃO podem gerar pacote UDP: 200, 429 vindo da API e 413 do Nginx.
        ok_case = ErrorCase(API_ECHO, "198.51.100.10")
        api_429_case = ErrorCase(API_TOO_MANY, "198.51.100.20")
        too_large_case = ErrorCase(f"{API}/syslog-413", "198.51.100.30")
        ok_curl = _canary_curl(ok_case).replace(ERROR_CANARY_QUERY, SYSLOG_CANARY_QUERY)
        assert _last_status(stack, ok_curl) == HTTP_OK
        assert (
            _last_status(
                stack, _canary_curl(api_429_case).replace(ERROR_CANARY_QUERY, SYSLOG_CANARY_QUERY)
            )
            == HTTP_TOO_MANY_REQUESTS
        )
        large_curl = _canary_curl(
            too_large_case, "-X", "POST", "-H", "Expect: 100-continue", "--data-binary", "@-"
        ).replace(ERROR_CANARY_QUERY, SYSLOG_CANARY_QUERY)
        assert (
            _last_status(stack, f"head -c {LARGE_BODY_BYTES} /dev/zero | {large_curl}")
            == HTTP_PAYLOAD_TOO_LARGE
        )

        # Recusas 429 do próprio limit_req nas três zonas (api, readyz, auth).
        api_path = f"{API}/syslog-api"
        readyz_path = "/readyz"
        auth_path = "/auth/login/google"
        zones = (
            (api_path, 60, "203.0.113.91"),
            (readyz_path, 20, "203.0.113.92"),
            (auth_path, 15, "203.0.113.93"),
        )
        expected_counts: dict[str, int] = {}
        for path, count, client_ip in zones:
            statuses = _burst_statuses(
                stack, f"{path}?token={SYSLOG_CANARY_QUERY}", count, client_ip
            )
            refused = sum(status == HTTP_TOO_MANY_REQUESTS for status in statuses)
            assert refused > 0, f"esperava 429 do limit_req em {path}: {statuses}"
            expected_counts[path] = refused

        total_expected = sum(expected_counts.values())
        raw_lines = _wait_syslog_lines(stack, total_expected)
        canary_ips = (
            ok_case.client_ip,
            api_429_case.client_ip,
            too_large_case.client_ip,
            *(ip for _, _, ip in zones),
        )
        yield SyslogRun(raw_lines, expected_counts, canary_ips)
    finally:
        stack.stop()


def test_syslog_recebe_uma_linha_privacy_por_recusa_do_limit_req_e_zero_nos_demais(
    syslog_run: SyslogRun,
) -> None:
    parsed: list[dict[str, Any]] = []
    for line in syslog_run.raw_lines:
        match = SYSLOG_HEADER.match(line)
        assert match is not None, f"cabeçalho syslog inesperado: {line!r}"
        entry = json.loads(match.group(1))
        assert set(entry) == PRIVACY_FIELDS
        assert entry["status"] == HTTP_TOO_MANY_REQUESTS
        assert entry["upstream_status"] == ""
        assert entry["client"] == "203.0.113.0"
        parsed.append(entry)

    counts_by_path: dict[str, int] = {}
    for entry in parsed:
        counts_by_path[entry["path"]] = counts_by_path.get(entry["path"], 0) + 1

    assert counts_by_path == syslog_run.expected_counts
    assert len(parsed) == sum(syslog_run.expected_counts.values())


def test_syslog_nao_vaza_ip_completo_nem_query_string(syslog_run: SyslogRun) -> None:
    joined = "\n".join(syslog_run.raw_lines)
    assert SYSLOG_CANARY_QUERY not in joined
    for full_ip in syslog_run.canary_ips:
        assert full_ip not in joined


def test_nginx_sobe_e_serve_livez_sem_ouvinte_udp_e_sem_vazamento(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    no_listener_query = f"CANARY-{uuid.uuid4()}"
    no_listener_ip = "203.0.113.99"
    stack = NginxLogs(tmp_path_factory.mktemp("nginx-sem-collector"), with_syslog=False)
    try:
        stack.start()
        stack.request(stack.other, f"{API}/aquecimento")
        assert stack.fetch(stack.edge, "/livez", f"X-Forwarded-For: {no_listener_ip}").status == (
            HTTP_NO_CONTENT
        )
        statuses = _burst_statuses(
            stack, f"{API}/sem-collector?token={no_listener_query}", 60, no_listener_ip
        )
        assert HTTP_TOO_MANY_REQUESTS in statuses
        stdout, stderr = stack.logs()
        assert no_listener_ip not in stdout
        assert no_listener_ip not in stderr
        assert no_listener_query not in stdout
        assert no_listener_query not in stderr
    finally:
        stack.stop()
