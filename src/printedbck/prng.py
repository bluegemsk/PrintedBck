"""Deterministic, version-independent pseudo-random streams.

The byte permutation (interleaver) and whitening stream must be reproducible
decades from now, so they are derived from SHA-256 in counter mode instead of a
library PRNG whose output may change between releases.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache

import numpy as np


@lru_cache(maxsize=32)
def _keystream(label: bytes, n: int) -> bytes:
    base = hashlib.sha256(label)
    out = bytearray()
    for i in range((n + 31) // 32):
        h = base.copy()
        h.update(i.to_bytes(8, "big"))
        out += h.digest()
    return bytes(out[:n])


def keystream(label: bytes, n: int) -> np.ndarray:
    """n pseudo-random bytes: SHA-256(label || counter_be64) blocks."""
    return np.frombuffer(_keystream(label, n), dtype=np.uint8).copy()


@lru_cache(maxsize=32)
def _permutation(label: bytes, n: int) -> np.ndarray:
    keys = np.frombuffer(_keystream(label, 4 * n), dtype=">u4")
    p = np.argsort(keys, kind="stable")
    p.flags.writeable = False
    return p


def permutation(label: bytes, n: int) -> np.ndarray:
    """Permutation of range(n): stable argsort of big-endian uint32 keys."""
    return _permutation(label, n)
