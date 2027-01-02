"""Regression tests for the findings of the v0.1.5 test report (K1-K5)."""
import errno
import os
import shutil
import tempfile
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from printedbck import decode_files, decode_images, encode_bytes
from printedbck import decoder
from printedbck.cli import main

from conftest import sha


def _save_gray(img, path, dpi=600):
    Image.fromarray(img).save(path, format="PNG", dpi=(dpi, dpi), compress_level=1)
    return path


def _temps(directory):
    return sorted(p.name for p in directory.iterdir() if p.name.startswith(".printedbck-"))


def _restore(via, sheet, out, capsys):
    """Restore through the CLI or the API; returns (succeeded, error text)."""
    if via == "cli":
        capsys.readouterr()
        rc = main(["decode", str(sheet), "-o", str(out)])
        err = capsys.readouterr().err
        assert rc in (0, 2), (rc, err)
        assert "Traceback" not in err
        if rc == 2:
            assert err.startswith("ERROR:"), err
        return rc == 0, err
    try:
        decode_files([sheet], out)
    except PermissionError as exc:
        return False, str(exc)
    return True, ""


@pytest.fixture(scope="module")
def small_sheet(tmp_path_factory):
    d = tmp_path_factory.mktemp("k016")
    data = np.random.default_rng(16).integers(0, 256, 4000, dtype=np.uint8).tobytes()
    backup = encode_bytes(data, "k.bin", timestamp=1_798_000_000)
    assert backup.total_sheets == 1
    return data, backup, _save_gray(backup.images[0], d / "sheet.png")


# --------------------------------------------------------------------------- K1 high-density toner
def _high_density_scan(img):
    """0.042 mm of toner growth per edge, scanned at 1200 DPI, with tilt, blur and noise."""
    h, w = img.shape
    big = cv2.resize(img, (w * 2, h * 2), interpolation=cv2.INTER_NEAREST)
    # 2 px at 1200 DPI = 2 * 25.4 / 1200 mm = 0.042 mm; a 5x5 cross reaches 2 px in each direction
    kernel = cv2.getStructuringElement(cv2.MORPH_CROSS, (5, 5))
    big = cv2.erode(big, kernel)
    h, w = big.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), 1.0, 1.0)
    big = cv2.warpAffine(big, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=255)
    big = cv2.GaussianBlur(big, (0, 0), 1.0)
    rng = np.random.default_rng(11)
    for y in range(0, h, 256):  # in stripes, to keep memory use low
        chunk = big[y:y + 256].astype(np.float32)
        chunk += rng.normal(0.0, 4.0, chunk.shape).astype(np.float32)
        big[y:y + 256] = np.clip(chunk, 0, 255).astype(np.uint8)
    return big


def test_k1_high_density_toner_blur_noise_at_1200_dpi(hd_page, monkeypatch):
    data, backup = hd_page
    scan = _high_density_scan(backup.images[0])

    # Record every data pass and the number of blocks whose CRC-32 failed.
    passes = []
    current = {"data": False}
    real_threshold = decoder.threshold
    real_decode = decoder.RSCodec.decode

    def threshold(values, lo, hi, window, *args):
        # only the data passes pass the fifth argument; the header read does not
        current["data"] = len(args) > 0
        current["pass"] = (bool(args[0]) if args else False, window)
        return real_threshold(values, lo, hi, window, *args)

    def decode(self, cws, *args, **kw):
        result = real_decode(self, cws, *args, **kw)
        if current["data"]:
            current["data"] = False
            passes.append((*current["pass"], np.asarray(result[2], dtype=bool).copy()))
        return result

    monkeypatch.setattr(decoder, "threshold", threshold)
    monkeypatch.setattr(decoder.RSCodec, "decode", decode)

    res = decode_images([scan])
    assert res.data == data
    assert res.sha256 == sha(data)
    page = res.pages[0]
    assert page.failed_blocks == 0
    assert page.retried_blocks > 0
    assert "MARGINAL:" in page.line()
    assert f"MARGINAL: {page.retried_blocks} blocks needed a retry" in page.line()

    # both earlier passes fail, and a balanced-threshold retry reads the remaining blocks
    summary = [(balanced, window, int((~ok).sum())) for balanced, window, ok in passes]
    assert len(passes) >= 3, summary
    assert summary[0][:2] == (False, 25) and summary[1][:2] == (False, 25), summary
    assert summary[2][:2] == (True, 101), summary
    assert summary[0][2] > 0 and summary[1][2] > 0, summary
    recovered = passes[0][2] | passes[1][2]
    assert not recovered.all(), summary
    for _, _, ok in passes[2:]:
        recovered = recovered | ok
    assert recovered.all(), summary


# --------------------------------------------------------------------------- K2 write-protected output
@pytest.mark.parametrize("via", ["cli", "api"])
def test_k2_write_protected_output_stays_unchanged(small_sheet, tmp_path, monkeypatch, capsys, via):
    _, _, sheet = small_sheet
    keep = tmp_path / "keep.bin"
    keep.write_bytes(b"precious")
    os.chmod(keep, 0o444)
    try:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            real_access = os.access

            def access(path, mode, *a, **kw):
                if mode == os.W_OK and not isinstance(path, int) and Path(path).resolve() == keep.resolve():
                    return False
                return real_access(path, mode, *a, **kw)

            monkeypatch.setattr(os, "access", access)
        assert not os.access(keep, os.W_OK)
        ok, err = _restore(via, sheet, keep, capsys)
        assert not ok
        assert "write-protected" in err
        assert keep.read_bytes() == b"precious"
        assert keep.stat().st_mode & 0o222 == 0
        assert _temps(tmp_path) == []
    finally:
        os.chmod(keep, 0o644)


# --------------------------------------------------------------------------- K3 permissions cannot change
@pytest.mark.parametrize("via", ["cli", "api"])
@pytest.mark.parametrize("existing", [False, True], ids=["new-file-chmod", "existing-file-copymode"])
def test_k3_restore_succeeds_when_permissions_cannot_be_set(small_sheet, tmp_path, monkeypatch,
                                                            capsys, via, existing):
    data, _, sheet = small_sheet
    out = tmp_path / "out.bin"
    if existing:
        out.write_bytes(b"previous content")
    called = []

    def refuse(*a, **kw):
        called.append(a)
        raise PermissionError(errno.EPERM, "Operation not permitted")

    with monkeypatch.context() as m:
        if existing:
            m.setattr(shutil, "copymode", refuse)
        else:
            m.setattr(os, "chmod", refuse)
        ok, err = _restore(via, sheet, out, capsys)
    assert called, "the permission change was not attempted"
    assert ok, err
    assert out.read_bytes() == data
    assert _temps(tmp_path) == []


# --------------------------------------------------------------------------- K4 marginal report
@pytest.mark.parametrize("marginal", [False, True], ids=["clean", "retry"])
def test_k4_marginal_marker_only_when_retry_rescues_blocks(random_page, tmp_path, capsys, marginal):
    data, backup = random_page
    img = backup.images[0]
    if marginal:
        kernel = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
        img = cv2.erode(img, kernel)
    res = decode_images([img])
    assert res.data == data
    page = res.pages[0]

    sheet = _save_gray(img, tmp_path / "scan.png")
    out = tmp_path / "out.bin"
    capsys.readouterr()
    assert main(["decode", str(sheet), "-o", str(out)]) == 0
    captured = capsys.readouterr()
    cli = captured.out + captured.err
    assert out.read_bytes() == data

    if marginal:
        assert page.retried_blocks > 0
        marker = f"MARGINAL: {page.retried_blocks} blocks needed a retry"
        assert marker in page.line()
        assert marker in cli
    else:
        assert page.retried_blocks == 0
        assert "MARGINAL" not in page.line()
        assert "MARGINAL" not in cli


# --------------------------------------------------------------------------- K5 read-only directory
@pytest.mark.parametrize("via", ["cli", "api"])
def test_k5_read_only_output_directory_names_the_directory(small_sheet, tmp_path, monkeypatch,
                                                           capsys, via):
    _, _, sheet = small_sheet
    directory = (tmp_path / "readonly").resolve()
    directory.mkdir()
    out = directory / "existing.bin"
    out.write_bytes(b"previous content")
    os.chmod(directory, 0o555)
    try:
        with monkeypatch.context() as m:
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                real_mkstemp = tempfile.mkstemp

                def mkstemp(*a, **kw):
                    d = kw.get("dir")
                    if d is not None and Path(d).resolve() == directory:
                        raise PermissionError(errno.EACCES, "Permission denied",
                                              str(directory / ".printedbck-denied"))
                    return real_mkstemp(*a, **kw)

                m.setattr(tempfile, "mkstemp", mkstemp)
            ok, err = _restore(via, sheet, out, capsys)
        assert not ok
        assert "no permission to create files in the output directory" in err
        assert str(directory) in err
        assert ".printedbck-" not in err
        assert out.read_bytes() == b"previous content"
        assert _temps(directory) == []
    finally:
        os.chmod(directory, 0o755)
