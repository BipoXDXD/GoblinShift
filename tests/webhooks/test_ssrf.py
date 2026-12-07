"""Testes da política anti-SSRF, validação de URL e IP pinning com TLS SNI."""

import contextlib
import datetime as dt
import ipaddress
import socket
import ssl
import threading
from pathlib import Path

import httpx2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from goblinshift.webhooks.ssrf import (
    MAX_RESPONSE_BYTES,
    SsrfBlockedError,
    WebhookDeliveryResponse,
    WebhookUrlError,
    _post_pinned_ip,
    is_public_ip,
    resolve_and_validate_ips,
    send_pinned_webhook,
    validate_webhook_url,
)


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        ("https://hooks.example.com/events", "https://hooks.example.com/events"),
        ("HTTPS://Hooks.Example.COM:443/v1/hook?x=1", "https://hooks.example.com/v1/hook?x=1"),
        ("https://a.co/h", "https://a.co/h"),
        ("https://sub.domain.example.org/", "https://sub.domain.example.org/"),
        ("https://bücher.example/hook", "https://xn--bcher-kva.example/hook"),
    ],
)
def test_validate_webhook_url_aceitas(raw_url: str, expected: str) -> None:
    assert validate_webhook_url(raw_url) == expected


@pytest.mark.parametrize(
    "raw_url",
    [
        "",
        "https://",
        "https://a",
        "http://hooks.example.com/events",
        "ftp://hooks.example.com/events",
        "https://hooks.example.com:8443/events",
        "https://hooks.example.com:80/events",
        "https://hooks.example.com:/events",
        "https://user:pass@hooks.example.com/events",
        "https://user@hooks.example.com/events",
        "https://@hooks.example.com/events",
        "https://hooks.example.com/events#frag",
        "https://hooks.example.com/events#",
        "https://127.0.0.1/events",
        "https://8.8.8.8/events",
        "https://169.254.169.254/latest/meta-data",
        "https://127.1/events",
        "https://0177.0.0.1/events",
        "https://2130706433/events",
        "https://[::1]/events",
        "https://[::ffff:127.0.0.1]/events",
        "https://localhost/events",
        "https://api.localhost/events",
        "https://api.localhost./events",
        "https://service.local/events",
        "https://metadata.google.internal/events",
        "https://host.arpa/events",
        "https://printer.localdomain/events",
        "https://intranet/events",
        "https://hooks.example.com/events with space",
        "https://hooks.example.com/\n",
        "https://hooks.example.com/" + ("a" * 500),
        "https://１２７.０.０.１/hook",  # noqa: RUF001 - literal fullwidth testado contra bypass IDNA
        "https://127。0。0。1/hook",
        "https://127。0。0。1。/hook",
        "https://８.８.８.８/hook",  # noqa: RUF001 - literal fullwidth testado contra bypass IDNA
        "https://example.com\\path/hook",
        "https://evil.com%40example.com/hook",
        "https://-bad.example.com/hook",
        "https://bad-.example.com/hook",
    ],
)
def test_validate_webhook_url_recusadas(raw_url: str) -> None:
    with pytest.raises(WebhookUrlError):
        validate_webhook_url(raw_url)


@pytest.mark.parametrize(
    "ip_str",
    [
        "8.8.8.8",
        "1.1.1.1",
        "93.184.216.34",
        "2606:2800:220:1:248:1893:25c8:1946",
        "::ffff:93.184.216.34",
    ],
)
def test_is_public_ip_aceita_ips_publicos_globais(ip_str: str) -> None:
    assert is_public_ip(ip_str) is True


@pytest.mark.parametrize(
    "ip_str",
    [
        "not-an-ip",
        "0.0.0.0",  # noqa: S104 - IP não especificado testado como bloqueado pela política SSRF
        "10.0.0.1",
        "10.255.255.254",
        "100.64.0.1",  # CGNAT
        "100.127.255.254",  # CGNAT
        "127.0.0.1",
        "127.0.0.2",
        "169.254.169.254",  # Cloud metadata
        "172.16.0.1",
        "172.30.0.2",  # Docker internal network
        "172.31.0.4",  # Edge network
        "192.0.0.1",
        "192.0.2.1",  # TEST-NET-1
        "192.168.1.1",
        "198.18.0.1",  # Benchmarking
        "198.19.255.254",  # Benchmarking
        "198.51.100.1",  # TEST-NET-2
        "203.0.113.1",  # TEST-NET-3
        "224.0.0.1",  # Multicast
        "240.0.0.1",  # Reserved
        "255.255.255.255",
        "::",
        "::1",
        "fc00::1",  # ULA
        "fd12:3456:789a::1",  # ULA
        "fe80::1",  # Link-local
        "fe80::1%eth0",  # Link-local with zone
        "ff02::1",  # Multicast
        "2001:db8::1",  # Documentation
        "64:ff9b::127.0.0.1",  # NAT64
        "2002:7f00:0001::1",  # 6to4 wrapping 127.0.0.1
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:169.254.169.254",  # IPv4-mapped metadata
        "::ffff:100.64.0.1",  # IPv4-mapped CGNAT
        "::ffff:10.0.0.1",  # IPv4-mapped private
        "::ffff:172.30.0.10",  # IPv4-mapped internal
    ],
)
def test_is_public_ip_bloqueia_nao_publicos(ip_str: str) -> None:
    assert is_public_ip(ip_str) is False


def _addrinfo(ip: str, port: int = 443) -> tuple[object, ...]:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr: tuple[object, ...] = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)


def test_resolve_and_validate_ips_normaliza_e_rejeita_mistura_com_privado() -> None:
    def good_resolver(host: str, port: int, *_args: object) -> list[tuple[object, ...]]:
        return [_addrinfo("::ffff:93.184.216.34", port), _addrinfo("93.184.216.34", port)]

    assert resolve_and_validate_ips("hooks.example.com", resolver=good_resolver) == (
        "93.184.216.34",
    )

    def mixed_resolver(host: str, port: int, *_args: object) -> list[tuple[object, ...]]:
        return [_addrinfo("93.184.216.34", port), _addrinfo("127.0.0.1", port)]

    with pytest.raises(SsrfBlockedError):
        resolve_and_validate_ips("hooks.example.com", resolver=mixed_resolver)

    def empty_resolver(*_args: object) -> list[tuple[object, ...]]:
        return []

    with pytest.raises(SsrfBlockedError):
        resolve_and_validate_ips("hooks.example.com", resolver=empty_resolver)

    def failing_resolver(*_args: object) -> list[tuple[object, ...]]:
        raise socket.gaierror("nxdomain")

    with pytest.raises(SsrfBlockedError):
        resolve_and_validate_ips("hooks.example.com", resolver=failing_resolver)


def test_send_pinned_webhook_mock_ip_pinning_sni_redirect_e_teto_corpo() -> None:
    captured: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        if request.url.path == "/redirect":
            return httpx2.Response(302, headers={"Location": "https://127.0.0.1/secret"})
        if request.url.path == "/huge":
            return httpx2.Response(200, content=b"x" * (MAX_RESPONSE_BYTES * 4))
        return httpx2.Response(204)

    transport = httpx2.MockTransport(handler)
    resolver = lambda *_args: [_addrinfo("93.184.216.34")]  # noqa: E731

    ok = send_pinned_webhook(
        "https://hooks.example.com/ok?v=1",
        b'{"hello":"world"}',
        {"Host": "evil.override", "Accept-Encoding": "gzip", "X-Test": "1"},
        resolver=resolver,
        transport=transport,
    )
    assert ok.status_code == 204
    assert ok.error_code is None
    assert len(captured) == 1
    req = captured[0]
    assert req.url.host == "93.184.216.34"
    assert req.url.raw_path == b"/ok?v=1"
    assert req.headers["Host"] == "hooks.example.com"
    assert req.headers["Accept-Encoding"] == "identity"
    assert req.headers["X-Test"] == "1"
    assert req.extensions["sni_hostname"] == "hooks.example.com"

    redir = send_pinned_webhook(
        "https://hooks.example.com/redirect",
        b"{}",
        {},
        resolver=resolver,
        transport=transport,
    )
    assert redir.status_code == 302
    assert redir.error_code == "redirect_blocked"
    assert len(captured) == 2

    huge = send_pinned_webhook(
        "https://hooks.example.com/huge",
        b"{}",
        {},
        resolver=resolver,
        transport=transport,
    )
    assert huge.status_code == 200
    assert huge.error_code is None

    # DNS rebinding para loopback nunca alcança o transporte HTTP.
    rebind_calls = 0

    def rebind_handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal rebind_calls
        rebind_calls += 1
        return httpx2.Response(200)

    with pytest.raises(SsrfBlockedError):
        send_pinned_webhook(
            "https://rebind.example.com/hook",
            b"{}",
            {},
            resolver=lambda *_args: [_addrinfo("::ffff:169.254.169.254")],
            transport=httpx2.MockTransport(rebind_handler),
        )
    assert rebind_calls == 0


def _write_test_cert(tmp_path: Path, hostname: str) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(hostname)]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def _read_http_request(tls_conn: ssl.SSLSocket) -> bytes:
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = tls_conn.recv(8192)
        if not chunk:
            return bytes(buf)
        buf.extend(chunk)
    header_end = buf.index(b"\r\n\r\n") + 4
    content_length = 0
    for line in bytes(buf[:header_end]).split(b"\r\n"):
        if line.lower().startswith(b"content-length:"):
            content_length = int(line.split(b":", 1)[1].strip())
            break
    while len(buf) < header_end + content_length:
        chunk = tls_conn.recv(8192)
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def test_post_pinned_ip_tls_real_preserva_sni_host_redirect_e_teto(tmp_path: Path) -> None:
    hostname = "hooks.example.test"
    cert_path, key_path = _write_test_cert(tmp_path, hostname)

    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    seen_sni: list[str | None] = []
    seen_requests: list[bytes] = []

    def on_sni(_sock: ssl.SSLObject, server_name: str, _ctx: ssl.SSLContext) -> None:
        seen_sni.append(server_name)

    server_ctx.sni_callback = on_sni

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    port = listener.getsockname()[1]

    stop = threading.Event()

    def serve() -> None:
        listener.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn, server_ctx.wrap_socket(conn, server_side=True) as tls_conn:
                raw = _read_http_request(tls_conn)
                seen_requests.append(raw)
                if b"POST /redirect " in raw:
                    tls_conn.sendall(
                        b"HTTP/1.1 302 Found\r\n"
                        b"Location: https://127.0.0.1/metadata\r\n"
                        b"Content-Length: 0\r\n"
                        b"Connection: close\r\n\r\n"
                    )
                else:
                    body = b"A" * (MAX_RESPONSE_BYTES * 4)
                    headers = (
                        f"HTTP/1.1 200 OK\r\n"
                        f"Content-Length: {len(body)}\r\n"
                        f"Connection: close\r\n\r\n"
                    ).encode("ascii")
                    tls_conn.sendall(headers + body)
                with contextlib.suppress(OSError):
                    tls_conn.shutdown(socket.SHUT_WR)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        client_ctx = ssl.create_default_context(cafile=str(cert_path))
        assert client_ctx.check_hostname is True

        resp: WebhookDeliveryResponse = _post_pinned_ip(
            pinned_ip="127.0.0.1",
            port=port,
            host=hostname,
            path="/hook",
            query="a=1",
            body=b'{"ok":true}',
            headers={"X-GoblinShift-Event": "run.succeeded"},
            verify=client_ctx,
        )
        assert resp.status_code == 200
        assert resp.error_code is None

        redir = _post_pinned_ip(
            pinned_ip="127.0.0.1",
            port=port,
            host=hostname,
            path="/redirect",
            query="",
            body=b"{}",
            headers={},
            verify=client_ctx,
        )
        assert redir.status_code == 302
        assert redir.error_code == "redirect_blocked"
    finally:
        stop.set()
        listener.close()
        thread.join(timeout=5)

    assert seen_sni == [hostname, hostname]
    assert len(seen_requests) == 2
    assert f"Host: {hostname}\r\n".encode("ascii") in seen_requests[0]
    assert b"Accept-Encoding: identity\r\n" in seen_requests[0]
    assert ipaddress.ip_address("127.0.0.1").is_loopback
