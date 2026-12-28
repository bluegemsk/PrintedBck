"""Payload pipeline: compression and AES-256-GCM encryption."""
from __future__ import annotations

import bz2
import secrets

import zstandard
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .constants import COMPRESSION_IDS, MAGIC

ZSTD_LEVEL = 19


class CryptoError(ValueError):
    pass


def compress(data: bytes, method: str = "zstd"):
    """Return (method_used, payload).  Falls back to 'none' if compression does not help."""
    if method not in COMPRESSION_IDS:
        raise ValueError(f"unknown compression {method!r}")
    if method == "none":
        return "none", bytes(data)
    if method == "zstd":
        out = zstandard.ZstdCompressor(level=ZSTD_LEVEL, write_content_size=True).compress(data)
    else:
        out = bz2.compress(data, 9)
    if len(out) >= len(data):
        return "none", bytes(data)
    return method, out


def decompress(payload: bytes, method_id: int, expected_size: int) -> bytes:
    if method_id == COMPRESSION_IDS["none"]:
        return bytes(payload)
    if method_id == COMPRESSION_IDS["zstd"]:
        return zstandard.ZstdDecompressor().decompress(payload, max_output_size=max(expected_size, 1))
    if method_id == COMPRESSION_IDS["bzip2"]:
        return bz2.decompress(payload)
    raise ValueError(f"unknown compression id {method_id}")


def derive_key(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


def encrypt(payload: bytes, password: str, file_id: bytes, iterations: int):
    """AES-256-GCM with a PBKDF2-HMAC-SHA256 key.  Returns (ciphertext||tag, salt, nonce)."""
    if not password:
        raise CryptoError("empty password")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = derive_key(password, salt, iterations)
    return AESGCM(key).encrypt(nonce, payload, MAGIC + file_id), salt, nonce


def decrypt(blob: bytes, password: str, salt: bytes, nonce: bytes, iterations: int, file_id: bytes) -> bytes:
    key = derive_key(password, salt, iterations)
    try:
        return AESGCM(key).decrypt(nonce, blob, MAGIC + file_id)
    except InvalidTag:
        raise CryptoError("decryption failed: wrong password or corrupted data") from None
