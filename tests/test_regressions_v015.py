"""Regression tests for the findings of the v0.1.4 test report (J1-J5)."""
import errno
import os
import stat
import struct
import zlib

import cv2
import numpy as np
import pytest

from printedbck import decode_files, decode_images, encode_bytes
from printedbck import decoder
from printedbck.detect import find_fiducials
from printedbck.header import HEADER_BYTES, SheetHeader
from printedbck.render import save_png

from conftest import run_cli, sha

EVIL_NAME = "\x1b[2Jevil\r\n.txt"


def _pages(profile):
    size, seed = (150_000, 42) if profile == "reliable" else (270_000, 7)
    data = np.random.default_rng(seed).integers(0, 256, size, dtype=np.uint8).tobytes()
    backup = encode_bytes(data, "random.bin", profile=profile, timestamp=1_798_000_000)
    assert backup.total_sheets == 1
    return data, backup


def _assert_restored(data, img):
    res = decode_images([img])
    assert res.data == data
    assert res.sha256 == sha(data)
    return res


def _blur_sigmas(monkeypatch):
    """Record Gaussian sigma values used on full-page images (header ~2.4, data pass, retry)."""
    seen = []
    real = cv2.GaussianBlur

    def spy(src, ksize, sigma, *a, **kw):
        if getattr(src, "ndim", 0) == 2 and src.shape[0] > 3000:
            seen.append(round(float(sigma), 3))
        return real(src, ksize, sigma, *a, **kw)

    monkeypatch.setattr(cv2, "GaussianBlur", spy)
    monkeypatch.setattr(decoder.cv2, "GaussianBlur", spy)
    return seen


# --------------------------------------------------------------------------- J1 toner spread
@pytest.mark.parametrize("profile", ["reliable", "high-density"])
@pytest.mark.parametrize("grow", [True, False], ids=["spread", "thin"])
def test_j1_toner_spread_one_pixel_decodes(profile, grow, monkeypatch):
    """1 px growth (spread) or shrinkage (thin toner) of black on every edge at 600 DPI."""
    data, backup = _pages(profile)
    kernel = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    img = cv2.erode(backup.images[0], kernel) if grow else cv2.dilate(backup.images[0], kernel)
    seen = _blur_sigmas(monkeypatch)
    _assert_restored(data, img)
    if profile == "high-density" or grow:
        # the normal 0.3-module pass is not enough here: the half-smoothing retry must run
        assert len(seen) >= 3, seen


def test_j1_high_density_four_percent_dust_still_decodes(monkeypatch):
    """The normal 0.3-module smoothing pass is kept: 4 % random dust on high-density is fine."""
    data, backup = _pages("high-density")
    img = backup.images[0].copy()
    rng = np.random.default_rng(123)
    mask = rng.random(img.shape) < 0.04
    img[mask] = 255 - img[mask]
    _assert_restored(data, img)


# --------------------------------------------------------------------------- J2 streak through fiducials
@pytest.mark.parametrize("profile", ["reliable", "high-density"])
@pytest.mark.parametrize("side", ["left", "right"])
def test_j2_three_pixel_streak_through_corner_fiducials(profile, side):
    data, backup = _pages(profile)
    centers = backup.layout.fiducial_centers()
    cx = centers[0][0] if side == "left" else centers[1][0]
    img = backup.images[0].copy()
    # 3 px black vertical line, offset from the exact centre: on v0.1.4 this lost the two marks
    x0 = int(round(cx + 12)) - 1
    img[:, x0:x0 + 3] = 0
    assert len(find_fiducials(img)) == 4
    _assert_restored(data, img)


# --------------------------------------------------------------------------- J3 atomic output
class _PartialWriter:
    def __init__(self, fh):
        self._fh = fh

    def __enter__(self):
        self._fh.__enter__()
        return self

    def __exit__(self, *exc):
        return self._fh.__exit__(*exc)

    def write(self, data):
        self._fh.write(data[: max(1, len(data) // 3)])
        self._fh.flush()
        raise OSError(errno.ENOSPC, "No space left on device")

    def flush(self):
        self._fh.flush()

    def fileno(self):
        return self._fh.fileno()


def _fail_writes(monkeypatch):
    real = os.fdopen

    def fdopen(fd, *a, **kw):
        return _PartialWriter(real(fd, *a, **kw))

    monkeypatch.setattr(os, "fdopen", fdopen)


def _temps(directory):
    return sorted(p.name for p in directory.iterdir() if p.name.startswith(".printedbck-"))


@pytest.fixture(scope="module")
def small_sheet(tmp_path_factory):
    d = tmp_path_factory.mktemp("j3")
    data = os.urandom(4000) + b"PrintedBck " * 200
    backup = encode_bytes(data, "j3.bin", timestamp=1_798_000_000)
    assert backup.total_sheets == 1
    sheet = save_png(backup.images[0], d / "sheet.png", 600)
    return data, sheet


def test_j3_cli_failed_write_keeps_existing_file(small_sheet, tmp_path, monkeypatch):
    data, sheet = small_sheet
    out = tmp_path / "existing.bin"
    out.write_bytes(b"previous content")
    os.chmod(out, 0o640)
    _fail_writes(monkeypatch)
    from printedbck.cli import main
    rc = main(["decode", str(sheet), "-o", str(out)])
    assert rc == 2
    assert out.read_bytes() == b"previous content"
    assert stat.S_IMODE(out.stat().st_mode) == 0o640
    assert _temps(tmp_path) == []


def test_j3_api_failed_write_keeps_existing_file(small_sheet, tmp_path, monkeypatch):
    data, sheet = small_sheet
    out = tmp_path / "existing.bin"
    out.write_bytes(b"previous content")
    os.chmod(out, 0o600)
    _fail_writes(monkeypatch)
    with pytest.raises(OSError, match="No space left"):
        decode_files([sheet], out)
    assert out.read_bytes() == b"previous content"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert _temps(tmp_path) == []


def test_j3_cleanup_failure_does_not_mask_write_error(small_sheet, tmp_path, monkeypatch):
    _, sheet = small_sheet
    out = tmp_path / "existing.bin"
    out.write_bytes(b"previous content")
    _fail_writes(monkeypatch)

    def bad_unlink(path):
        raise OSError(errno.EACCES, "cannot remove temp")

    monkeypatch.setattr(decoder.os, "unlink", bad_unlink)
    with pytest.raises(OSError, match="No space left"):
        decode_files([sheet], out)
    assert out.read_bytes() == b"previous content"


@pytest.mark.parametrize("via", ["cli", "api"])
def test_j3_write_through_symlink_keeps_link(small_sheet, tmp_path, via):
    data, sheet = small_sheet
    target = tmp_path / "real.bin"
    target.write_bytes(b"old")
    os.chmod(target, 0o640)
    link = tmp_path / "link.bin"
    link.symlink_to(target.name)
    if via == "cli":
        r = run_cli("decode", sheet, "-o", link)
        assert r.returncode == 0, r.stderr
    else:
        decode_files([sheet], link)
    assert link.is_symlink()
    assert os.readlink(link) == target.name
    assert target.read_bytes() == data
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert _temps(tmp_path) == []


def test_j3_new_file_gets_umask_permissions(small_sheet, tmp_path):
    data, sheet = small_sheet
    out = tmp_path / "new.bin"
    old = os.umask(0o027)
    try:
        decode_files([sheet], out)
    finally:
        os.umask(old)
    assert out.read_bytes() == data
    assert stat.S_IMODE(out.stat().st_mode) == 0o640
    assert _temps(tmp_path) == []


def test_j3_missing_parent_directory_raises(small_sheet, tmp_path):
    _, sheet = small_sheet
    with pytest.raises(FileNotFoundError):
        decode_files([sheet], tmp_path / "missing" / "out.bin")


def test_j3_dev_stdout_still_receives_data(small_sheet):
    data, sheet = small_sheet
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-m", "printedbck", "decode", str(sheet), "-o", "/dev/stdout"],
                       capture_output=True, timeout=300)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith(data)
    assert b"SHA-256" in r.stdout[len(data):]


# --------------------------------------------------------------------------- J5 control characters
def _evil_pack(monkeypatch):
    original = SheetHeader.pack

    def pack(self):
        raw = bytearray(original(self))
        name = EVIL_NAME.encode("latin-1")
        raw[178] = len(name)
        raw[179:227] = name.ljust(48, b"\0")
        body = bytes(raw[:HEADER_BYTES - 4])
        raw[HEADER_BYTES - 4:] = struct.pack(">I", zlib.crc32(body))
        return bytes(raw)

    monkeypatch.setattr(SheetHeader, "pack", pack)


def _controls(text: str) -> list:
    return [c for c in text if not c.isprintable()]


def test_j5_control_characters_in_stored_name_are_cleaned(tmp_path, monkeypatch):
    data = os.urandom(3000)
    _evil_pack(monkeypatch)
    backup = encode_bytes(data, "plain.txt", timestamp=1_798_000_000)
    assert backup.total_sheets == 1
    img = backup.images[0]
    res = decode_images([img])
    assert res.data == data
    assert _controls(res.filename) == []
    assert "\x1b" not in res.filename and "\r" not in res.filename and "\n" not in res.filename
    assert res.filename == "_[2Jevil__.txt"
    sheet = save_png(img, tmp_path / "evil.png", 600)

    info = run_cli("info", "--page", sheet)
    assert info.returncode == 0, info.stderr
    assert "\x1b" not in info.stdout and "\x1b" not in info.stderr
    assert "\r" not in info.stdout

    outdir = tmp_path / "restored"
    outdir.mkdir()
    dec = run_cli("decode", sheet, "-o", str(outdir) + "/")
    assert dec.returncode == 0, dec.stderr
    assert "\x1b" not in dec.stdout and "\x1b" not in dec.stderr
    names = [p.name for p in outdir.iterdir()]
    assert len(names) == 1
    assert _controls(names[0]) == []
    assert (outdir / names[0]).read_bytes() == data
    # the cleaned name is what the header reports
    assert names[0] == res.filename
