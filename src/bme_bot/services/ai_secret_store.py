"""Authenticated encryption and versioned key management for AI credentials.

Secret values are accepted only by this internal service. Do not call it from
Telegram message handlers or log its arguments/return values.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..db import app_connection
from ..db import ai_provider_secret_repository as secret_repository


_KEY_VERSION_RE = re.compile(r"v[1-9][0-9]{0,2}$")
_NONCE_BYTES = 12
_MASTER_KEY_BYTES = 32
_MAX_SECRET_BYTES = 8192
_AAD_PREFIX = b"bme_bot.ai_provider_credential.v1" + bytes((0,))
_FINGERPRINT_KEY_LABEL = b"bme_bot.ai_provider_fingerprint_key.v1"


class SecretStoreError(RuntimeError):
    """Base class for sanitized Secret Store failures."""


class SecretStoreLocked(SecretStoreError):
    """The required master key is not available in the process environment."""


class SecretStoreConfigurationError(SecretStoreError):
    """The configured master key is malformed or has an unsupported version."""


class SecretStoreIntegrityError(SecretStoreError):
    """Ciphertext, nonce, fingerprint, or authenticated metadata is invalid."""


class SecretStoreCredentialNotFound(SecretStoreError):
    """No encrypted credential exists for the requested provider."""


def _validate_provider_id(provider_id: str) -> str:
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise ValueError("provider_id must be non-empty text")
    if len(provider_id) > 128:
        raise ValueError("provider_id is too long")
    return provider_id


def _validate_key_version(version: str) -> str:
    if not isinstance(version, str) or not _KEY_VERSION_RE.fullmatch(version):
        raise SecretStoreConfigurationError("credential key version is invalid")
    return version


def _master_key_for_version(version: str) -> bytes:
    version = _validate_key_version(version)
    variable = f"AI_CREDENTIALS_MASTER_KEY_{version.upper()}"
    encoded = os.environ.get(variable)
    if not encoded:
        raise SecretStoreLocked("a required credential master key is not configured")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise SecretStoreConfigurationError("a credential master key is not valid Base64") from None
    if len(key) != _MASTER_KEY_BYTES:
        raise SecretStoreConfigurationError("a credential master key must decode to 32 bytes")
    return key


def _active_master_key() -> tuple[str, bytes]:
    version = os.environ.get("AI_CREDENTIALS_ACTIVE_KEY_VERSION")
    if not version:
        raise SecretStoreLocked("the active credential key version is not configured")
    version = _validate_key_version(version)
    return version, _master_key_for_version(version)


def _aad(provider_id: str, version: str) -> bytes:
    return (
        _AAD_PREFIX
        + provider_id.encode("utf-8")
        + bytes((0,))
        + version.encode("ascii")
    )


def _fingerprint(master_key: bytes, provider_id: str, secret: bytes) -> str:
    # Domain-separate the HMAC key from the AES-GCM encryption key.
    fingerprint_key = hmac.new(
        master_key, _FINGERPRINT_KEY_LABEL, hashlib.sha256,
    ).digest()
    payload = provider_id.encode("utf-8") + bytes((0,)) + secret
    return hmac.new(fingerprint_key, payload, hashlib.sha256).hexdigest()[:20]


def _normalise_secret(value: str) -> bytes:
    if not isinstance(value, str):
        raise ValueError("credential must be text")
    value = value.strip()
    if not value:
        raise ValueError("credential must not be empty")
    if chr(0) in value:
        raise ValueError("credential contains an unsupported character")
    try:
        secret = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("credential is not valid UTF-8 text") from None
    if len(secret) > _MAX_SECRET_BYTES:
        raise ValueError("credential is too long")
    return secret


def _encrypt_credential(
    provider_id: str,
    secret: bytes,
    *,
    version: str,
    master_key: bytes,
) -> tuple[bytes, bytes, str]:
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(master_key).encrypt(
        nonce, secret, _aad(provider_id, version),
    )
    fingerprint = _fingerprint(master_key, provider_id, secret)
    return ciphertext, nonce, fingerprint


def _decrypt_provider_credential_bytes(provider_id: str, record) -> bytes:
    """Authenticate and decrypt one database record; never log the returned bytes."""
    if record is None or len(record) != 4:
        raise SecretStoreCredentialNotFound("provider credential is not available")
    ciphertext, nonce, version, fingerprint = record
    if ciphertext is None or nonce is None or version is None or fingerprint is None:
        raise SecretStoreCredentialNotFound("provider credential is not available")
    if not isinstance(ciphertext, (bytes, bytearray, memoryview)):
        raise SecretStoreIntegrityError("stored credential data is malformed")
    if not isinstance(nonce, (bytes, bytearray, memoryview)):
        raise SecretStoreIntegrityError("stored credential data is malformed")
    ciphertext = bytes(ciphertext)
    nonce = bytes(nonce)
    if len(ciphertext) < 16 or len(nonce) != _NONCE_BYTES:
        raise SecretStoreIntegrityError("stored credential data is malformed")
    version = _validate_key_version(version)
    if not isinstance(fingerprint, str) or not fingerprint:
        raise SecretStoreIntegrityError("stored credential metadata is malformed")

    master_key = _master_key_for_version(version)
    try:
        plaintext = AESGCM(master_key).decrypt(
            nonce, ciphertext, _aad(provider_id, version),
        )
    except InvalidTag:
        raise SecretStoreIntegrityError("stored credential authentication failed") from None
    try:
        plaintext.decode("utf-8")
    except UnicodeDecodeError:
        raise SecretStoreIntegrityError("stored credential encoding is invalid") from None

    expected = _fingerprint(master_key, provider_id, plaintext)
    if not hmac.compare_digest(expected, fingerprint):
        raise SecretStoreIntegrityError("stored credential fingerprint is invalid")
    return plaintext


def _decrypt_provider_credential_record(provider_id: str, record) -> str:
    """Internal validation helper used before enabling a provider or model."""
    plaintext = _decrypt_provider_credential_bytes(provider_id, record)
    return plaintext.decode("utf-8")


def prepare_provider_credential(provider_id: str, credential: str) -> tuple[bytes, bytes, str, str]:
    """Encrypt a credential before a caller-owned SQLite transaction.

    The returned tuple is sensitive ciphertext metadata only; never log it.
    """
    provider_id = _validate_provider_id(provider_id)
    plaintext = _normalise_secret(credential)
    version, master_key = _active_master_key()
    ciphertext, nonce, fingerprint = _encrypt_credential(
        provider_id, plaintext, version=version, master_key=master_key,
    )
    return ciphertext, nonce, version, fingerprint


async def store_prepared_provider_credential(
    conn,
    provider_id: str,
    prepared: tuple[bytes, bytes, str, str],
    *,
    updated_by: int,
) -> bool:
    """Replace ciphertext inside a caller-owned transaction; never commit here."""
    provider_id = _validate_provider_id(provider_id)
    if isinstance(updated_by, bool) or not isinstance(updated_by, int):
        raise ValueError("updated_by must be an integer")
    if not isinstance(prepared, tuple) or len(prepared) != 4:
        raise ValueError("prepared credential record is invalid")
    ciphertext, nonce, version, fingerprint = prepared
    return await secret_repository.replace_credential_record(
        conn,
        provider_id,
        ciphertext=ciphertext,
        nonce=nonce,
        key_version=version,
        fingerprint=fingerprint,
        updated_by=updated_by,
    )


async def store_provider_credential(
    provider_id: str,
    credential: str,
    *,
    updated_by: int,
) -> bool:
    """Encrypt and atomically replace a provider credential; never return it."""
    provider_id = _validate_provider_id(provider_id)
    if isinstance(updated_by, bool) or not isinstance(updated_by, int):
        raise ValueError("updated_by must be an integer")
    prepared = prepare_provider_credential(provider_id, credential)

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            updated = await store_prepared_provider_credential(
                conn, provider_id, prepared, updated_by=updated_by,
            )
            if updated:
                await conn.commit()
            else:
                await conn.rollback()
            return updated
        except BaseException:
            await conn.rollback()
            raise

async def load_provider_credential(provider_id: str) -> str:
    """Decrypt one credential for an internal provider adapter call."""
    provider_id = _validate_provider_id(provider_id)
    async with app_connection.get_connection() as conn:
        record = await secret_repository.fetch_credential_record(conn, provider_id)
    if record is None:
        raise SecretStoreCredentialNotFound("provider credential is not available")
    return _decrypt_provider_credential_record(provider_id, record)


async def rotate_provider_credentials(*, dry_run: bool = True) -> int:
    """Validate all stored credentials and optionally re-encrypt them atomically.

    A dry run performs full authentication/decryption checks and rolls back
    without changing rows. Applying rotation updates every old-version record
    in one SQLite transaction; any invalid/missing old key aborts the whole
    operation, leaving all original ciphertexts intact.
    """
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean")
    active_version, active_key = _active_master_key()

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            rows = await secret_repository.list_credential_records(conn)
            changed = 0
            for provider_id, ciphertext, nonce, version, fingerprint in rows:
                record = (ciphertext, nonce, version, fingerprint)
                plaintext = _decrypt_provider_credential_bytes(provider_id, record)
                if version == active_version:
                    continue
                changed += 1
                if dry_run:
                    continue
                new_ciphertext, new_nonce, new_fingerprint = _encrypt_credential(
                    provider_id, plaintext,
                    version=active_version, master_key=active_key,
                )
                await secret_repository.replace_credential_record(
                    conn,
                    provider_id,
                    ciphertext=new_ciphertext,
                    nonce=new_nonce,
                    key_version=active_version,
                    fingerprint=new_fingerprint,
                    updated_by=None,
                )
            if dry_run:
                await conn.rollback()
            else:
                await conn.commit()
            return changed
        except BaseException:
            await conn.rollback()
            raise
