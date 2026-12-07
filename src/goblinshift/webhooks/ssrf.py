"""Política anti-SSRF e entrega HTTPS com IP pinning e preservação de SNI (ADR 076)."""

import ipaddress
import re
import socket
import ssl
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx2

MIN_WEBHOOK_URL_LEN = 10
MAX_WEBHOOK_URL_LEN = 512
MAX_RESPONSE_BYTES = 4096
DEFAULT_CONNECT_TIMEOUT_S = 3.0
DEFAULT_TOTAL_TIMEOUT_S = 10.0

_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".arpa",
    ".localdomain",
)
_LDH_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

# Faixas não públicas que precisam ficar bloqueadas mesmo se alguma flag da stdlib variar.
_BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT (RFC 6598)
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local / cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),  # TEST-NET-1
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),  # Benchmarking (RFC 2544)
    ipaddress.ip_network("198.51.100.0/24"),  # TEST-NET-2
    ipaddress.ip_network("203.0.113.0/24"),  # TEST-NET-3
    ipaddress.ip_network("224.0.0.0/4"),  # Multicast
    ipaddress.ip_network("240.0.0.0/4"),  # Reserved / broadcast
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64 well-known
    ipaddress.ip_network("64:ff9b:1::/48"),  # NAT64 local-use
    ipaddress.ip_network("100::/64"),  # Discard-only
    ipaddress.ip_network("2001:2::/48"),  # Benchmarking IPv6
    ipaddress.ip_network("2001:db8::/32"),  # Documentation
    ipaddress.ip_network("fc00::/7"),  # ULA
    ipaddress.ip_network("fe80::/10"),  # Link-local
    ipaddress.ip_network("ff00::/8"),  # Multicast
)

type AddrInfoResolver = Callable[..., Sequence[tuple[Any, ...]]]


class WebhookUrlError(ValueError):
    """URL de webhook fora do contrato de segurança (scheme, porta, formato ou host proibido)."""


class SsrfBlockedError(Exception):
    """Resolução DNS ou endereço IP bloqueado pela política anti-SSRF."""


@dataclass(frozen=True)
class WebhookDeliveryResponse:
    """Resumo descartável da resposta HTTP de uma entrega de webhook."""

    status_code: int
    latency_ms: int
    error_code: str | None = None


def _is_ip_literal(host: str) -> bool:
    candidate = host.strip("[]")
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        pass
    else:
        return True
    # Bloqueia formas legadas aceitas por `inet_aton` (ex.: `127.1`, octal `0177.0.0.1`, hex).
    try:
        socket.inet_aton(candidate)
    except OSError:
        return False
    return True


def validate_webhook_url(raw_url: str) -> str:
    """Valida e normaliza a URL de webhook segundo a política estrita da ADR 076."""
    if not isinstance(raw_url, str):
        raise WebhookUrlError("invalid_webhook_url")
    if len(raw_url) < MIN_WEBHOOK_URL_LEN or len(raw_url) > MAX_WEBHOOK_URL_LEN:
        raise WebhookUrlError("invalid_webhook_url_length")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in raw_url):
        raise WebhookUrlError("invalid_webhook_url_chars")
    if "#" in raw_url:
        raise WebhookUrlError("webhook_url_fragment_forbidden")

    try:
        parts = urlsplit(raw_url)
        port = parts.port
    except ValueError as error:
        raise WebhookUrlError("invalid_webhook_url") from error

    if parts.scheme.lower() != "https":
        raise WebhookUrlError("webhook_url_https_required")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise WebhookUrlError("webhook_url_userinfo_forbidden")
    if parts.fragment:
        raise WebhookUrlError("webhook_url_fragment_forbidden")
    if port is not None and port != 443:
        raise WebhookUrlError("webhook_url_port_443_required")

    raw_host = parts.hostname
    if not raw_host:
        raise WebhookUrlError("invalid_webhook_url_host")
    if port is None and ":" in parts.netloc and "[" not in parts.netloc:
        # Rejeita porta vazia como `https://host:/path`.
        raise WebhookUrlError("invalid_webhook_url_port")

    stripped_host = raw_host.rstrip(".").lower()
    if not stripped_host:
        raise WebhookUrlError("invalid_webhook_url_host")

    try:
        ascii_host = stripped_host.encode("idna").decode("ascii").rstrip(".").lower()
    except UnicodeError as error:
        raise WebhookUrlError("invalid_webhook_url_host") from error

    if not ascii_host or _is_ip_literal(ascii_host):
        raise WebhookUrlError("webhook_url_ip_literal_forbidden")

    if ascii_host == "localhost" or ascii_host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise WebhookUrlError("webhook_url_internal_host_forbidden")

    labels = ascii_host.split(".")
    if len(labels) < 2 or any(not label for label in labels):
        raise WebhookUrlError("webhook_url_public_domain_required")
    if any(not _LDH_LABEL_RE.fullmatch(label) for label in labels):
        raise WebhookUrlError("invalid_webhook_url_host")

    normalized = urlunsplit(("https", ascii_host, parts.path, parts.query, ""))
    if len(normalized) < MIN_WEBHOOK_URL_LEN or len(normalized) > MAX_WEBHOOK_URL_LEN:
        raise WebhookUrlError("invalid_webhook_url_length")
    return normalized


def _normalize_ip(ip_str: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.scope_id is not None:
            return None
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
    return ip


def is_public_ip(ip_str: str) -> bool:
    """Verdadeiro só se o IP (após desempacotar IPv4-mapped IPv6) for estritamente público."""
    ip = _normalize_ip(ip_str)
    if ip is None:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.sixtofour is not None and not is_public_ip(str(ip.sixtofour)):
            return False
        if ip.teredo is not None and (
            not is_public_ip(str(ip.teredo[0])) or not is_public_ip(str(ip.teredo[1]))
        ):
            return False
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return not any(ip in network for network in _BLOCKED_NETWORKS)


def resolve_and_validate_ips(
    host: str,
    port: int = 443,
    resolver: AddrInfoResolver = socket.getaddrinfo,
) -> tuple[str, ...]:
    """Resolve DNS e rejeita se vazio ou se qualquer IP retornado não for público global."""
    try:
        records = resolver(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except OSError as error:
        raise SsrfBlockedError("dns_resolution_failed") from error

    validated: list[str] = []
    seen: set[str] = set()
    for record in records:
        sockaddr = record[4]
        raw_ip = str(sockaddr[0])
        if not is_public_ip(raw_ip):
            raise SsrfBlockedError("non_public_ip_blocked")
        normalized = _normalize_ip(raw_ip)
        if normalized is None:
            raise SsrfBlockedError("non_public_ip_blocked")
        ip_text = str(normalized)
        if ip_text not in seen:
            seen.add(ip_text)
            validated.append(ip_text)

    if not validated:
        raise SsrfBlockedError("dns_resolution_empty")
    return tuple(validated)


def _pinned_target_url(pinned_ip: str, port: int, path: str, query: str) -> str:
    ip_obj = ipaddress.ip_address(pinned_ip)
    host_part = f"[{pinned_ip}]" if isinstance(ip_obj, ipaddress.IPv6Address) else pinned_ip
    netloc = host_part if port == 443 else f"{host_part}:{port}"
    return urlunsplit(("https", netloc, path or "/", query, ""))


def _post_pinned_ip(
    *,
    pinned_ip: str,
    port: int,
    host: str,
    path: str,
    query: str,
    body: bytes,
    headers: Mapping[str, str],
    connect_timeout_s: float = DEFAULT_CONNECT_TIMEOUT_S,
    total_timeout_s: float = DEFAULT_TOTAL_TIMEOUT_S,
    transport: httpx2.BaseTransport | None = None,
    verify: ssl.SSLContext | bool = True,
) -> WebhookDeliveryResponse:
    """Envia `POST` TCP direto para `pinned_ip:port` mantendo `sni_hostname` e header `Host`."""
    target_url = _pinned_target_url(pinned_ip, port, path, query)
    req_headers = httpx2.Headers(headers)
    req_headers["Host"] = host
    req_headers["Accept-Encoding"] = "identity"

    timeout = httpx2.Timeout(total_timeout_s, connect=connect_timeout_s)
    owned_transport: httpx2.HTTPTransport | None = None
    active_transport = transport
    if active_transport is None:
        owned_transport = httpx2.HTTPTransport(
            verify=verify,
            trust_env=False,
            http1=True,
            http2=False,
            limits=httpx2.Limits(max_connections=1, max_keepalive_connections=0),
            retries=0,
        )
        active_transport = owned_transport

    started = time.monotonic()
    deadline = started + total_timeout_s
    try:
        with (
            httpx2.Client(
                transport=active_transport,
                follow_redirects=False,
                trust_env=False,
                timeout=timeout,
            ) as client,
            client.stream(
                "POST",
                target_url,
                content=body,
                headers=req_headers,
                extensions={"sni_hostname": host},
            ) as response,
        ):
            if 300 <= response.status_code < 400:
                latency_ms = max(0, round((time.monotonic() - started) * 1000))
                return WebhookDeliveryResponse(
                    status_code=response.status_code,
                    latency_ms=latency_ms,
                    error_code="redirect_blocked",
                )
            read_bytes = 0
            if not response.is_stream_consumed and not response.is_closed:
                for chunk in response.iter_raw():
                    read_bytes += len(chunk)
                    if time.monotonic() > deadline:
                        raise httpx2.ReadTimeout("webhook response exceeded total timeout")
                    if read_bytes >= MAX_RESPONSE_BYTES:
                        break
            latency_ms = max(0, round((time.monotonic() - started) * 1000))
            return WebhookDeliveryResponse(
                status_code=response.status_code,
                latency_ms=latency_ms,
            )
    finally:
        if owned_transport is not None:
            owned_transport.close()


def send_pinned_webhook(
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    *,
    connect_timeout_s: float = DEFAULT_CONNECT_TIMEOUT_S,
    total_timeout_s: float = DEFAULT_TOTAL_TIMEOUT_S,
    resolver: AddrInfoResolver = socket.getaddrinfo,
    transport: httpx2.BaseTransport | None = None,
    verify: ssl.SSLContext | bool = True,
) -> WebhookDeliveryResponse:
    """Valida a URL, resolve e valida IPs públicos e entrega via conexão TCP pinada."""
    normalized_url = validate_webhook_url(url)
    parts = urlsplit(normalized_url)
    host = parts.hostname
    if host is None:
        raise WebhookUrlError("invalid_webhook_url_host")
    ips = resolve_and_validate_ips(host, port=443, resolver=resolver)
    return _post_pinned_ip(
        pinned_ip=ips[0],
        port=443,
        host=host,
        path=parts.path,
        query=parts.query,
        body=body,
        headers=headers,
        connect_timeout_s=connect_timeout_s,
        total_timeout_s=total_timeout_s,
        transport=transport,
        verify=verify,
    )
