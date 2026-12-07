"""Nginx do GoblinShift: serve o build da SPA e encaminha a API (docs/GoblinShiftPlan.md, 2.2,
3.6 e 3.8).

Os testes de contrato leem os arquivos; os de integração constroem `docker/web.Dockerfile` e
sobem a imagem numa rede de teste com a mesma faixa da rede `edge` da VPS (ADR 014): o Nginx no
IP reservado a ele (.4) e uma API falsa com o alias `api`, que devolve em JSON o que recebeu. Sem
Docker, os de integração são pulados. O IP real e o limite de `/auth`
(tests/test_nginx_auth_limit.py) e o HSTS (tests/test_nginx_hsts.py), que dependem de quem é a
borda, têm testes próprios.
"""

import gzip
import json
import re
import shutil
import subprocess
import textwrap
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

from goblinshift.entrypoints.api.security_headers import _COMMON_HEADERS
from tests.api.test_security_headers import PERMISSIONS_POLICY
from tests.test_nginx_logs import nginx_read_only_args

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "docker" / "web.Dockerfile"
IMAGE = "goblinshift-web:test"
# Mesma base, por digest, da imagem do executor: já está no host de quem roda a suíte.
PYTHON_IMAGE = (
    "python:3.14.10-slim-trixie"
    "@sha256:930e1abba7c4e8f96ed93e8012c35d174d7732752731bbd5e8e757d7ec6f3966"
)
EDGE_SUBNET = "172.31.0.0/24"
# Faixa dinâmica fora dos IPs fixos, como na rede edge (deploy/edge/compose.yaml).
EDGE_DYNAMIC_RANGE = "172.31.0.128/25"
NGINX_IP = "172.31.0.4"
# CHOWN (bit 0), KILL (5), SETGID (6), SETUID (7) e NET_BIND_SERVICE (10): o que sobra ao Nginx
# em compose.yaml depois do `cap_drop` (tests/test_container_hardening.py).
NGINX_CAPABILITY_MASK = (1 << 0) | (1 << 5) | (1 << 6) | (1 << 7) | (1 << 10)
# Sinal 0 do root a cada worker (usuário `nginx`, outro UID): só passa com KILL no container.
# O próprio `sh -c` tem "worker process" no cmdline e fica de fora, senão sem worker passaria.
SIGNAL_WORKERS_SCRIPT = (
    "found=0; for d in /proc/[0-9]*; do"
    ' [ "${d#/proc/}" = "$$" ] && continue;'
    ' grep -q "worker process" "$d/cmdline" 2>/dev/null || continue;'
    ' kill -0 "${d#/proc/}" || exit 1; found=1;'
    ' done; [ "$found" = 1 ]'
)
BUILD_TIMEOUT_SECONDS = 900
RUN_TIMEOUT_SECONDS = 60
READY_TIMEOUT_SECONDS = 30
READY_POLL_SECONDS = 0.2

SPA_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' blob:; "
    "img-src 'self' blob: data:; "
    "style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    "form-action 'self'; frame-src 'none'"
)
IMMUTABLE = "public, max-age=31536000, immutable"
SECURITY_TXT = ROOT / "web" / "public" / ".well-known" / "security.txt"
PUBLIC = ROOT / "web" / "public"
ROBOTS_TXT = ROOT / "web" / "public" / "robots.txt"
NGINX_TEMPLATE = ROOT / "docker" / "nginx" / "templates" / "default.conf.template"
GZIP = {"Accept-Encoding": "gzip"}
# Texto que comprime bem. Imagens, GLB, fontes e ZIP já vêm comprimidos: o gzip só gastaria CPU.
GZIP_TYPES = {
    "text/css",
    "application/javascript",
    "image/svg+xml",
    "application/manifest+json",
}


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text())


# Contrato nos arquivos ---------------------------------------------------------------------


SNIPPETS = ROOT / "docker" / "nginx" / "snippets"
ADD_HEADER = re.compile(r'^add_header (?P<nome>[\w-]+) "(?P<valor>[^"]*)" always;$', re.M)


def _snippet_header(snippet: str, nome: str) -> str:
    valores = [
        m["valor"]
        for m in ADD_HEADER.finditer((SNIPPETS / snippet).read_text(encoding="utf-8"))
        if m["nome"] == nome
    ]
    assert len(valores) == 1, (snippet, nome, valores)
    return valores[0]


def test_permissions_policy_e_a_mesma_nos_tres_lugares() -> None:
    api = dict(_COMMON_HEADERS)["permissions-policy"]

    assert {
        "spa-headers.conf": _snippet_header("spa-headers.conf", "Permissions-Policy"),
        "problem-headers.conf": _snippet_header("problem-headers.conf", "Permissions-Policy"),
        "api": api,
    } == dict.fromkeys(("spa-headers.conf", "problem-headers.conf", "api"), PERMISSIONS_POLICY)


def test_csp_da_spa_proibe_frame() -> None:
    csp = _snippet_header("spa-headers.conf", "Content-Security-Policy")

    assert "frame-src 'none'" in [d.strip() for d in csp.split(";")]
    assert csp == SPA_CSP


def test_estagio_node_do_build_e_fixado_por_digest() -> None:
    texto = DOCKERFILE.read_text()
    pattern = (
        r"^FROM --platform=\$BUILDPLATFORM "
        r"node:26\.\d+\.\d+-trixie-slim@sha256:[0-9a-f]{64} AS build$"
    )
    assert re.search(pattern, texto, re.MULTILINE)


def test_nginx_da_imagem_e_fixado_por_digest() -> None:
    texto = DOCKERFILE.read_text()
    assert re.search(r"^FROM nginx:1\.\d+\.\d+@sha256:[0-9a-f]{64}$", texto, re.MULTILINE)


def test_estagio_final_liga_o_pacote_ao_repositorio() -> None:
    # Sem o rótulo de origem, o pacote nasce no GHCR solto do repositório e sem o acesso do
    # Actions; ele só vale no estágio final, que é o que vira a imagem publicada.
    estagio_final = DOCKERFILE.read_text().rsplit("\nFROM ", 1)[1]
    assert re.search(
        r"^LABEL org\.opencontainers\.image\.source=https://github\.com/BipoXDXD/GoblinShift$",
        estagio_final,
        re.MULTILINE,
    )


def test_compose_constroi_o_nginx_com_a_spa_e_sem_montar_o_template() -> None:
    nginx = _yaml(ROOT / "compose.yaml")["services"]["nginx"]
    assert nginx["image"] == "ghcr.io/bipoxdxd/goblinshift-web:${GS_IMAGE_TAG:-dev}"
    assert nginx["build"] == {"context": ".", "dockerfile": "docker/web.Dockerfile"}
    # A configuração vem da imagem, junto do build que ela serve; montada do checkout, as duas
    # poderiam divergir.
    assert "volumes" not in nginx


def test_ci_valida_a_imagem_web_antes_do_contrato_de_deploy() -> None:
    jobs = _yaml(ROOT / ".github" / "workflows" / "ci.yml")["jobs"]
    job = jobs["web-image"]
    build = next(
        step for step in job["steps"] if step.get("uses", "").startswith("docker/build-push")
    )
    assert build["with"]["file"] == "docker/web.Dockerfile"
    assert build["with"]["outputs"].startswith("type=oci,")
    assert "push" not in build["with"]
    assert "web-image" in jobs["tag-main"]["needs"]
    assert "web-image" in jobs["vps-smoke"]["needs"]


def test_gzip_so_para_tipos_de_texto() -> None:
    # O text/html o Nginx sempre comprime com o gzip ligado; os demais são só estes.
    match = re.search(r"^\s*gzip_types\s+([^;]+);", NGINX_TEMPLATE.read_text(), re.MULTILINE)
    assert match
    assert set(match.group(1).split()) == GZIP_TYPES


def test_robots_txt_fecha_backend_e_documentacao() -> None:
    lines = ROBOTS_TXT.read_text().splitlines()

    assert "User-agent: *" in lines
    assert {"Disallow: /api/", "Disallow: /auth/", "Disallow: /docs"} <= set(lines)


# Integração com a imagem -------------------------------------------------------------------

FAKE_API = textwrap.dedent(
    """
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Echo(BaseHTTPRequestHandler):
        def _answer(self):
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            body = json.dumps({
                "served_by": "api",
                "method": self.command,
                "path": self.path,
                "x_forwarded_for": self.headers.get("X-Forwarded-For"),
                "x_forwarded_proto": self.headers.get("X-Forwarded-Proto"),
                "body_bytes": length,
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = do_DELETE = _answer

        def log_message(self, *args):
            pass

    ThreadingHTTPServer(("0.0.0.0", 8000), Echo).serve_forever()
    """
)


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(
        ["docker", "info", "--format", "{{.ServerVersion}}"],  # noqa: S607
        capture_output=True,
        check=False,
        timeout=RUN_TIMEOUT_SECONDS,
    )
    return probe.returncode == 0


def docker(*args: str, timeout: int = RUN_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - argumentos montados pelo teste, sem shell
        ["docker", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def docker_ok(*args: str, timeout: int = RUN_TIMEOUT_SECONDS) -> str:
    result = docker(*args, timeout=timeout)
    assert result.returncode == 0, result.stderr
    return result.stdout


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


@dataclass(frozen=True)
class Stack:
    base_url: str
    nginx_container: str

    def get(
        self,
        path: str,
        *,
        method: str = "GET",
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        request = urllib.request.Request(  # noqa: S310
            self.base_url + path, data=data, method=method, headers=headers or {}
        )
        return _send(urllib.request.build_opener(), request)

    def get_without_following(self, path: str) -> Response:
        """O GET sem seguir redirect: a resposta é o próprio 3xx do Nginx."""
        request = urllib.request.Request(self.base_url + path)  # noqa: S310
        return _send(urllib.request.build_opener(_NoRedirect), request)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _send(opener: urllib.request.OpenerDirector, request: urllib.request.Request) -> Response:
    try:
        with opener.open(request, timeout=RUN_TIMEOUT_SECONDS) as response:
            return Response(response.status, _lower(response.headers), response.read())
    except urllib.error.HTTPError as error:
        with error:
            return Response(error.code, _lower(error.headers), error.read())


def _lower(headers: Any) -> dict[str, str]:
    return {name.lower(): value for name, value in headers.items()}


pytestmark_integration = [
    pytest.mark.nginx_image,
    pytest.mark.skipif(not _docker_available(), reason="precisa de Docker"),
]


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    docker_ok(
        "build", "--quiet", "--file", str(DOCKERFILE), "--tag", IMAGE, str(ROOT),
        timeout=BUILD_TIMEOUT_SECONDS,
    )  # fmt: skip
    suffix = uuid.uuid4().hex[:8]
    network = f"gs-nginx-test-{suffix}"
    names = [f"gs-nginx-test-{role}-{suffix}" for role in ("api", "nginx")]
    api, nginx = names
    docker_ok("network", "create", "--subnet", EDGE_SUBNET, "--ip-range", EDGE_DYNAMIC_RANGE,
              network)  # fmt: skip
    try:
        common = ["run", "--detach", "--name"]
        docker_ok(*common, api, "--network", network, "--network-alias", "api",
                  PYTHON_IMAGE, "python", "-c", FAKE_API)  # fmt: skip
        docker_ok(*common, nginx, "--network", network, "--ip", NGINX_IP,
                  "--publish", "127.0.0.1::80", *_compose_privileges("nginx"),
                  *nginx_read_only_args(), IMAGE)  # fmt: skip
        port = docker_ok("port", nginx, "80/tcp").splitlines()[0].rsplit(":", 1)[1]
        current = Stack(f"http://127.0.0.1:{port}", nginx)
        _wait_until_ready(current)
        yield current
    finally:
        docker("rm", "--force", *names)
        docker("network", "rm", network)


def _compose_privileges(service: str) -> list[str]:
    """`cap_drop` e `security_opt` do serviço em compose.yaml, como opções do `docker run`.

    Os testes de integração sobem a imagem com as mesmas restrições da produção (issue #366): se
    o Nginx precisar de uma capability que o Compose larga, ele não fica pronto aqui.
    """
    config = _yaml(ROOT / "compose.yaml")["services"][service]
    drops = [f"--cap-drop={cap}" for cap in config.get("cap_drop", [])]
    return drops + [f"--security-opt={option}" for option in config.get("security_opt", [])]


def _wait_until_ready(stack: Stack) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            if stack.get("/readyz").status == 200:
                return
        except OSError:
            pass
        time.sleep(READY_POLL_SECONDS)
    pytest.fail("o Nginx e a API falsa não ficaram prontos")


def _built_asset(stack: Stack, extension: str) -> str:
    """Um arquivo do build com a extensão, inclusive os que só os chunks JS referenciam."""
    listing = docker_ok("exec", stack.nginx_container, "ls", "/usr/share/nginx/html/assets")
    names = sorted(name for name in listing.split() if name.endswith(f".{extension}"))
    assert names, listing
    return f"/assets/{names[0]}"


def _first_asset(stack: Stack, extension: str) -> str:
    index = stack.get("/").body.decode()
    match = re.search(rf'"(/assets/[^"]+\.{extension})"', index)
    assert match, index
    return match.group(1)


def _assert_spa_security_headers(response: Response) -> None:
    assert response.headers["content-security-policy"] == SPA_CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert response.headers["permissions-policy"] == PERMISSIONS_POLICY


class TestSpa:
    pytestmark = pytestmark_integration

    def test_nginx_sobe_so_com_as_capabilities_do_compose(self, stack: Stack) -> None:
        # Conjunto limite de CHOWN (0), KILL (5), SETGID (6), SETUID (7) e NET_BIND_SERVICE (10), e
        # no-new-privileges ligado: as restrições do Compose chegaram ao container que serve.
        status = docker_ok("exec", stack.nginx_container, "cat", "/proc/1/status")
        fields = dict(line.split(":\t", 1) for line in status.splitlines() if ":\t" in line)

        assert int(fields["CapBnd"], 16) == NGINX_CAPABILITY_MASK
        assert fields["NoNewPrivs"].strip() == "1"

    def test_mestre_root_consegue_sinalizar_os_workers(self, stack: Stack) -> None:
        # Sem KILL, o SIGKILL do mestre ao worker que não sai depois do TERM falha com EPERM e o
        # mestre fica preso até o Docker matar o container.
        docker_ok("exec", stack.nginx_container, "sh", "-c", SIGNAL_WORKERS_SCRIPT)

    def test_raiz_serve_o_index_sem_cache_e_com_os_cabecalhos_de_seguranca(
        self, stack: Stack
    ) -> None:
        response = stack.get("/")

        assert response.status == 200
        assert response.headers["content-type"].startswith("text/html")
        assert b'<div id="root"></div>' in response.body
        assert response.headers["cache-control"] == "no-cache"
        _assert_spa_security_headers(response)

    @pytest.mark.parametrize("path", ["/qualquer-rota", "/runs/0192f1c2-aaaa/resultado", "/x?y=1"])
    def test_rota_da_spa_cai_no_index(self, stack: Stack, path: str) -> None:
        response = stack.get(path)

        assert response.status == 200
        assert response.body == stack.get("/").body
        assert response.headers["cache-control"] == "no-cache"
        _assert_spa_security_headers(response)

    @pytest.mark.parametrize(
        ("path", "location"),
        [
            ("/termos/", "/termos"),
            ("/runs/0192f1c2-aaaa/resultado/", "/runs/0192f1c2-aaaa/resultado"),
            ("/entrar/?next=/runs&x=1", "/entrar?next=/runs&x=1"),
        ],
    )
    def test_rota_da_spa_com_barra_final_redireciona_para_a_forma_canonica(
        self, stack: Stack, path: str, location: str
    ) -> None:
        response = stack.get_without_following(path)

        assert response.status == 301
        # Relativo: atrás da borda o esquema do Nginx é http, e um absoluto desceria de https.
        assert response.headers["location"] == location
        _assert_spa_security_headers(response)

    @pytest.mark.parametrize("path", ["//exemplo.com/", "/%2Fexemplo.com/"])
    def test_barra_final_com_barras_duplicadas_redireciona_na_mesma_origem(
        self, stack: Stack, path: str
    ) -> None:
        # O Nginx junta as barras antes da location: o Location nunca vira `//exemplo.com`, que o
        # navegador leria como outro host.
        response = stack.get_without_following(path)

        assert response.status == 301
        assert response.headers["location"] == "/exemplo.com"

    @pytest.mark.parametrize("path", ["/%5Cexemplo.com/", "/a%0D%0ASet-Cookie:x=1/"])
    def test_barra_final_com_caminho_fora_das_rotas_nao_redireciona(
        self, stack: Stack, path: str
    ) -> None:
        # Decodificado, o caminho viraria `/\exemplo.com` (outro host para o navegador) ou levaria
        # CR LF ao Location. Fica como antes: o index.html.
        response = stack.get_without_following(path)

        assert response.status == 200
        assert "location" not in response.headers
        assert response.body == stack.get("/").body

    @pytest.mark.parametrize("extension", ["js", "css"])
    def test_asset_com_hash_tem_cache_imutavel(self, stack: Stack, extension: str) -> None:
        response = stack.get(_first_asset(stack, extension))

        assert response.status == 200
        assert response.headers["cache-control"] == IMMUTABLE
        assert b"<!doctype html>" not in response.body.lower()
        _assert_spa_security_headers(response)

    def test_asset_inexistente_e_404_e_nao_o_index(self, stack: Stack) -> None:
        response = stack.get("/assets/nao-existe-0000.js")

        assert response.status == 404
        assert b'<div id="root">' not in response.body
        assert response.headers["x-content-type-options"] == "nosniff"
        # Cache longo só em 2xx/304: um 404 imutável ficaria preso no navegador e nos proxies.
        assert "immutable" not in response.headers.get("cache-control", "")

    def test_servidor_nao_anuncia_a_versao(self, stack: Stack) -> None:
        assert stack.get("/").headers["server"] == "nginx"

    def test_post_na_spa_nao_chega_a_api(self, stack: Stack) -> None:
        response = stack.get("/qualquer-rota", method="POST", data=b"{}")

        assert response.status == 405


class TestCompressao:
    pytestmark = pytestmark_integration

    @pytest.mark.parametrize("extension", ["js", "css"])
    def test_asset_de_texto_sai_comprimido(self, stack: Stack, extension: str) -> None:
        response = stack.get(_first_asset(stack, extension), headers=GZIP)

        assert response.status == 200
        assert response.headers["content-encoding"] == "gzip"
        assert response.headers["vary"] == "Accept-Encoding"
        assert response.headers["cache-control"] == IMMUTABLE

    @pytest.mark.parametrize("path", ["/favicon.svg", "/manifest.webmanifest"])
    def test_svg_e_manifest_saem_comprimidos(self, stack: Stack, path: str) -> None:
        response = stack.get(path, headers=GZIP)

        assert response.status == 200
        assert response.headers["content-encoding"] == "gzip"
        assert gzip.decompress(response.body) == stack.get(path).body

    @pytest.mark.parametrize("path", ["/og-image.jpg", "/icon-192.png"])
    def test_imagem_da_marca_sai_como_esta(self, stack: Stack, path: str) -> None:
        assert "content-encoding" not in stack.get(path, headers=GZIP).headers

    def test_index_sai_comprimido(self, stack: Stack) -> None:
        response = stack.get("/", headers=GZIP)

        assert response.headers["content-encoding"] == "gzip"
        assert gzip.decompress(response.body) == stack.get("/").body

    def test_asset_sai_comprimido_atras_da_borda(self, stack: Stack) -> None:
        # A borda acrescenta Via ao pedido: sem gzip_proxied, nada atrás dela seria comprimido.
        response = stack.get(_first_asset(stack, "js"), headers={**GZIP, "Via": "1.1 Caddy"})

        assert response.headers["content-encoding"] == "gzip"

    def test_json_da_api_sai_sem_compressao(self, stack: Stack) -> None:
        # BREACH: segredo e texto do cliente na mesma resposta comprimida vazam por tamanho.
        response = stack.get("/api/v1/runs?limit=5", headers={**GZIP, "Via": "1.1 Caddy"})

        assert "content-encoding" not in response.headers
        assert json.loads(response.body)["served_by"] == "api"

    @pytest.mark.parametrize("extension", ["glb", "avif", "webp", "woff2"])
    def test_binario_ja_comprimido_sai_como_esta(self, stack: Stack, extension: str) -> None:
        response = stack.get(_built_asset(stack, extension), headers=GZIP)

        assert response.status == 200
        assert "content-encoding" not in response.headers

    def test_sem_accept_encoding_sai_sem_compressao(self, stack: Stack) -> None:
        response = stack.get(_first_asset(stack, "js"))

        assert "content-encoding" not in response.headers

    def test_glb_sai_com_o_tipo_do_gltf_binario(self, stack: Stack) -> None:
        response = stack.get(_built_asset(stack, "glb"))

        assert response.headers["content-type"] == "model/gltf-binary"
        assert response.body[:4] == b"glTF"


class TestRobots:
    pytestmark = pytestmark_integration

    def test_robots_txt_sai_como_texto_e_nao_como_o_index(self, stack: Stack) -> None:
        response = stack.get("/robots.txt")

        assert response.status == 200
        assert response.headers["content-type"] == "text/plain; charset=utf-8"
        assert response.body == ROBOTS_TXT.read_bytes()
        assert response.headers["cache-control"] == "no-cache"
        _assert_spa_security_headers(response)

    @pytest.mark.parametrize("path", ["/sitemap.xml", "/ads.txt", "/feed.xml"])
    def test_txt_ou_xml_inexistente_e_404_e_nao_o_index(self, stack: Stack, path: str) -> None:
        response = stack.get(path)

        assert response.status == 404
        assert b'<div id="root">' not in response.body


class TestSecurityTxt:
    pytestmark = pytestmark_integration

    def test_security_txt_sai_como_texto_e_nao_como_o_index(self, stack: Stack) -> None:
        response = stack.get("/.well-known/security.txt")

        assert response.status == 200
        assert response.headers["content-type"] == "text/plain; charset=utf-8"
        assert response.body == SECURITY_TXT.read_bytes()
        assert response.headers["cache-control"] == "no-cache"
        _assert_spa_security_headers(response)

    def test_outro_arquivo_em_well_known_e_404_e_nao_o_index(self, stack: Stack) -> None:
        response = stack.get("/.well-known/nao-existe.txt")

        assert response.status == 404
        assert b'<div id="root">' not in response.body


class TestMarca:
    """Ícones, manifest e imagem de compartilhamento: nome fixo, fora do fallback da SPA."""

    pytestmark = pytestmark_integration

    @pytest.mark.parametrize(
        ("path", "content_type"),
        [
            ("/favicon.svg", "image/svg+xml"),
            ("/favicon.ico", "image/x-icon"),
            ("/apple-touch-icon.png", "image/png"),
            ("/icon-192.png", "image/png"),
            ("/icon-512.png", "image/png"),
            ("/og-image.jpg", "image/jpeg"),
            # O mime.types da imagem não conhece .webmanifest: sem a location própria sairia
            # application/octet-stream.
            ("/manifest.webmanifest", "application/manifest+json"),
        ],
    )
    def test_arquivo_da_marca_sai_com_o_tipo_certo_e_nao_como_o_index(
        self, stack: Stack, path: str, content_type: str
    ) -> None:
        response = stack.get(path)

        assert response.status == 200
        assert response.headers["content-type"] == content_type
        assert response.body == (PUBLIC / path.removeprefix("/")).read_bytes()
        # Nome fixo, sem hash: um deploy novo vale na próxima visita.
        assert response.headers["cache-control"] == "no-cache"
        _assert_spa_security_headers(response)

    @pytest.mark.parametrize(
        "path",
        [
            # O iOS pede estes por conta própria, mesmo com o <link rel="apple-touch-icon">.
            "/apple-touch-icon-precomposed.png",
            "/apple-touch-icon-120x120.png",
            "/icon-1024.png",
            "/favicon.png",
        ],
    )
    def test_icone_inexistente_e_404_e_nao_o_index(self, stack: Stack, path: str) -> None:
        response = stack.get(path)

        assert response.status == 404
        assert b'<div id="root">' not in response.body


class TestApi:
    pytestmark = pytestmark_integration

    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/runs?limit=5",
            "/api/v1/runs/",
            "/api/v1/rota-que-nao-existe",
            "/auth/login/google",
            "/auth/login/google/",
            "/docs",
            "/docs/assets/swagger-init.js",
            "/openapi.json",
            "/livez",
            "/readyz",
        ],
    )
    def test_rotas_do_backend_vao_para_a_api(self, stack: Stack, path: str) -> None:
        response = stack.get(path)

        assert response.status == 200
        assert response.json()["served_by"] == "api"
        assert response.json()["path"] == path

    def test_resposta_da_api_nao_recebe_a_csp_da_spa(self, stack: Stack) -> None:
        # A API define a própria CSP (downloads com sandbox; a /docs tem a sua).
        response = stack.get("/api/v1/me")

        assert "content-security-policy" not in response.headers

    def test_upload_de_conteudo_aceita_corpo_grande(self, stack: Stack) -> None:
        body = b"x" * 1_000_000
        response = stack.get("/api/v1/uploads/abc/content", method="PUT", data=body)

        assert response.status == 200
        assert response.json()["body_bytes"] == len(body)

    def test_comando_json_acima_do_teto_e_413(self, stack: Stack) -> None:
        response = stack.get("/api/v1/runs", method="POST", data=b"x" * 100_000)

        assert response.status == 413
