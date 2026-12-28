"""Regression tests for the findings of the v0.1.0 test report (F1-F13) and the duplicate-scan gap."""
import gc
import os
import re
import subprocess
import sys
import warnings
import weakref
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, PdfParser

try:
    import resource
except ImportError:  # Windows
    resource = None

from printedbck import (SUPPORTED_DPI, DecodeError, Layout, capacity, decode_images, decode_page, encode_bytes,
                        encode_file, plan_backup, profile_layout, read_header, read_headers)
from printedbck.render import save_pdf, save_png, to_bilevel_image

from conftest import assert_clean_error, run_cli, sha

ROOT = Path(__file__).resolve().parents[1]
CAP_600 = {"reliable": 153_714, "high-density": 273_581}


def _png(img, path, dpi=600):
    return save_png(img, path, dpi)


@pytest.fixture(scope="module")
def small_backup():
    data = os.urandom(3000) + b"PrintedBck regression " * 200
    return data, encode_bytes(data, "small.txt", timestamp=1_798_000_000)


@pytest.fixture()
def small_png(small_backup, tmp_path):
    data, backup = small_backup
    return data, _png(backup.images[0], tmp_path / "good.png")


# --------------------------------------------------------------------------- F1 supported DPI
@pytest.mark.parametrize("dpi,profile", [(300, "reliable"), (600, "reliable"), (600, "high-density"),
                                         (1200, "reliable"), (1200, "high-density")])
def test_f1_roundtrip_every_supported_dpi(dpi, profile):
    data = os.urandom(4000)
    backup = encode_bytes(data, "dpi.bin", dpi=dpi, profile=profile, compression="none")
    assert backup.profile == profile
    assert backup.layout.dpi == dpi
    assert backup.images[0].shape == (round(297 / 25.4 * dpi), round(210 / 25.4 * dpi))
    assert backup.capacity.payload_bytes == CAP_600[profile]   # same module grid at every DPI
    res = decode_images(backup.images)
    assert res.data == data and res.sha256 == sha(data)
    assert res.pages[0].failed_blocks == 0


def test_f1_supported_values():
    assert SUPPORTED_DPI == (300, 600, 1200)


@pytest.mark.parametrize("dpi", [150, 200, 240, 350, 400, 450, 500, 720, 800, 2400])
def test_f1_unsupported_dpi_rejected_before_work(dpi):
    with pytest.raises(ValueError, match=re.escape("dpi must be one of (300, 600, 1200)")):
        plan_backup(b"x", "x.bin", dpi=dpi)
    with pytest.raises(ValueError, match="dpi must be one of"):
        plan_backup(b"x", "x.bin", dpi=dpi, module_px=4)


def test_f1_layout_still_accepts_other_dpi_for_reading_old_sheets():
    assert Layout(400, 3).dpi == 400


def test_f1_cli_unsupported_dpi(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"abc")
    out = tmp_path / "sheets"
    assert_clean_error(run_cli("encode", src, "-o", out, "--dpi", "400"), "dpi must be one of")
    assert not out.exists()                                     # nothing written
    assert_clean_error(run_cli("info", "--dpi", "50"), "dpi must be one of")
    r = run_cli("info", "--dpi", "1200")
    assert r.returncode == 0 and "153,714 B" in r.stdout and "273,581 B" in r.stdout


# --------------------------------------------------------------------------- F2 multi-page TIFF
@pytest.fixture(scope="module")
def tiff_backup(multi_page, tmp_path_factory):
    data, backup = multi_page
    path = tmp_path_factory.mktemp("tiff") / "scan.tif"
    pages = [to_bilevel_image(img, 600) for img in backup.images]
    pages[0].save(path, save_all=True, append_images=pages[1:], compression="group4", dpi=(600, 600))
    with Image.open(path) as im:
        assert im.n_frames == 3
    return data, path


def test_f2_decode_multipage_tiff(tiff_backup):
    data, path = tiff_backup
    res = decode_images([path])
    assert res.data == data and res.sha256 == sha(data)
    assert sorted(p.sheet for p in res.pages) == [1, 2, 3]
    assert sorted(p.source for p in res.pages) == ["scan.tif[0]", "scan.tif[1]", "scan.tif[2]"]


def test_f2_decode_multipage_pil_image(tiff_backup):
    data, path = tiff_backup
    with Image.open(path) as im:
        assert decode_images([im]).data == data


def test_f2_read_headers_every_page(tiff_backup):
    _, path = tiff_backup
    reps = read_headers(path)
    assert [r.header.sheet_index for r in reps] == [0, 1, 2]
    assert all(r.error is None for r in reps)
    hdr, info = read_header(path)                               # backwards compatible: first page
    assert hdr.sheet_index == 0 and "rotation" in info


def test_f2_cli_info_multipage_tiff(tiff_backup):
    _, path = tiff_backup
    r = run_cli("info", "--page", path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("== ") == 3
    for i in (1, 2, 3):
        assert f"sheet            : {i} / 3" in r.stdout
        assert f"[page {i}/3]" in r.stdout


def test_f2_cli_decode_multipage_tiff(tiff_backup, tmp_path):
    data, path = tiff_backup
    r = run_cli("decode", path, "-o", tmp_path / "out.bin")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "out.bin").read_bytes() == data


# --------------------------------------------------------------------------- F3 empty password
def test_f3_api_empty_password_rejected():
    with pytest.raises(ValueError, match="password must not be empty"):
        encode_bytes(b"secret", "s.bin", password="")


def test_f3_api_password_none_means_unencrypted():
    assert not encode_bytes(b"plain", "p.bin", password=None).encrypted


def test_f3_cli_empty_password_rejected(tmp_path):
    src = tmp_path / "secret.bin"
    src.write_bytes(b"secret" * 100)
    out = tmp_path / "s"
    assert_clean_error(run_cli("encode", src, "-o", out, "--password", ""), "password must not be empty")
    assert not out.exists() or not list(out.glob("*.png"))
    r = run_cli("encode", src, "-o", out, "--encrypt", env={"PRINTEDBCK_PASSWORD": ""})
    assert_clean_error(r, "password must not be empty")
    assert not out.exists() or not list(out.glob("*.png"))


def test_f3_cli_env_password_requires_encrypt(tmp_path):
    src = tmp_path / "f.bin"
    src.write_bytes(b"data" * 100)
    env = {"PRINTEDBCK_PASSWORD": "pw-123"}
    r = run_cli("encode", src, "-o", tmp_path / "a", env=env)              # documented: no --encrypt
    assert r.returncode == 0 and "encryption none" in r.stdout
    r = run_cli("encode", src, "-o", tmp_path / "b", "--encrypt", "--kdf-iterations", "1000", env=env)
    assert r.returncode == 0 and "encryption AES-256-GCM" in r.stdout


# --------------------------------------------------------------------------- F4 unreadable inputs
def test_f4_non_image_and_missing_files_are_skipped(small_png, tmp_path):
    data, png = small_png
    junk = tmp_path / "notes.txt"
    junk.write_text("not an image")
    res = decode_images([junk, png, tmp_path / "missing.png"])
    assert res.data == data
    assert [s for s, _ in res.errors] == ["notes.txt", "missing.png"]


def test_f4_cli_non_image_among_scans(small_png, tmp_path):
    data, png = small_png
    (tmp_path / "notes.txt").write_text("not an image")
    r = run_cli("decode", tmp_path / "notes.txt", png, "-o", tmp_path / "out.bin")
    assert r.returncode == 0, r.stderr
    assert "notes.txt: ERROR" in r.stdout and "ignored      : 1" in r.stdout
    assert (tmp_path / "out.bin").read_bytes() == data


def test_f4_only_unreadable_files(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    with pytest.raises(DecodeError, match="no sheet could be decoded"):
        decode_images([tmp_path / "a.txt"])


# --------------------------------------------------------------------------- F5 info on blank page
def test_f5_read_header_blank_raises_decode_error(tmp_path):
    blank = tmp_path / "blank.png"
    Image.new("L", (2480, 3508), 255).save(blank)
    with pytest.raises(DecodeError, match="fiducial"):
        read_header(blank)
    assert read_headers(blank)[0].error


def test_f5_cli_info_blank_and_good_page(small_png, tmp_path):
    _, png = small_png
    blank = tmp_path / "blank.png"
    Image.new("L", (2480, 3508), 255).save(blank)
    r = run_cli("info", "--page", blank, png)
    assert_clean_error(r, "blank.png")
    assert "small.txt" in r.stdout and "sheet            : 1 / 1" in r.stdout


# --------------------------------------------------------------------------- F6 clean CLI errors
def test_f6_cli_user_errors(small_png, tmp_path):
    _, png = small_png
    src = tmp_path / "in.bin"
    src.write_bytes(b"hello" * 100)
    assert_clean_error(run_cli("encode", tmp_path / "nope.bin", "-o", tmp_path / "o"), "nope.bin")
    assert_clean_error(run_cli("decode", tmp_path / "nope.png", "-o", tmp_path / "x"), "no sheet could be decoded")

    r = run_cli("decode", png, "-o", tmp_path / "missing" / "dir" / "file")
    assert_clean_error(r, "output directory does not exist")
    assert "sheet 1/1" not in r.stdout                          # failed before decoding

    out = tmp_path / "pngs"
    r = run_cli("encode", src, "-o", out, "--pdf", tmp_path / "missing" / "a.pdf")
    assert_clean_error(r, "PDF directory does not exist")
    assert not out.exists()                                     # failed before writing PNGs

    assert_clean_error(run_cli("encode", src, "-o", out, "--ecc", "0.9"), "ecc ratio")
    assert_clean_error(run_cli("info", "--ecc", "0.9"), "ecc ratio")
    assert_clean_error(run_cli("encode", src, "-o", out, "--dpi", "450"), "dpi must be one of")
    assert_clean_error(run_cli("encode", src, "-o", out, "--password", "x", "--kdf-iterations", "0"),
                       "kdf_iterations")
    assert not out.exists()


# --------------------------------------------------------------------------- F7 odd file names
@pytest.mark.parametrize("name,stored", [
    ("line\nbreak.txt", "line_break.txt"),
    ("tab\tand\rcr.txt", "tab_and_cr.txt"),
    (os.fsdecode(b"caf\xe9.txt") if os.name != "nt" else "caf\udce9.txt", "caf?.txt"),
    ("lone-\ud800-surrogate", "lone-?-surrogate"),
])
def test_f7_filenames_never_crash(name, stored):
    data = b"payload " * 50
    backup = encode_bytes(data, name)
    assert backup.filename == stored
    res = decode_images(backup.images)
    assert res.data == data and res.filename == stored


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX file system with arbitrary bytes in names")
def test_f7_cli_latin1_filename(tmp_path):
    src = Path(os.fsdecode(bytes(tmp_path) + b"/caf\xe9 \xe0.txt"))
    src.write_bytes(b"latin-1 name " * 100)
    r = run_cli("encode", src, "-o", tmp_path / "s")
    assert r.returncode == 0, r.stderr
    pngs = sorted((tmp_path / "s").glob("*.png"))
    r = run_cli("decode", *pngs, "-o", tmp_path / "out.bin")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "out.bin").read_bytes() == src.read_bytes()


# --------------------------------------------------------------------------- F8 PDF memory
def test_f8_save_pdf_holds_one_page_at_a_time(small_backup, tmp_path):
    _, backup = small_backup
    alive = []

    def pages():
        for _ in range(4):
            gc.collect()
            assert sum(r() is not None for r in alive) == 0, "previous page still referenced"
            img = to_bilevel_image(backup.images[0], 600)
            alive.append(weakref.ref(img))
            yield img
            del img

    out = save_pdf(pages(), tmp_path / "gen.pdf", 600)
    with PdfParser.PdfParser(str(out)) as pdf:
        assert len(pdf.pages) == 4


_PEAK_SCRIPT = """
import resource, sys
from printedbck import encode_file
res = encode_file(sys.argv[1], sys.argv[2], pdf=sys.argv[3], compression="none")
assert res.total_sheets == int(sys.argv[4]), res.total_sheets
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
"""


def _pdf_peak(tmp_path, n_sheets):
    """Peak RSS (KiB) of a fresh process encoding n_sheets with --pdf."""
    src = tmp_path / f"in{n_sheets}.bin"
    src.write_bytes(np.random.default_rng(n_sheets).integers(0, 256, 150_000 * n_sheets - 1000,
                                                             dtype=np.uint8).tobytes())
    pdf = tmp_path / f"o{n_sheets}.pdf"
    r = subprocess.run([sys.executable, "-c", _PEAK_SCRIPT, src, tmp_path / f"s{n_sheets}", pdf, str(n_sheets)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    return pdf, int(r.stdout.split()[-1])


@pytest.mark.skipif(resource is None, reason="needs the resource module (POSIX)")
def test_f8_pdf_valid_a4_and_memory_flat(tmp_path):
    _, peak2 = _pdf_peak(tmp_path, 2)
    pdf5, peak5 = _pdf_peak(tmp_path, 5)
    with PdfParser.PdfParser(str(pdf5)) as pdf:
        assert len(pdf.pages) == 5
        for ref in pdf.pages:
            w, h = (float(v) for v in pdf.read_indirect(ref)[b"MediaBox"][2:])
            assert abs(w - 595.28) < 1.0 and abs(h - 841.89) < 1.0       # A4 in points
    # one 600 DPI sheet is ~33 MB in Pillow; holding every page for the PDF (v0.1.0) added ~100 MB
    # between 2 and 5 sheets.  Page-by-page writing keeps the peak flat.
    assert (peak5 - peak2) < 40 * 1024, (peak2, peak5)


def test_f8_pdf_page_decodes(tmp_path):
    data = b"pdf page " * 300
    src = tmp_path / "p.txt"
    src.write_bytes(data)
    res = encode_file(src, tmp_path / "s", pdf=tmp_path / "p.pdf")
    raw = res.pdf.read_bytes()
    assert raw.startswith(b"%PDF") and b"/MediaBox" in raw
    assert decode_images(res.paths).data == data


# --------------------------------------------------------------------------- F9 restore to a directory
def _sheet_with_name(tmp_path, name, data=b"restore me " * 100):
    backup = encode_bytes(data, name)
    return data, _png(backup.images[0], tmp_path / "scan.png")


@pytest.mark.parametrize("name,expected", [("..", "restored.bin"), ("", "restored.bin"), (".", "restored.bin"),
                                           ("../../evil.txt", "evil.txt"), ("dir\\x.txt", "x.txt")])
def test_f9_restore_into_directory_safe_names(tmp_path, name, expected):
    data, png = _sheet_with_name(tmp_path, name)
    out = tmp_path / "restore"
    out.mkdir()
    r = run_cli("decode", png, "-o", out)
    assert r.returncode == 0, r.stderr
    assert (out / expected).read_bytes() == data
    assert sorted(p.name for p in out.iterdir()) == [expected]


def test_f9_refuses_to_overwrite(tmp_path):
    data, png = _sheet_with_name(tmp_path, "report.txt")
    out = tmp_path / "restore"
    out.mkdir()
    (out / "report.txt").write_bytes(b"precious")
    assert_clean_error(run_cli("decode", png, "-o", out), "already exists", "--force")
    assert (out / "report.txt").read_bytes() == b"precious"
    r = run_cli("decode", png, "-o", out, "--force")
    assert r.returncode == 0, r.stderr
    assert (out / "report.txt").read_bytes() == data
    r = run_cli("decode", png, "-o", out / "report.txt")                 # explicit file: user's choice
    assert r.returncode == 0, r.stderr


def test_f9_long_name_warns():
    name = "a-rather-long-archive-name-for-the-yearly-backup-2026-12.tar.gz"
    with pytest.warns(UserWarning, match="longer than 48 UTF-8 bytes"):
        backup = encode_bytes(b"x" * 100, name)
    assert decode_images(backup.images).filename == name.encode()[:48].decode()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        encode_bytes(b"x", "short.txt")                                  # no warning for short names


def test_f9_cli_long_name_warns(tmp_path):
    src = tmp_path / ("n" * 60 + ".tar.gz")
    src.write_bytes(b"z" * 100)
    r = run_cli("encode", src, "-o", tmp_path / "s")
    assert r.returncode == 0, r.stderr
    assert "WARNING:" in r.stderr and "longer than 48" in r.stderr and "Traceback" not in r.stderr


# --------------------------------------------------------------------------- F10 large scans
def test_f10_1200dpi_scan_without_warning(tmp_path):
    data = os.urandom(5000)
    backup = encode_bytes(data, "big.bin", dpi=1200, compression="none")
    png = _png(backup.images[0], tmp_path / "scan1200.png", 1200)
    del backup
    limit = Image.MAX_IMAGE_PIXELS
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        with Image.open(png) as im:
            assert im.width * im.height > (limit or 0)                   # ~139 MP: above Pillow's warning limit
    with warnings.catch_warnings():
        warnings.simplefilter("error")                                   # any DecompressionBombWarning fails
        assert decode_images([png]).data == data
        assert read_header(png)[0].dpi == 1200
    assert Image.MAX_IMAGE_PIXELS == limit                               # never changed globally


def test_f10_decompression_bomb_error_handled(small_png, tmp_path, monkeypatch):
    data, png = small_png
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1_000_000)            # simulate a scan beyond the hard limit
    with pytest.raises(DecodeError, match="lower resolution"):
        decode_images([png])
    with pytest.raises(DecodeError, match="crop the scan"):
        read_header(png)
    monkeypatch.undo()
    assert decode_images([png]).data == data


# --------------------------------------------------------------------------- F11 profiles at 300 DPI
def test_f11_high_density_at_300dpi_rejected():
    with pytest.raises(ValueError, match="1.5 printer pixels per module"):
        profile_layout("high-density", dpi=300)
    with pytest.raises(ValueError, match="module_px"):
        plan_backup(b"x", "x.bin", profile="high-density", dpi=300)
    plan = plan_backup(b"x", "x.bin", profile="high-density", dpi=300, module_px=2)   # explicit is fine
    assert plan.profile == "custom"
    assert plan_backup(b"x", "x.bin", profile="reliable", dpi=300).profile == "reliable"


def test_f11_cli(tmp_path):
    r = run_cli("info", "--dpi", "300")
    assert r.returncode == 0, r.stderr
    assert "153,714 B" in r.stdout and "[high-density] not available" in r.stdout
    src = tmp_path / "a.bin"
    src.write_bytes(b"a")
    assert_clean_error(run_cli("encode", src, "-o", tmp_path / "s", "--profile", "high-density", "--dpi", "300"),
                       "module")


# --------------------------------------------------------------------------- F12 documentation
def test_f12_readme_capacity_numbers():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for ecc in (0.2, 0.25, 0.3):
        b = capacity(profile_layout("reliable"), ecc).payload_bytes
        assert f"{b:,}" in readme, (ecc, b)
    assert capacity(profile_layout("reliable"), 0.2).payload_bytes == 163_578
    assert capacity(profile_layout("reliable"), 0.3).payload_bytes == 143_850
    assert "PRINTEDBCK_PASSWORD" in readme and "does not enable encryption" in readme
    fmt = (ROOT / "docs" / "format.md").read_text(encoding="utf-8")
    assert "scaled linearly for other DPI" not in fmt
    assert "300, 600, 1200" in fmt and "half to even" in fmt


# --------------------------------------------------------------------------- F13 packaging
def test_f13_reedsolo_only_for_tests():
    for py in (ROOT / "src" / "printedbck").glob("*.py"):
        assert not re.search(r"^\s*(import|from)\s+reedsolo", py.read_text(encoding="utf-8"), re.M), py
    toml = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    runtime = toml.split("dependencies = [", 1)[1].split("]", 1)[0]
    assert "reedsolo" not in runtime
    assert 'license = "MIT"' in toml and "License ::" not in toml and "setuptools>=77" in toml


# --------------------------------------------------------------------------- duplicate scans
def _flip_modules(img, layout, rate, seed):
    """Invert a random fraction of data modules (independent damage per 'scan')."""
    img = img.copy()
    idx = layout.data_index
    pick = idx[np.random.default_rng(seed).random(idx.size) < rate]
    r, c = np.divmod(pick, layout.cols)
    mp = layout.module_px
    for dy in range(mp):
        for dx in range(mp):
            ys, xs = layout.grid_y0 + r * mp + dy, layout.grid_x0 + c * mp + dx
            img[ys, xs] = 255 - img[ys, xs]
    return img


def test_duplicate_scans_merge_different_damaged_blocks(random_page):
    data, backup = random_page
    lay = backup.layout
    scan_a = _flip_modules(backup.images[0], lay, 0.011, seed=1)
    scan_b = _flip_modules(backup.images[0], lay, 0.011, seed=2)
    a, b = decode_page(scan_a), decode_page(scan_b)
    assert a.report.failed_blocks > 0 and b.report.failed_blocks > 0      # each scan alone is not enough
    assert not (~a.ok & ~b.ok).any()                                      # ...but they fail in different blocks
    assert set(np.flatnonzero(~a.ok)) != set(np.flatnonzero(~b.ok))
    for single in (scan_a, scan_b):
        with pytest.raises(DecodeError, match="unrecoverable blocks"):
            decode_images([single])
    res = decode_images([scan_a, scan_b])
    assert res.data == data and res.sha256 == sha(data)
    assert len(res.pages) == 2
    res = decode_images([scan_b, scan_a])                                 # order does not matter
    assert res.data == data
