"""Machine-readable sheet header and its strongly protected block encoding.

The header (227 bytes of fields, padded to 236 bytes, plus CRC-32 = 240 bytes)
is split into two RS(240,120) codewords (50 % parity), byte-interleaved,
scrambled and printed three times side by side at 8x8 printer pixels per module.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

import numpy as np

from .constants import FORMAT_VERSION, MAGIC, SEED_HDR_PERM, SEED_HDR_WHITE
from .layout import HEADER_COLS, HEADER_COPIES, HEADER_ROWS
from .prng import keystream, permutation
from .rs import RSCodec

_FMT = "<4s8B7HqQQQ3I16s32s32s16s12sB48s"
FIELDS_SIZE = struct.calcsize(_FMT)
HEADER_BYTES = 240
_BODY = HEADER_BYTES - 4
_RS = RSCodec(nsym=120, n=240)
COPY_COLS = HEADER_COLS // HEADER_COPIES
COPY_BYTES = COPY_COLS * HEADER_ROWS // 8
MAX_NAME = 48
assert FIELDS_SIZE <= _BODY and COPY_BYTES == 2 * _RS.n


def truncate_name(name: str) -> bytes:
    """UTF-8 bytes of name, cut on a character boundary to at most MAX_NAME bytes."""
    raw = name.encode("utf-8")
    while len(raw) > MAX_NAME:
        name = name[:-1]
        raw = name.encode("utf-8")
    return raw


@dataclass
class SheetHeader:
    sheet_index: int          # 0-based
    total_sheets: int
    file_id: bytes            # 16 random bytes shared by all sheets of a backup
    filename: str
    timestamp: int            # unix time (UTC)
    original_size: int
    payload_size: int         # after compression / encryption
    file_sha256: bytes        # SHA-256 of the original file
    chunk_offset: int         # offset of this sheet's chunk in the payload
    chunk_length: int
    chunk_sha256: bytes       # SHA-256 of the data stored on this sheet
    compression: int
    encrypted: bool
    salt: bytes
    nonce: bytes
    kdf_iterations: int
    ecc_n: int
    ecc_k: int
    n_codewords: int
    dpi: int
    module_px: int
    sync_spacing: int
    profile: int
    grid_cols: int
    grid_rows: int
    grid_x0: int
    grid_y0: int
    version: int = FORMAT_VERSION

    def pack(self) -> bytes:
        name = truncate_name(self.filename)
        body = struct.pack(
            _FMT, MAGIC, self.version, 1 if self.encrypted else 0, self.profile, self.compression,
            self.ecc_n, self.ecc_k, self.module_px, self.sync_spacing,
            self.dpi, self.sheet_index, self.total_sheets, self.grid_cols, self.grid_rows,
            self.grid_x0, self.grid_y0,
            self.timestamp, self.original_size, self.payload_size, self.chunk_offset,
            self.chunk_length, self.n_codewords, self.kdf_iterations,
            self.file_id, self.file_sha256, self.chunk_sha256,
            self.salt.ljust(16, b"\0"), self.nonce.ljust(12, b"\0"),
            len(name), name.ljust(MAX_NAME, b"\0"),
        ).ljust(_BODY, b"\0")
        return body + struct.pack(">I", zlib.crc32(body))

    @classmethod
    def unpack(cls, raw: bytes) -> "SheetHeader":
        if len(raw) != HEADER_BYTES:
            raise ValueError("bad header length")
        body, crc = raw[:_BODY], struct.unpack(">I", raw[_BODY:])[0]
        if zlib.crc32(body) != crc:
            raise ValueError("header CRC mismatch")
        f = struct.unpack(_FMT, body[:FIELDS_SIZE])
        if f[0] != MAGIC:
            raise ValueError("bad magic")
        if f[1] != FORMAT_VERSION:
            raise ValueError(f"unsupported format version {f[1]}")
        name = "".join(c if c.isprintable() else "_" for c in f[29][:f[28]].decode("utf-8", errors="replace"))
        return cls(
            version=f[1], encrypted=bool(f[2] & 1), profile=f[3], compression=f[4], ecc_n=f[5], ecc_k=f[6],
            module_px=f[7], sync_spacing=f[8], dpi=f[9], sheet_index=f[10], total_sheets=f[11],
            grid_cols=f[12], grid_rows=f[13], grid_x0=f[14], grid_y0=f[15], timestamp=f[16],
            original_size=f[17], payload_size=f[18], chunk_offset=f[19], chunk_length=f[20],
            n_codewords=f[21], kdf_iterations=f[22], file_id=f[23], file_sha256=f[24],
            chunk_sha256=f[25], salt=f[26], nonce=f[27], filename=name,
        )


def _white(copy: int) -> np.ndarray:
    return keystream(SEED_HDR_WHITE + bytes([copy]), COPY_BYTES)


def encode_header_block(raw: bytes) -> np.ndarray:
    """240 header bytes -> (HEADER_ROWS, HEADER_COLS) bit matrix (1 = black)."""
    cws = _RS.encode(np.frombuffer(raw, dtype=np.uint8).reshape(2, _RS.k))
    inter = cws.T.reshape(-1)
    perm = permutation(SEED_HDR_PERM, COPY_BYTES)
    block = np.zeros((HEADER_ROWS, HEADER_COLS), dtype=np.uint8)
    for c in range(HEADER_COPIES):
        slots = np.empty(COPY_BYTES, dtype=np.uint8)
        slots[perm] = inter
        slots ^= _white(c)
        block[:, c * COPY_COLS:(c + 1) * COPY_COLS] = np.unpackbits(slots).reshape(HEADER_ROWS, COPY_COLS)
    return block


def decode_header_block(bits: np.ndarray):
    """Bit matrix -> (SheetHeader | None, info dict).  Tries each copy, then a majority vote."""
    perm = permutation(SEED_HDR_PERM, COPY_BYTES)
    copies = []
    for c in range(HEADER_COPIES):
        part = np.ascontiguousarray(bits[:, c * COPY_COLS:(c + 1) * COPY_COLS], dtype=np.uint8)
        slots = np.packbits(part.reshape(-1)) ^ _white(c)
        copies.append(slots[perm])
    a, b, c = copies
    attempts = copies + [(a & b) | (a & c) | (b & c)]
    errors = []
    for i, inter in enumerate(attempts):
        data, nerr, ok = _RS.decode(inter.reshape(_RS.n, 2).T)
        if not ok.all():
            errors.append("rs")
            continue
        try:
            hdr = SheetHeader.unpack(data.reshape(-1).tobytes())
        except ValueError as exc:
            errors.append(str(exc))
            continue
        return hdr, {"copy": i if i < HEADER_COPIES else "majority", "corrected": int(nerr.sum())}
    return None, {"errors": errors}
