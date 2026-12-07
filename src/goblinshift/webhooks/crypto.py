"""Criptografia em repouso (AES-256-GCM) e assinatura HMAC-SHA256 de webhooks (ADR 076)."""

import hashlib
import hmac
import os
import secrets
from collections.abc import Iterable
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SECRET_PREFIX_LEN = 12
_SECRET_PREFIX = "whsec_"  # noqa: S105 - prefixo público de identificação do segredo
_SECRET_ENTROPY_BYTES = 32
_NONCE_BYTES = 12


def _aad(owner_id: UUID, endpoint_id: UUID) -> bytes:
    """Contexto autenticado ligado à conta e ao endpoint para barrar reuso cross-tenant."""
    return f"goblinshift:webhook:v1:{owner_id}:{endpoint_id}".encode()


def generate_signing_secret() -> tuple[str, str]:
    """Gera um segredo `whsec_<urlsafe>` e devolve `(segredo, prefixo_de_12_caracteres)`."""
    secret = f"{_SECRET_PREFIX}{secrets.token_urlsafe(_SECRET_ENTROPY_BYTES)}"
    return secret, secret[:SECRET_PREFIX_LEN]


def encrypt_secret(
    secret: str, key: bytes, *, owner_id: UUID, endpoint_id: UUID
) -> tuple[bytes, bytes]:
    """Cifra o segredo com AES-256-GCM e AAD ligado a `(owner_id, endpoint_id)`."""
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, secret.encode("utf-8"), _aad(owner_id, endpoint_id))
    return ciphertext, nonce


def decrypt_secret(
    ciphertext: bytes,
    nonce: bytes,
    keys: Iterable[bytes],
    *,
    owner_id: UUID,
    endpoint_id: UUID,
) -> str:
    """Decifra o segredo tentando cada chave em ordem (atual e anterior na rotação)."""
    aad = _aad(owner_id, endpoint_id)
    last_error: InvalidTag | None = None
    for key in keys:
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
        except InvalidTag as error:
            last_error = error
            continue
        return plaintext.decode("utf-8")
    if last_error is not None:
        raise last_error
    raise ValueError("nenhuma chave de criptografia fornecida")


def sign_payload(secret: str, timestamp: int, raw_body: bytes | str) -> str:
    """Calcula `v1=<hmac_sha256_hex>` sobre `<unix_timestamp>.<raw_body>`."""
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    message = f"{timestamp}.".encode("ascii") + body_bytes
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"v1={digest}"
