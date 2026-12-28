"""Encoder: file -> payload -> RS/CRC protected, interleaved module grids -> A4 sheets."""
from __future__ import annotations

import datetime as _dt
import hashlib
import math
import re
import secrets
import struct
import time
import warnings
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import pipeline
from .constants import (COMPRESSION_IDS, DEFAULT_KDF_ITERATIONS, FORMAT_VERSION, PROFILE_IDS,
                        PROJECT_URL, SEED_DATA_PERM, SEED_DATA_WHITE)
from .header import MAX_NAME, SheetHeader, encode_header_block, truncate_name
from .layout import CRC_BYTES, PROFILES, Capacity, Layout, capacity, check_dpi, profile_layout
from .prng import keystream, permutation
from .render import PdfPageWriter, render_page, save_png
from .rs import RSCodec


def data_labels(n_slots: int):
    tag = n_slots.to_bytes(4, "big")
    return SEED_DATA_PERM + tag, SEED_DATA_WHITE + tag


def block_crcs(sheet_index: int, blocks: np.ndarray) -> np.ndarray:
    """CRC-32 of each block, bound to its sheet and block number."""
    return np.array([zlib.crc32(struct.pack("<HI", sheet_index, b) + blocks[b].tobytes())
                     for b in range(blocks.shape[0])], dtype=np.uint32)


def build_grid(layout: Layout, codewords: np.ndarray) -> np.ndarray:
    """Interleave + whiten codeword bytes and map them to the module grid (1 = black)."""
    n_slots = layout.n_slots
    perm_label, white_label = data_labels(n_slots)
    stream = np.zeros(n_slots, dtype=np.uint8)
    stream[:codewords.size] = codewords.reshape(-1)
    slots = np.empty_like(stream)
    slots[permutation(perm_label, n_slots)] = stream
    slots ^= keystream(white_label, n_slots)
    bits = np.unpackbits(slots)
    flat = np.zeros(layout.rows * layout.cols, dtype=np.uint8)
    flat[layout.data_index[:bits.size]] = bits
    return flat.reshape(layout.rows, layout.cols) | layout.marker_grid()


def _fmt_ts(ts: int) -> str:
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def text_lines(h: SheetHeader, cap: Capacity, profile: str, compression: str) -> list:
    end = h.chunk_offset + max(h.chunk_length, 1) - 1
    return [
        f"PrintedBck cold backup  |  Sheet {h.sheet_index + 1} / {h.total_sheets}  |  File: {h.filename}",
        f"Created: {_fmt_ts(h.timestamp)}  |  File ID: {h.file_id.hex()}  |  Format v{h.version}",
        f"File SHA-256: {h.file_sha256.hex()}",
        f"Sheet data SHA-256: {h.chunk_sha256.hex()}  |  payload bytes {h.chunk_offset:,}-{end:,}",
        f"Original size: {h.original_size:,} B  |  Payload: {h.payload_size:,} B  |  Compression: {compression}"
        f"  |  Encryption: {'AES-256-GCM (PBKDF2-SHA256)' if h.encrypted else 'none'}",
        f"Profile: {profile} ({h.module_px} px/module @ {h.dpi} DPI)  |  ECC: RS({h.ecc_n},{h.ecc_k}) "
        f"{100 * (h.ecc_n - h.ecc_k) / h.ecc_n:.0f}% parity, interleaved + CRC-32/block  |  {h.n_codewords} codewords",
    ]


def footer_lines(h: SheetHeader) -> list:
    return [
        f"Restore: scan every sheet at >= 600 DPI (PNG/TIFF), then run  printedbck decode <scans> -o <file>   [{PROJECT_URL}]",
        f"Print at 100 % scale (never 'fit to page'), laser printer, archival paper.   Sheet {h.sheet_index + 1} / {h.total_sheets}",
    ]


@dataclass
class Sheet:
    header: SheetHeader
    image: np.ndarray | None = None
    path: Path | None = None


@dataclass
class EncodedBackup:
    layout: Layout
    capacity: Capacity
    profile: str
    filename: str
    file_id: bytes
    file_sha256: str
    original_size: int
    payload_size: int
    compression: str
    encrypted: bool
    total_sheets: int
    sheets: list = field(default_factory=list)
    pdf: Path | None = None

    @property
    def images(self) -> list:
        return [s.image for s in self.sheets]

    @property
    def paths(self) -> list:
        return [s.path for s in self.sheets]


class BackupPlan:
    """Prepared payload plus everything needed to render the sheets one by one."""

    def __init__(self, data: bytes, filename: str = "data.bin", profile: str = "reliable", dpi: int = 600,
                 module_px: int | None = None, ecc: float = 0.25, compression: str = "zstd",
                 password: str | None = None, kdf_iterations: int = DEFAULT_KDF_ITERATIONS,
                 timestamp: int | None = None, file_id: bytes | None = None, sync_spacing: int = 32):
        # Validate every parameter before any expensive work (compression, KDF, rendering).
        dpi = check_dpi(dpi)
        if password is not None:
            if not isinstance(password, str):
                raise TypeError("password must be a str")
            if not password:
                raise ValueError("password must not be empty")
            if not 1 <= int(kdf_iterations) <= 0xFFFFFFFF:
                raise ValueError("kdf_iterations must be between 1 and 4294967295")
        data = bytes(data)
        self.layout = profile_layout(profile, dpi=dpi, module_px=module_px, sync_spacing=sync_spacing)
        self.profile = profile if self.layout.module_px * 600 == PROFILES[profile] * dpi else "custom"
        self.capacity = capacity(self.layout, ecc)
        if self.capacity.codewords < 1:
            raise ValueError("page too small for a single codeword")
        # Any str is accepted (e.g. surrogate-escaped bytes of a Latin-1 file name, newlines):
        # the stored and the printed name are the same valid, single-line UTF-8 text.
        name = str(filename).encode("utf-8", "replace").decode("utf-8")
        self.filename = "".join(c if c.isprintable() else "_" for c in name)
        stored = truncate_name(self.filename).decode("utf-8")
        if stored != self.filename:
            warnings.warn(f"file name {self.filename!r} is longer than {MAX_NAME} UTF-8 bytes; the sheet header "
                          f"stores {stored!r} (use --name / filename= to choose a shorter name)",
                          UserWarning, stacklevel=2)
        self.file_id = file_id or secrets.token_bytes(16)
        self.sha256 = hashlib.sha256(data).digest()
        self.original_size = len(data)
        self.compression, payload = pipeline.compress(data, compression)
        self.salt = self.nonce = b""
        self.kdf_iterations = 0
        self.encrypted = password is not None
        if password is not None:  # pipeline.encrypt rejects an empty password as well
            self.kdf_iterations = int(kdf_iterations)
            payload, self.salt, self.nonce = pipeline.encrypt(payload, password, self.file_id, self.kdf_iterations)
        self.payload = payload
        self.total_sheets = max(1, math.ceil(len(payload) / self.capacity.payload_bytes))
        if self.total_sheets > 65535:
            raise ValueError("file too large (more than 65535 sheets)")
        self.timestamp = int(time.time() if timestamp is None else timestamp)

    def result(self) -> EncodedBackup:
        return EncodedBackup(
            layout=self.layout, capacity=self.capacity, profile=self.profile, filename=self.filename,
            file_id=self.file_id, file_sha256=self.sha256.hex(), original_size=self.original_size,
            payload_size=len(self.payload), compression=self.compression, encrypted=self.encrypted,
            total_sheets=self.total_sheets,
        )

    def header(self, i: int, chunk: bytes) -> SheetHeader:
        lay, cap = self.layout, self.capacity
        return SheetHeader(
            sheet_index=i, total_sheets=self.total_sheets, file_id=self.file_id, filename=self.filename,
            timestamp=self.timestamp, original_size=self.original_size, payload_size=len(self.payload),
            file_sha256=self.sha256, chunk_offset=i * cap.payload_bytes, chunk_length=len(chunk),
            chunk_sha256=hashlib.sha256(chunk).digest(), compression=COMPRESSION_IDS[self.compression],
            encrypted=self.encrypted, salt=self.salt, nonce=self.nonce, kdf_iterations=self.kdf_iterations,
            ecc_n=cap.n, ecc_k=cap.k, n_codewords=cap.codewords, dpi=lay.dpi, module_px=lay.module_px,
            sync_spacing=lay.sync_spacing, profile=PROFILE_IDS[self.profile], grid_cols=lay.cols,
            grid_rows=lay.rows, grid_x0=lay.grid_x0, grid_y0=lay.grid_y0, version=FORMAT_VERSION,
        )

    def render(self, i: int) -> Sheet:
        cap = self.capacity
        off = i * cap.payload_bytes
        chunk = self.payload[off:off + cap.payload_bytes]
        buf = np.zeros(cap.codewords * (cap.k - CRC_BYTES), dtype=np.uint8)
        buf[:len(chunk)] = np.frombuffer(chunk, dtype=np.uint8)
        blocks = buf.reshape(cap.codewords, cap.k - CRC_BYTES)
        crc = block_crcs(i, blocks).astype(">u4").view(np.uint8).reshape(-1, CRC_BYTES)
        cws = RSCodec(cap.nsym).encode(np.concatenate([blocks, crc], axis=1))
        hdr = self.header(i, chunk)
        grid = build_grid(self.layout, cws)
        img = render_page(self.layout, encode_header_block(hdr.pack()), grid,
                          text_lines(hdr, cap, self.profile, self.compression), footer_lines(hdr))
        return Sheet(hdr, img)

    def __iter__(self):
        for i in range(self.total_sheets):
            yield self.render(i)


def plan_backup(data: bytes, filename: str = "data.bin", **kwargs) -> BackupPlan:
    return BackupPlan(data, filename, **kwargs)


def encode_bytes(data: bytes, filename: str = "data.bin", **kwargs) -> EncodedBackup:
    """Encode in memory; result.images holds one uint8 array per sheet."""
    plan = BackupPlan(data, filename, **kwargs)
    res = plan.result()
    res.sheets = list(plan)
    return res


def existing_sheets(out_dir, stem: str) -> list:
    """Sheet images of an earlier run for the same input name (<stem>-sheet-NNN-of-MMM.png)."""
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        return []
    pat = re.compile(re.escape(stem) + r"-sheet-\d+-of-\d+\.png")
    return sorted(p for p in out_dir.iterdir() if pat.fullmatch(p.name))


def _warn_stale_sheets(out_dir: Path, stem: str, new_paths: list) -> None:
    """Warn (never delete) when out_dir already holds sheets for the same input name."""
    old = existing_sheets(out_dir, stem)
    if not old:
        return
    new_names = {p.name for p in new_paths}
    stale = [p.name for p in old if p.name not in new_names]
    replaced = len(old) - len(stale)
    if stale:
        shown = ", ".join(stale[:5]) + (f", ... ({len(stale) - 5} more)" if len(stale) > 5 else "")
        msg = (f"{out_dir} already contains {len(old)} sheet image(s) of an earlier backup of '{stem}'; "
               f"{replaced} will be overwritten, {len(stale)} will remain and do NOT belong to the new "
               f"backup: {shown}. Delete them before printing or decoding '*.png' (nothing was deleted)")
    else:
        msg = (f"{out_dir} already contains {len(old)} sheet image(s) of an earlier backup of '{stem}'; "
               f"they will be overwritten by the new sheets")
    warnings.warn(msg, UserWarning, stacklevel=3)


def encode_file(input_path, out_dir, pdf=None, keep_images: bool = False, **kwargs) -> EncodedBackup:
    """Encode a file to <out_dir>/<name>-sheet-NNN-of-MMM.png (+ optional multi-page PDF).

    Only one rendered sheet is held in memory at a time (unless keep_images=True); the PDF is
    written page by page.
    """
    input_path = Path(input_path)
    out_dir = Path(out_dir)
    # Pipes / process substitution (<(tar c dir)) are valid inputs: only reject what cannot be read.
    if not input_path.exists():
        raise FileNotFoundError(f"input file not found: {input_path}")
    if input_path.is_dir():
        raise IsADirectoryError(f"input is a directory: {input_path}")
    if out_dir.exists() and not out_dir.is_dir():
        raise NotADirectoryError(f"output path is not a directory: {out_dir}")
    if pdf is not None:
        pdf = Path(pdf)
        if not pdf.parent.is_dir():
            raise FileNotFoundError(f"PDF directory does not exist: {pdf.parent}")
        if pdf.is_dir():
            raise IsADirectoryError(f"PDF path is a directory: {pdf}")
        if pdf.exists() and pdf.samefile(input_path):  # also catches links and other spellings
            raise ValueError("the PDF output must not be the input file")
    kwargs.setdefault("filename", input_path.name)
    filename = kwargs.pop("filename")
    plan = BackupPlan(input_path.read_bytes(), filename, **kwargs)
    res = plan.result()
    stem = input_path.name.replace(" ", "_")
    width = max(3, len(str(plan.total_sheets)))
    paths = [out_dir / f"{stem}-sheet-{i:0{width}d}-of-{plan.total_sheets:0{width}d}.png"
             for i in range(1, plan.total_sheets + 1)]
    for p in paths:
        if p.exists() and p.samefile(input_path):
            raise ValueError(f"sheet image {p} would overwrite the input file")
    _warn_stale_sheets(out_dir, stem, paths)
    out_dir.mkdir(parents=True, exist_ok=True)
    writer = PdfPageWriter(pdf, plan.layout.dpi) if pdf is not None else None
    for sheet, path in zip(plan, paths):
        sheet.path = save_png(sheet.image, path, plan.layout.dpi)
        if writer is not None:
            writer.add(sheet.image)
        if not keep_images:
            sheet.image = None
        res.sheets.append(sheet)
    if writer is not None:
        res.pdf = writer.close()
    return res
