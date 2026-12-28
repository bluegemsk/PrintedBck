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


class DecompressError(ValueError):
    pass


_CHUNK = 1 << 20


def decompress(payload: bytes, method_id: int, expected_size: int) -> bytes:
    """Decompress payload, never producing more than expected_size bytes.

    Output is produced in 1 MiB steps, so a damaged or hostile payload/header cannot make the
    decoder allocate more than the data really expands to (and never more than expected_size).
    Raises DecompressError for corrupt data, a wrong method or a size mismatch.
    """
    if method_id == COMPRESSION_IDS["none"]:
        return bytes(payload)
    out, total = [], 0
    try:
        if method_id == COMPRESSION_IDS["zstd"]:
            with zstandard.ZstdDecompressor().stream_reader(bytes(payload)) as reader:
                while total <= expected_size:
                    part = reader.read(_CHUNK)
                    if not part:
                        break
                    out.append(part)
                    total += len(part)
        elif method_id == COMPRESSION_IDS["bzip2"]:
            dec, data = bz2.BZ2Decompressor(), bytes(payload)
            while total <= expected_size and not dec.eof:
                part = dec.decompress(data, max_length=_CHUNK)
                data = b""
                if not part and dec.needs_input:
                    raise DecompressError("compressed data ends before the end-of-stream marker")
                out.append(part)
                total += len(part)
        else:
            raise DecompressError(f"unknown compression id {method_id}")
    except zstandard.ZstdError as exc:
        raise DecompressError(f"corrupt zstd data: {exc}") from exc
    except (OSError, EOFError) as exc:
        raise DecompressError(f"corrupt bzip2 data: {exc}") from exc
    if total > expected_size:
        raise DecompressError(f"data expands beyond the original size in the header ({expected_size:,} B)")
    return b"".join(out)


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
