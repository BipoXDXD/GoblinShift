"""Testes de criptografia, assinatura HMAC-SHA256 e leitura de chaves de webhook."""

import hashlib
import hmac
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from cryptography.exceptions import InvalidTag
from pydantic import SecretStr, ValidationError

from goblinshift.platform.settings import MissingSecretError, Settings, WebConfigError
from goblinshift.webhooks.crypto import (
    SECRET_PREFIX_LEN,
    decrypt_secret,
    encrypt_secret,
    generate_signing_secret,
    sign_payload,
)


def _key(seed: str) -> bytes:
    return hashlib.sha256(seed.encode("utf-8")).digest()


def test_generate_signing_secret_formato_e_entropia() -> None:
    s1, p1 = generate_signing_secret()
    s2, p2 = generate_signing_secret()

    assert s1.startswith("whsec_")
    assert s2.startswith("whsec_")
    assert s1 != s2
    assert len(s1) >= 40
    assert p1 == s1[:SECRET_PREFIX_LEN]
    assert len(p1) == SECRET_PREFIX_LEN == 12
    assert p2 == s2[:SECRET_PREFIX_LEN]


def test_encrypt_decrypt_roundtrip_e_nonce_unico() -> None:
    key = _key("chave-mestra-1")
    owner_id = uuid4()
    endpoint_id = uuid4()
    secret, _ = generate_signing_secret()

    ct1, nonce1 = encrypt_secret(secret, key, owner_id=owner_id, endpoint_id=endpoint_id)
    ct2, nonce2 = encrypt_secret(secret, key, owner_id=owner_id, endpoint_id=endpoint_id)

    assert len(nonce1) == 12
    assert len(nonce2) == 12
    assert nonce1 != nonce2
    assert ct1 != ct2
    assert secret.encode("utf-8") not in ct1
    assert decrypt_secret(ct1, nonce1, [key], owner_id=owner_id, endpoint_id=endpoint_id) == secret
    assert decrypt_secret(ct2, nonce2, [key], owner_id=owner_id, endpoint_id=endpoint_id) == secret


def test_decrypt_rejeita_aad_cross_tenant_ou_tamper() -> None:
    key = _key("chave-mestra-1")
    owner_a = UUID("01890000-0000-7000-8000-00000000000a")
    owner_b = UUID("01890000-0000-7000-8000-00000000000b")
    endpoint_a = UUID("01890000-0000-7000-8000-00000000001a")
    endpoint_b = UUID("01890000-0000-7000-8000-00000000001b")
    secret, _ = generate_signing_secret()

    ct, nonce = encrypt_secret(secret, key, owner_id=owner_a, endpoint_id=endpoint_a)

    with pytest.raises(InvalidTag):
        decrypt_secret(ct, nonce, [key], owner_id=owner_b, endpoint_id=endpoint_a)
    with pytest.raises(InvalidTag):
        decrypt_secret(ct, nonce, [key], owner_id=owner_a, endpoint_id=endpoint_b)

    tampered = bytearray(ct)
    tampered[0] ^= 0xFF
    with pytest.raises(InvalidTag):
        decrypt_secret(bytes(tampered), nonce, [key], owner_id=owner_a, endpoint_id=endpoint_a)


def test_rotacao_com_chave_anterior_e_chave_vazia() -> None:
    old_key = _key("chave-antiga")
    new_key = _key("chave-nova")
    owner_id = uuid4()
    endpoint_id = uuid4()
    secret, _ = generate_signing_secret()

    ct, nonce = encrypt_secret(secret, old_key, owner_id=owner_id, endpoint_id=endpoint_id)

    assert (
        decrypt_secret(ct, nonce, [new_key, old_key], owner_id=owner_id, endpoint_id=endpoint_id)
        == secret
    )
    with pytest.raises(InvalidTag):
        decrypt_secret(ct, nonce, [new_key], owner_id=owner_id, endpoint_id=endpoint_id)
    with pytest.raises(ValueError, match="nenhuma chave"):
        decrypt_secret(ct, nonce, [], owner_id=owner_id, endpoint_id=endpoint_id)


def test_sign_payload_formato_v1_e_verificacao() -> None:
    secret = "whsec_segredo_de_teste_para_hmac"  # noqa: S105 - valor sintético de teste
    timestamp = 1796544000
    body = b'{"event":"run.succeeded","run_id":"123"}'

    signature = sign_payload(secret, timestamp, body)
    expected_hex = hmac.new(
        secret.encode("utf-8"), f"{timestamp}.".encode("ascii") + body, hashlib.sha256
    ).hexdigest()

    assert signature == f"v1={expected_hex}"
    assert sign_payload(secret, timestamp, body.decode("utf-8")) == signature
    assert hmac.compare_digest(signature, f"v1={expected_hex}")


def test_settings_webhook_chaves_e_validacoes(tmp_path: Path) -> None:
    defaults = Settings()
    assert defaults.webhook_dispatch_interval_s == 2.0
    assert defaults.webhook_http_timeout_s == 10.0
    assert defaults.webhook_connect_timeout_s == 3.0
    assert len(defaults.webhook_encryption_key()) == 32

    secret_text = "w" * 40
    secret_file = tmp_path / "webhook_secret_key"
    secret_file.write_text(secret_text + "\n")
    prev_text = "p" * 40
    prev_file = tmp_path / "webhook_secret_key_previous"
    prev_file.write_text(prev_text + "\n")

    by_var = Settings(environment="production", webhook_secret_key=SecretStr(secret_text))
    by_file = Settings(
        environment="production",
        webhook_secret_key_file=secret_file,
        webhook_secret_key_previous_file=prev_file,
    )
    assert by_var.webhook_encryption_key() == by_file.webhook_encryption_key()
    assert by_file.webhook_secret_keys() == (
        hashlib.sha256(secret_text.encode("utf-8")).digest(),
        hashlib.sha256(prev_text.encode("utf-8")).digest(),
    )

    with pytest.raises(ValidationError):
        Settings(webhook_secret_key=SecretStr(secret_text), webhook_secret_key_file=secret_file)
    with pytest.raises(ValidationError):
        Settings(webhook_dispatch_interval_s=0)
    with pytest.raises(ValidationError):
        Settings(webhook_http_timeout_s=-1)
    with pytest.raises(ValidationError):
        Settings(webhook_connect_timeout_s=0)

    missing_prod = Settings(environment="production")
    with pytest.raises(MissingSecretError, match="GS_WEBHOOK_SECRET_KEY_FILE"):
        missing_prod.webhook_encryption_key()

    short_file = tmp_path / "short_key"
    short_file.write_text("short")
    short_prod = Settings(environment="production", webhook_secret_key_file=short_file)
    with pytest.raises(WebConfigError, match="GS_WEBHOOK_SECRET_KEY_FILE"):
        short_prod.webhook_encryption_key()
