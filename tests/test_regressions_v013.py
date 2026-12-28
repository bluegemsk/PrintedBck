"""Regression tests for the findings of the v0.1.2 test report (H1-H4) and the GetPassWarning note."""
import os
import shutil
import struct
import subprocess
import sys

import pytest

from printedbck import decode_images, encode_bytes
from printedbck.render import save_png, to_bilevel_image
from printedbck.simulate import tilt_perspective, wave

from conftest import assert_clean_error, run_cli, sha


# --------------------------------------------------------------------------- H1 damaged TIFF structure
def _remove_tag(raw: bytearray, ifd: int, tag: int):
    n = struct.unpack_from("<H", raw, ifd)[0]
    entries = [bytes(raw[ifd + 2 + 12 * e:ifd + 2 + 12 * e + 12]) for e in range(n)]
    keep = [x for x in entries if struct.unpack_from("<H", x, 0)[0] != tag]
    assert len(keep) == n - 1
    nxt = bytes(raw[ifd + 2 + 12 * n:ifd + 6 + 12 * n])
    raw[ifd:ifd + 6 + 12 * n] = struct.pack("<H", len(keep)) + b"".join(keep) + nxt


def test_h1_tiff_with_damaged_imagewidth_is_skipped(tmp_path):
    """A later page without its ImageWidth tag makes Pillow raise TypeError ('Missing dimensions')."""
    data = os.urandom(20000)
    backup = encode_bytes(data, "h1.bin", timestamp=1_798_000_000)
    assert backup.total_sheets == 1
    page = to_bilevel_image(backup.images[0], 600)
    good = tmp_path / "good.tif"
    page.save(good, save_all=True, append_images=[page, page], compression="group4", dpi=(600, 600))
    raw = bytearray(good.read_bytes())
    assert raw[:2] == b"II"
    offs, o = [], struct.unpack_from("<I", raw, 4)[0]
    while o:
        offs.append(o)
        o = struct.unpack_from("<I", raw, o + 2 + 12 * struct.unpack_from("<H", raw, o)[0])[0]
    assert len(offs) == 3
    _remove_tag(raw, offs[1], 256)              # ImageWidth of page 1
    bad = tmp_path / "damaged.tif"
    bad.write_bytes(raw)
    scan = save_png(backup.images[0], tmp_path / "scan.png", 600)

    res = decode_images([bad, scan])
    assert res.data == data and res.sha256 == sha(data)
    assert [label for label, _ in res.errors] == ["damaged.tif[1]"]  # page 0 is read, the damaged page 1 is reported

    out = tmp_path / "restored.bin"
    r = run_cli("decode", bad, scan, "-o", out)
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr
    assert out.read_bytes() == data


# --------------------------------------------------------------------------- H2 wave tolerance, several phases
@pytest.mark.parametrize("tilted", [False, True], ids=["straight", "tilted3"])
@pytest.mark.parametrize("phase", [0.0, 1.6, 3.1])
@pytest.mark.parametrize("amplitude", [6, 8])
@pytest.mark.parametrize("profile", ["reliable", "high-density"])
def test_h2_wave_phases_and_tilt(profile, amplitude, phase, tilted, random_page, hd_page):
    """1.5-period sideways sine wave of 6 and 8 px at 600 DPI, three start positions, with and
    without a 3 degree tilt."""
    data, backup = random_page if profile == "reliable" else hd_page
    img = wave(backup.images[0], amplitude, periods=1.5, phase=phase)
    if tilted:
        img = tilt_perspective(img, angle_deg=3.0, warp=0.0)
    res = decode_images([img])
    assert res.data == data and res.sha256 == sha(data)
    assert res.pages[0].failed_blocks == 0


# --------------------------------------------------------------------------- H3 decode -o must not overwrite an input scan
def _one_sheet(tmp_path):
    data = os.urandom(5000)
    backup = encode_bytes(data, "h3.bin", timestamp=1_798_000_000)
    scan = save_png(backup.images[0], tmp_path / "scan.png", 600)
    return data, scan


def test_h3_decode_output_is_input_scan(tmp_path):
    _, scan = _one_sheet(tmp_path)
    before = scan.read_bytes()
    r = run_cli("decode", scan, "-o", scan)
    assert_clean_error(r, "is one of the input scans")
    assert scan.read_bytes() == before


def test_h3_decode_output_is_input_scan_via_link(tmp_path):
    _, scan = _one_sheet(tmp_path)
    before = scan.read_bytes()
    link = tmp_path / "alias.png"
    os.link(scan, link)
    r = run_cli("decode", scan, "-o", link)
    assert_clean_error(r, "is one of the input scans")
    assert scan.read_bytes() == before


def test_h3_directory_restore_never_replaces_input_scan(tmp_path):
    data, _ = _one_sheet(tmp_path)
    scans = tmp_path / "scans"
    scans.mkdir()
    scan = tmp_path / "scan.png"
    scan.rename(scans / "h3.bin")             # the scan happens to carry the stored file name
    before = (scans / "h3.bin").read_bytes()
    for extra in ([], ["--force"]):
        r = run_cli("decode", scans / "h3.bin", "-o", scans, *extra)
        assert_clean_error(r, "is one of the input scans")
        assert (scans / "h3.bin").read_bytes() == before
    r = run_cli("decode", scans / "h3.bin", "-o", tmp_path / "out.bin")
    assert r.returncode == 0 and (tmp_path / "out.bin").read_bytes() == data


def test_h3_other_output_still_written(tmp_path):
    data, scan = _one_sheet(tmp_path)
    r = run_cli("decode", scan, "-o", tmp_path / "restored.bin")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "restored.bin").read_bytes() == data


# --------------------------------------------------------------------------- H4 PDF decode test runs in a standard test install
def test_h4_pypdfium2_available_with_test_extra():
    import pypdfium2  # installed by pip install -e ".[test]"
    assert pypdfium2.PdfDocument


def test_h4_pdf_decodes_via_pypdfium2(tmp_path, monkeypatch):
    """Force the pypdfium2 path of the PDF decode test by hiding pdftoppm."""
    import test_regressions_v012 as v012
    import pypdfium2
    assert pypdfium2.PdfDocument
    real_which = shutil.which
    monkeypatch.setattr(v012.shutil, "which", lambda name, *a, **k: None if name == "pdftoppm" else real_which(name, *a, **k))
    v012.test_pdf_rendered_pages_decode(tmp_path)


# --------------------------------------------------------------------------- GetPassWarning only hidden without a terminal
def test_getpass_warning_hidden_without_terminal(tmp_path):
    src = tmp_path / "s.txt"
    src.write_bytes(b"x" * 100)
    env = {k: v for k, v in os.environ.items() if k != "PRINTEDBCK_PASSWORD"}
    r = subprocess.run([sys.executable, "-W", "always", "-m", "printedbck", "encode", str(src), "-o",
                        str(tmp_path / "o"), "--encrypt"], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=120, env=env, start_new_session=os.name != "nt")
    assert "GetPassWarning" not in r.stderr
