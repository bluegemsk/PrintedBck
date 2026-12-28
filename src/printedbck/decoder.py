"""Decoder: scanned sheets -> geometry -> modules -> RS/CRC -> payload -> original file."""
from __future__ import annotations

import hashlib
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import pipeline
from .constants import COMPRESSION_NAMES, PROFILE_NAMES
from .detect import (DetectionError, fiducial_levels, find_fiducials, homography_from_fiducials,
                     module_scale, orientation_candidates, refine_with_markers, rotation_degrees,
                     sample_grid, threshold, to_gray)
from .encoder import block_crcs, data_labels
from .header import SheetHeader, decode_header_block
from .layout import CRC_BYTES, PROFILES, Layout
from .prng import keystream, permutation
from .rs import RSCodec

_BASE = Layout(600, 4)  # fixed geometry (fiducials, header) is identical for every profile


class DecodeError(Exception):
    pass


class MissingSheetsError(DecodeError):
    def __init__(self, message: str, missing: list, total: int):
        super().__init__(message)
        self.missing = missing          # 1-based sheet numbers
        self.total = total


class PasswordError(DecodeError):
    pass


@dataclass
class PageReport:
    source: str
    sheet: int = 0                 # 1-based
    total: int = 0
    rotation: float = 0.0
    markers_found: int = 0
    markers_total: int = 0
    codewords: int = 0
    codewords_with_errors: int = 0
    corrected_bytes: int = 0
    max_errors_in_codeword: int = 0
    failed_blocks: int = 0
    header_copy: object = None
    header_corrected: int = 0
    seconds: float = 0.0

    def line(self) -> str:
        return (f"{self.source}: sheet {self.sheet}/{self.total}, rotation {self.rotation:.1f} deg, "
                f"sync markers {self.markers_found}/{self.markers_total}, codewords {self.codewords}, "
                f"corrected {self.corrected_bytes} byte errors in {self.codewords_with_errors} codewords "
                f"(max {self.max_errors_in_codeword}/codeword), failed blocks {self.failed_blocks}, "
                f"header copy {self.header_copy} ({self.header_corrected} fixes), {self.seconds:.2f}s")


@dataclass
class PageDecode:
    header: SheetHeader
    blocks: np.ndarray        # (codewords, k - 4) payload bytes
    ok: np.ndarray            # (codewords,) bool
    report: PageReport


@dataclass
class DecodeResult:
    data: bytes
    header: SheetHeader
    sha256: str
    pages: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    @property
    def filename(self) -> str:
        return self.header.filename


def _locate(gray: np.ndarray):
    try:
        return _locate_header(gray)
    except DetectionError as exc:  # no / ambiguous fiducials: a page problem, not a bug
        raise DecodeError(str(exc)) from exc


def _locate_header(gray: np.ndarray):
    fids = find_fiducials(gray)
    orders = orientation_candidates(fids)
    H0 = homography_from_fiducials(_BASE, orders[0])
    s_hdr = module_scale(H0, _BASE, _BASE.header_module)
    blur = cv2.GaussianBlur(gray, (0, 0), max(0.6, 0.3 * s_hdr))
    hx, hy = _BASE.header_centers()

    def try_header(H):
        lo, hi = fiducial_levels(blur, H, _BASE)
        bits = threshold(sample_grid(blur, H, hx, hy), lo, hi, 25)
        hdr, info = decode_header_block(bits)
        return hdr, info, (lo, hi)

    for order in orders:
        H = homography_from_fiducials(_BASE, order)
        hdr, info, levels = try_header(H)
        if hdr is not None:
            return hdr, info, H, order, levels
    # Fallback: refine geometry with the sync grid of each built-in profile first.
    for order in orders:
        H = homography_from_fiducials(_BASE, order)
        for mp in sorted(set(PROFILES.values())):
            lay = Layout(600, mp)
            try:
                H2, _, found, _ = refine_with_markers(blur, H, lay)
            except cv2.error:
                continue
            if found < 0.3 * lay.n_markers:
                continue
            hdr, info, levels = try_header(H2)
            if hdr is not None:
                return hdr, info, H2, order, levels
    raise DecodeError("machine-readable header could not be decoded")


#: Errors that make one input unreadable without making the others unusable.
LOAD_ERRORS = (DecodeError, OSError, Image.DecompressionBombError)


def _open_frame(path: Path, n: int):
    """Open path, go to frame n and return (frame count, grey array).

    Pillow warns above Image.MAX_IMAGE_PIXELS (~89 MP) and refuses twice that.  A4 at
    1200 DPI is ~139 MP, so the warning is silenced here (locally, never globally); images
    beyond Pillow's hard limit raise a DecodeError with a hint instead of a traceback.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(path) as im:
                count = getattr(im, "n_frames", 1)
                if n:
                    im.seek(n)
                return count, _pil_gray(im)
    except Image.DecompressionBombError as exc:
        raise DecodeError(f"image too large to load safely ({exc}); crop the scan to the sheet or "
                          f"scan at a lower resolution (600-1200 DPI is enough)") from exc


def _load(item, label=None):
    """Yield (label, grey array) for a path (every frame of a multi-page TIFF), PIL image or array.

    Only one frame is held in memory at a time.
    """
    if isinstance(item, (str, Path)):
        path = Path(item)
        count, gray = _open_frame(path, 0)
        for n in range(count):
            if n:
                _, gray = _open_frame(path, n)
            yield (path.name if count == 1 else f"{path.name}[{n}]"), gray
            gray = None
    elif isinstance(item, Image.Image):
        count = getattr(item, "n_frames", 1)
        base = label or "<image>"
        for n in range(count):
            if count > 1:
                item.seek(n)
            yield (base if count == 1 else f"{base}[{n}]"), _pil_gray(item)
    else:
        yield label or "<array>", to_gray(item)


def _item_label(item, label=None) -> str:
    if isinstance(item, (str, Path)):
        return Path(item).name or str(item)
    return label or ("<image>" if isinstance(item, Image.Image) else "<array>")


def iter_frames(item, label=None):
    """Yield (label, grey array | None, error message | None) for every frame of item.

    Unreadable inputs (missing file, not an image, too large) yield one entry with an
    error instead of raising, so that a batch can go on with the remaining scans.
    """
    gen = _load(item, label)
    while True:
        try:
            name, gray = next(gen)
        except StopIteration:
            return
        except LOAD_ERRORS as exc:
            yield _item_label(item, label), None, str(exc) or type(exc).__name__
            return
        yield name, gray, None


def _pil_gray(im: Image.Image) -> np.ndarray:
    if im.mode in ("I;16", "I;16B", "I;16L", "I"):
        a = np.asarray(im, dtype=np.float64)
        top = 65535.0 if a.max() > 255 else 255.0
        return np.clip(a * (255.0 / top), 0, 255).astype(np.uint8)
    return np.asarray(im.convert("L"), dtype=np.uint8).copy()


def _header_of(gray: np.ndarray) -> tuple:
    hdr, info, _, order, _ = _locate(gray)
    return hdr, dict(info, rotation=rotation_degrees(order))


@dataclass
class HeaderReport:
    source: str                          # file name, with [n] for frames of a multi-page file
    header: SheetHeader | None = None
    info: dict | None = None
    error: str | None = None


def read_headers(image) -> list:
    """Decode the header of every page/frame of image: list of HeaderReport (never raises
    for unreadable pages; their error is reported instead)."""
    out = []
    for label, gray, err in iter_frames(image):
        if err is not None:
            out.append(HeaderReport(label, error=err))
            continue
        try:
            hdr, info = _header_of(gray)
        except DecodeError as exc:
            out.append(HeaderReport(label, error=str(exc)))
            continue
        out.append(HeaderReport(label, hdr, info))
    return out


def read_header(image) -> tuple:
    """Decode only the machine-readable header of one sheet: (SheetHeader, info dict).

    For a multi-page file this is the first page; use read_headers() for all of them.
    Raises DecodeError if the image cannot be read or has no decodable header.
    """
    for label, gray, err in iter_frames(image):
        if err is not None:
            raise DecodeError(f"{label}: {err}")
        return _header_of(gray)
    raise DecodeError("no image")


def decode_page(image, source: str | None = None) -> PageDecode:
    t0 = time.perf_counter()
    gray = to_gray(image)
    hdr, hinfo, H600, order, (lo, hi) = _locate(gray)
    lay = Layout(hdr.dpi, hdr.module_px, hdr.sync_spacing)
    if (lay.cols, lay.rows, lay.grid_x0, lay.grid_y0) != (hdr.grid_cols, hdr.grid_rows, hdr.grid_x0, hdr.grid_y0):
        raise DecodeError("grid geometry in header does not match this decoder version")
    s = 600.0 / lay.dpi
    A = np.array([[s, 0, 0.5 * s - 0.5], [0, s, 0.5 * s - 0.5], [0, 0, 1.0]])
    H = H600 @ A
    s_img = module_scale(H, lay, lay.module_px)
    blur = cv2.GaussianBlur(gray, (0, 0), max(0.5, 0.3 * s_img))
    H2, fld, found, total = refine_with_markers(blur, H, lay)
    xs, ys = lay.module_centers()
    values = sample_grid(blur, H2, xs, ys, fld)
    bits = threshold(values, lo, hi, 25).reshape(-1)[lay.data_index[:lay.n_slots * 8]]
    perm_label, white_label = data_labels(lay.n_slots)
    slots = np.packbits(bits) ^ keystream(white_label, lay.n_slots)
    stream = slots[permutation(perm_label, lay.n_slots)]
    n, k, ncw = hdr.ecc_n, hdr.ecc_k, hdr.n_codewords
    if ncw * n > lay.n_slots or n != 255:
        raise DecodeError("inconsistent ECC parameters in header")
    data, nerr, rs_ok = RSCodec(n - k, n).decode(stream[:ncw * n].reshape(ncw, n))
    blocks = np.ascontiguousarray(data[:, :k - CRC_BYTES])
    crc = data[:, k - CRC_BYTES:].astype(np.uint32)
    got = (crc[:, 0] << 24) | (crc[:, 1] << 16) | (crc[:, 2] << 8) | crc[:, 3]
    ok = rs_ok & (got == block_crcs(hdr.sheet_index, blocks))
    rep = PageReport(
        source=source or "<array>", sheet=hdr.sheet_index + 1, total=hdr.total_sheets,
        rotation=rotation_degrees(order), markers_found=found, markers_total=total, codewords=ncw,
        codewords_with_errors=int((nerr > 0).sum()), corrected_bytes=int(nerr[ok].sum()),
        max_errors_in_codeword=int(nerr.max()) if ncw else 0, failed_blocks=int((~ok).sum()),
        header_copy=hinfo.get("copy"), header_corrected=int(hinfo.get("corrected", 0)),
        seconds=time.perf_counter() - t0,
    )
    return PageDecode(hdr, blocks, ok, rep)


def decode_images(images, password: str | None = None, log=None) -> DecodeResult:
    """Decode sheets given as paths / PIL images / arrays, in any order and orientation."""
    pages, errors = [], []
    for item in images:
        for label, gray, err in iter_frames(item):
            if err is not None:
                errors.append((label, err))
                if log:
                    log(f"{label}: ERROR {err}")
                continue
            try:
                pd = decode_page(gray, source=label)
            except DecodeError as exc:
                errors.append((label, str(exc)))
                if log:
                    log(f"{label}: ERROR {exc}")
                continue
            pages.append(pd)
            if log:
                log(pd.report.line())
    if not pages:
        raise DecodeError("no sheet could be decoded" + "".join(f"\n  {s}: {e}" for s, e in errors))
    ids = {p.header.file_id for p in pages}
    if len(ids) > 1:
        names = sorted({f"{p.header.filename} ({p.header.file_id.hex()[:8]})" for p in pages})
        raise DecodeError("scans belong to different backups: " + ", ".join(names))
    ref = pages[0].header
    total = ref.total_sheets
    merged = {}
    for p in pages:
        i = p.header.sheet_index
        if i not in merged:
            merged[i] = [p.header, p.blocks.copy(), p.ok.copy()]
        else:  # combine duplicate scans of the same sheet block by block
            _, blocks, ok = merged[i]
            take = p.ok & ~ok
            blocks[take] = p.blocks[take]
            ok |= p.ok
    missing = [i + 1 for i in range(total) if i not in merged]
    if missing:
        raise MissingSheetsError(
            f"missing sheet(s) {', '.join(map(str, missing))} of {total} for '{ref.filename}'; "
            f"scan them and decode again", missing, total)
    damaged = {i + 1: int((~ok).sum()) for i, (_, _, ok) in merged.items() if not ok.all()}
    if damaged:
        detail = ", ".join(f"sheet {s}: {n} block(s)" for s, n in sorted(damaged.items()))
        raise DecodeError(f"unrecoverable blocks ({detail}); rescan these sheets at higher resolution "
                          f"or add another scan of them")
    payload = bytearray(ref.payload_size)
    for i, (h, blocks, _) in sorted(merged.items()):
        chunk = blocks.reshape(-1)[:h.chunk_length].tobytes()
        if hashlib.sha256(chunk).digest() != h.chunk_sha256:
            raise DecodeError(f"sheet {i + 1}: data SHA-256 mismatch")
        payload[h.chunk_offset:h.chunk_offset + h.chunk_length] = chunk
    payload = bytes(payload)
    if ref.encrypted:
        if not password:
            raise PasswordError("backup is encrypted: a password is required")
        try:
            payload = pipeline.decrypt(payload, password, ref.salt, ref.nonce, ref.kdf_iterations, ref.file_id)
        except pipeline.CryptoError as exc:
            raise PasswordError(str(exc)) from None
    data = pipeline.decompress(payload, ref.compression, ref.original_size)
    digest = hashlib.sha256(data).digest()
    if digest != ref.file_sha256 or len(data) != ref.original_size:
        raise DecodeError("file SHA-256 mismatch after reassembly")
    return DecodeResult(data=data, header=ref, sha256=digest.hex(), pages=[p.report for p in pages], errors=errors)


def decode_files(paths, out_file, password: str | None = None, log=None) -> DecodeResult:
    res = decode_images([Path(p) for p in paths], password=password, log=log)
    Path(out_file).write_bytes(res.data)
    return res


def describe_header(h: SheetHeader) -> str:
    import datetime as _dt
    ts = _dt.datetime.fromtimestamp(h.timestamp, _dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return "\n".join([
        f"format version   : {h.version}",
        f"file name        : {h.filename}",
        f"file id          : {h.file_id.hex()}",
        f"sheet            : {h.sheet_index + 1} / {h.total_sheets}",
        f"created          : {ts}",
        f"original size    : {h.original_size:,} B",
        f"payload size     : {h.payload_size:,} B",
        f"file SHA-256     : {h.file_sha256.hex()}",
        f"chunk            : offset {h.chunk_offset:,}, length {h.chunk_length:,} B",
        f"chunk SHA-256    : {h.chunk_sha256.hex()}",
        f"compression      : {COMPRESSION_NAMES.get(h.compression, h.compression)}",
        f"encryption       : {'AES-256-GCM, PBKDF2-HMAC-SHA256 x' + str(h.kdf_iterations) if h.encrypted else 'none'}",
        f"ECC              : RS({h.ecc_n},{h.ecc_k}) x {h.n_codewords} codewords + CRC-32 per block",
        f"profile / module : {PROFILE_NAMES.get(h.profile, h.profile)}, {h.module_px} px @ {h.dpi} DPI, "
        f"grid {h.grid_cols} x {h.grid_rows}, sync every {h.sync_spacing} modules",
    ])
