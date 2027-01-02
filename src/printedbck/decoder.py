"""Decoder: scanned sheets -> geometry -> modules -> RS/CRC -> payload -> original file."""
from __future__ import annotations

import errno
import hashlib
import os
import shutil
import struct
import tempfile
import time
import warnings
from contextlib import contextmanager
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
    retried_blocks: int = 0        # blocks that only a retry could read: the sheet is near its limit

    def line(self) -> str:
        retried = f", MARGINAL: {self.retried_blocks} blocks needed a retry" if self.retried_blocks else ""
        return (f"{self.source}: sheet {self.sheet}/{self.total}, rotation {self.rotation:.1f} deg, "
                f"sync markers {self.markers_found}/{self.markers_total}, codewords {self.codewords}, "
                f"corrected {self.corrected_bytes} byte errors in {self.codewords_with_errors} codewords "
                f"(max {self.max_errors_in_codeword}/codeword), failed blocks {self.failed_blocks}, "
                f"header copy {self.header_copy} ({self.header_corrected} fixes), {self.seconds:.2f}s{retried}")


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


def check_header(h: SheetHeader) -> None:
    """Reject header values that no encoder writes (faulty or hostile software).

    The header CRC only proves that the scan was read correctly, not that the values are
    sane, so they are checked before they size any array or allocation.  Raises DecodeError,
    which makes only this sheet unusable.
    """
    bad = []
    if not 150 <= h.dpi <= 2400:
        bad.append(f"dpi {h.dpi} (must be 150-2400)")
    if not 1 <= h.module_px <= 64:
        bad.append(f"module size {h.module_px} px (must be 1-64)")
    if not 8 <= h.sync_spacing <= 255:
        bad.append(f"sync spacing {h.sync_spacing} (must be 8-255)")
    if not 4 < h.ecc_k < h.ecc_n <= 255:
        bad.append(f"ECC RS({h.ecc_n},{h.ecc_k}) (need {CRC_BYTES} < k < n <= 255)")
    elif h.ecc_n != 255:
        bad.append(f"ECC code length {h.ecc_n} (this decoder reads RS(255,k))")
    if h.total_sheets < 1 or not 0 <= h.sheet_index < h.total_sheets:
        bad.append(f"sheet {h.sheet_index + 1} of {h.total_sheets}")
    if h.compression not in COMPRESSION_NAMES:
        bad.append(f"unknown compression id {h.compression}")
    if h.n_codewords < 1:
        bad.append("no codewords")
    if h.encrypted and h.kdf_iterations < 1:
        bad.append("encrypted without KDF iterations")
    if not bad:
        sheet_cap = h.n_codewords * (h.ecc_k - CRC_BYTES)
        if h.chunk_length > sheet_cap:
            bad.append(f"chunk length {h.chunk_length:,} B exceeds the sheet capacity {sheet_cap:,} B")
        if h.payload_size > h.total_sheets * sheet_cap:
            bad.append(f"payload size {h.payload_size:,} B exceeds {h.total_sheets} x {sheet_cap:,} B")
        if h.chunk_offset + h.chunk_length > h.payload_size:
            bad.append(f"chunk {h.chunk_offset:,}+{h.chunk_length:,} lies outside the payload "
                       f"({h.payload_size:,} B)")
    if bad:
        raise DecodeError("invalid sheet header: " + "; ".join(bad))


def _locate(gray: np.ndarray):
    try:
        found = _locate_header(gray)
    except DetectionError as exc:  # no / ambiguous fiducials: a page problem, not a bug
        raise DecodeError(str(exc)) from exc
    except cv2.error as exc:
        raise DecodeError(f"image could not be processed: {exc}") from exc
    check_header(found[0])
    return found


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


#: Errors that make one input (or one frame of it) unreadable without making the others
#: unusable.  Damaged image files raise a variety of these from Pillow and its codecs.
LOAD_ERRORS = (DecodeError, OSError, ValueError, EOFError, SyntaxError, struct.error, LookupError,
               TypeError, Image.DecompressionBombError)


@contextmanager
def _quiet_pillow():
    """Hide Pillow's own warnings about damaged files; real problems still raise."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        warnings.filterwarnings("ignore", category=UserWarning, module=r"PIL\.")
        yield


@contextmanager
def _quiet_open(path: Path):
    """Image.open(path) without the DecompressionBombWarning.

    Pillow warns above Image.MAX_IMAGE_PIXELS (~89 MP) and refuses twice that.  A4 at
    1200 DPI is ~139 MP, so the warning is silenced here (locally, never globally); images
    beyond Pillow's hard limit raise a DecodeError with a hint instead of a traceback.
    """
    with _quiet_pillow(), Image.open(path) as im:
        yield im


def _too_large(exc) -> DecodeError:
    return DecodeError(f"image too large to load safely ({exc}); crop the scan to the sheet or "
                       f"scan at a lower resolution (600-1200 DPI is enough)")


def _count_frames(im: Image.Image) -> int:
    """Number of frames of an opened image.  Counting visits every page, so a structurally
    damaged later page makes it fail; then count the pages up to (and including) the first
    bad one, so that the good pages before it are still read and the bad one is reported."""
    try:
        return max(1, int(getattr(im, "n_frames", 1)))
    except Image.DecompressionBombError:
        raise
    except LOAD_ERRORS:  # page list is damaged: count up to the first bad page
        n = 0
        try:
            while True:
                im.seek(n)
                n += 1
        except Image.DecompressionBombError:
            raise
        except LOAD_ERRORS:
            return n + 1


def _frame_count(path: Path) -> int:
    """Number of frames (pages) in an image file, read before any page is decoded."""
    try:
        with _quiet_open(path) as im:
            return _count_frames(im)
    except Image.DecompressionBombError as exc:
        raise _too_large(exc) from exc


def _open_frame(path: Path, n: int) -> np.ndarray:
    """Open path, go to frame n and return it as a grey array (file reopened per frame, so a
    damaged frame cannot leave the decoder in a broken state for the following ones)."""
    try:
        with _quiet_open(path) as im:
            if n:
                im.seek(n)
            return _pil_gray(im)
    except Image.DecompressionBombError as exc:
        raise _too_large(exc) from exc


def _err(exc) -> str:
    return str(exc) or type(exc).__name__


def _item_label(item, label=None) -> str:
    if isinstance(item, (str, Path)):
        return Path(item).name or str(item)
    return label or ("<image>" if isinstance(item, Image.Image) else "<array>")


def iter_frames(item, label=None):
    """Yield (label, grey array | None, error message | None) for every frame of item: a path
    (every page of a multi-page TIFF), a PIL image or an array.

    Errors are reported per frame instead of raised, so that a batch can go on: a file that
    cannot be opened at all (missing, not an image, too large) yields one error entry; a
    damaged page n of a multi-page file yields an error labelled 'name[n]' and the following
    pages are still read.  Only one frame is held in memory at a time.
    """
    if isinstance(item, (str, Path)):
        path = Path(item)
        try:
            count = _frame_count(path)
        except LOAD_ERRORS as exc:
            yield _item_label(item, label), None, _err(exc)
            return
        for n in range(count):
            name = path.name if count == 1 else f"{path.name}[{n}]"
            try:
                gray = _open_frame(path, n)
            except LOAD_ERRORS as exc:
                yield name, None, _err(exc)
                continue
            yield name, gray, None
            gray = None
    elif isinstance(item, Image.Image):
        base = label or "<image>"
        try:
            with _quiet_pillow():
                count = _count_frames(item)
        except Image.DecompressionBombError as exc:
            yield base, None, _err(_too_large(exc))
            return
        except LOAD_ERRORS as exc:
            yield base, None, _err(exc)
            return
        for n in range(count):
            name = base if count == 1 else f"{base}[{n}]"
            try:
                with _quiet_pillow():
                    if count > 1:
                        item.seek(n)
                    gray = _pil_gray(item)
            except LOAD_ERRORS as exc:
                yield name, None, _err(exc)
                continue
            yield name, gray, None
    else:
        name = label or "<array>"
        try:
            gray = to_gray(item)
        except LOAD_ERRORS as exc:
            yield name, None, _err(exc)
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
    try:
        gray = to_gray(image)
    except DetectionError as exc:
        raise DecodeError(str(exc)) from exc
    try:
        return _decode_page(gray, source, t0)
    except cv2.error as exc:
        raise DecodeError(f"image could not be processed: {exc}") from exc


def _decode_page(gray: np.ndarray, source, t0: float) -> PageDecode:
    hdr, hinfo, H600, order, (lo, hi) = _locate(gray)
    try:
        lay = Layout(hdr.dpi, hdr.module_px, hdr.sync_spacing)
    except ValueError as exc:
        raise DecodeError(f"invalid sheet header: {exc}") from exc
    if (lay.cols, lay.rows, lay.grid_x0, lay.grid_y0) != (hdr.grid_cols, hdr.grid_rows, hdr.grid_x0, hdr.grid_y0):
        raise DecodeError("grid geometry in header does not match this decoder version")
    s = 600.0 / lay.dpi
    A = np.array([[s, 0, 0.5 * s - 0.5], [0, s, 0.5 * s - 0.5], [0, 0, 1.0]])
    H = H600 @ A
    s_img = module_scale(H, lay, lay.module_px)
    n, k, ncw = hdr.ecc_n, hdr.ecc_k, hdr.n_codewords
    if ncw * n > lay.n_slots or n != 255:
        raise DecodeError("inconsistent ECC parameters in header")
    perm_label, white_label = data_labels(lay.n_slots)
    codec = RSCodec(n - k, n)

    def attempt(sigma, balanced=False):
        blur = cv2.GaussianBlur(gray, (0, 0), sigma)
        H2, fld, found, total = refine_with_markers(blur, H, lay)
        xs, ys = lay.module_centers()
        values = sample_grid(blur, H2, xs, ys, fld)
        bits = threshold(values, lo, hi, 101 if balanced else 25, balanced).reshape(-1)[lay.data_index[:lay.n_slots * 8]]
        slots = np.packbits(bits) ^ keystream(white_label, lay.n_slots)
        stream = slots[permutation(perm_label, lay.n_slots)]
        data, nerr, rs_ok = codec.decode(stream[:ncw * n].reshape(ncw, n))
        blocks = np.ascontiguousarray(data[:, :k - CRC_BYTES])
        crc = data[:, k - CRC_BYTES:].astype(np.uint32)
        got = (crc[:, 0] << 24) | (crc[:, 1] << 16) | (crc[:, 2] << 8) | crc[:, 3]
        return blocks, rs_ok & (got == block_crcs(hdr.sheet_index, blocks)), nerr, found, total

    blocks, ok, nerr, found, total = attempt(max(0.5, 0.3 * s_img))
    first_failed = int((~ok).sum())
    half = max(0.3, 0.15 * s_img)
    # Toner spread closes small white gaps: retry failed blocks with less smoothing, then with a
    # threshold balanced so that half of the (whitened) modules are black.
    for sigma, balanced in ((half, False), (half, True), (max(0.3, 0.05 * s_img), True)):
        if ok.all():
            break
        blocks2, ok2, nerr2, found2, _ = attempt(sigma, balanced)
        take = ok2 & ~ok
        blocks[take], nerr[take] = blocks2[take], nerr2[take]
        ok |= ok2
        found = max(found, found2)
    rep = PageReport(
        source=source or "<array>", sheet=hdr.sheet_index + 1, total=hdr.total_sheets,
        rotation=rotation_degrees(order), markers_found=found, markers_total=total, codewords=ncw,
        codewords_with_errors=int((nerr > 0).sum()), corrected_bytes=int(nerr[ok].sum()),
        max_errors_in_codeword=int(nerr.max()) if ncw else 0, failed_blocks=int((~ok).sum()),
        header_copy=hinfo.get("copy"), header_corrected=int(hinfo.get("corrected", 0)),
        seconds=time.perf_counter() - t0, retried_blocks=first_failed - int((~ok).sum()),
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
    key = ("total_sheets", "payload_size", "original_size", "file_sha256", "compression", "encrypted",
           "salt", "nonce", "kdf_iterations")
    if any(tuple(getattr(p.header, a) for a in key) != tuple(getattr(ref, a) for a in key) for p in pages):
        raise DecodeError(f"sheets of '{ref.filename}' have contradicting headers (same file id, different "
                          f"backup parameters)")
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
    try:
        data = pipeline.decompress(payload, ref.compression, ref.original_size)
    except (pipeline.DecompressError, OSError, EOFError, ValueError, MemoryError) as exc:
        method = COMPRESSION_NAMES.get(ref.compression, ref.compression)
        raise DecodeError(f"payload could not be decompressed ({method}): {_err(exc)}") from exc
    digest = hashlib.sha256(data).digest()
    if digest != ref.file_sha256 or len(data) != ref.original_size:
        raise DecodeError("file SHA-256 mismatch after reassembly")
    return DecodeResult(data=data, header=ref, sha256=digest.hex(), pages=[p.report for p in pages], errors=errors)


def _write_output(out: Path, data: bytes) -> None:
    """Write completely or not at all: an existing file is replaced only after the new
    content has been written in full.

    The data goes to a temporary file in the same directory, which is then renamed over the
    target, so a failure (disk full, interrupted) leaves an existing file as it was and no
    partial file behind.  Permissions of an existing file are kept, a new file gets the
    permissions a normal open() would give (0666 masked by the umask), and a symbolic link
    stays a link: its target is replaced.  Non-regular files such as /dev/stdout are written
    directly.
    """
    out = Path(out)
    if out.exists() and not out.is_file():  # e.g. /dev/stdout
        out.write_bytes(data)
        return
    target = out.resolve()  # keep symbolic links
    if target.exists() and not os.access(target, os.W_OK):  # a rename would bypass write protection
        raise PermissionError(errno.EACCES, "output file is write-protected", str(out))
    try:
        fd, tmp = tempfile.mkstemp(prefix=".printedbck-", dir=target.parent)
    except PermissionError as exc:
        raise PermissionError(exc.errno, "no permission to create files in the output directory",
                              str(target.parent)) from exc
    try:
        with os.fdopen(fd, "wb") as f:
            fd = None  # owned by the file object now
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            if target.exists():
                shutil.copymode(target, tmp)
            else:
                umask = os.umask(0)
                os.umask(umask)
                os.chmod(tmp, 0o666 & ~umask)
        except OSError:  # file systems without Unix permissions (USB sticks, network shares)
            pass
        os.replace(tmp, target)
    except BaseException:
        if fd is not None:  # fdopen itself failed
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp)
        except OSError:  # never mask the original write error
            pass
        raise


def decode_files(paths, out_file, password: str | None = None, log=None) -> DecodeResult:
    res = decode_images([Path(p) for p in paths], password=password, log=log)
    _write_output(Path(out_file), res.data)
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
