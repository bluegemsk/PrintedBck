"""Regression tests for the findings of the v0.1.1 test report (G1-G9) and the PDF decode gap."""
import dataclasses
import os
import shutil
import struct
import subprocess
import sys
import threading
import warnings
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from printedbck import DecodeError, decode_images, decode_page, encode_bytes, encode_file, plan_backup, read_headers
from printedbck.decoder import check_header
from printedbck.render import save_png, to_bilevel_image
from printedbck.simulate import wave

from conftest import assert_clean_error, run_cli, sha

ROOT = Path(__file__).resolve().parents[1]
posix_only = pytest.mark.skipif(os.name == "nt", reason="needs POSIX (FIFOs, sessions)")


@pytest.fixture(scope="module")
def small():
    data = os.urandom(2000) + b"PrintedBck v0.1.2 " * 100
    return data, encode_bytes(data, "small.txt", timestamp=1_798_000_000)


# --------------------------------------------------------------------------- G1 smooth wave distortion
@pytest.mark.parametrize("profile,amplitude", [("reliable", 4), ("reliable", 6),
                                               ("high-density", 3), ("high-density", 4), ("high-density", 6)])
def test_g1_smooth_wave_distortion(profile, amplitude, random_page, hd_page):
    """1.5-period sideways sine wave over the page height at 600 DPI (paper curl, uneven feed)."""
    data, backup = random_page if profile == "reliable" else hd_page
    res = decode_images([wave(backup.images[0], amplitude, periods=1.5)])
    assert res.data == data and res.sha256 == sha(data)
    assert res.pages[0].failed_blocks == 0


def test_g1_gentle_wave_and_phase(hd_page):
    data, backup = hd_page
    res = decode_images([wave(backup.images[0], 6, periods=0.5, phase=1.0)])
    assert res.data == data


# --------------------------------------------------------------------------- G2 --pdf must not overwrite the input
def _pdf_input(tmp_path):
    src = tmp_path / "report.pdf"
    original = b"%PDF-1.4 original report " + os.urandom(2000)
    src.write_bytes(original)
    return src, original


@pytest.mark.parametrize("spelling", ["same", "symlink", "relative"])
def test_g2_pdf_output_is_input(tmp_path, spelling, monkeypatch):
    src, original = _pdf_input(tmp_path)
    if spelling == "same":
        pdf = src
    elif spelling == "symlink":
        if not hasattr(os, "symlink"):
            pytest.skip("no symlinks")
        pdf = tmp_path / "link.pdf"
        pdf.symlink_to(src)
    else:
        (tmp_path / "sub").mkdir()
        monkeypatch.chdir(tmp_path / "sub")
        pdf = Path("..") / "sub" / ".." / "report.pdf"
    with pytest.raises(ValueError, match="must not be the input file"):
        encode_file(src, tmp_path / "sheets", pdf=pdf)
    assert src.read_bytes() == original
    assert not (tmp_path / "sheets").exists()      # rejected before any work


def test_g2_cli_pdf_output_is_input(tmp_path):
    src, original = _pdf_input(tmp_path)
    r = run_cli("encode", src, "-o", tmp_path / "sheets", "--pdf", src)
    assert_clean_error(r, "must not be the input file")
    assert src.read_bytes() == original


def test_g2_other_pdf_still_written(tmp_path):
    src, original = _pdf_input(tmp_path)
    res = encode_file(src, tmp_path / "sheets", pdf=tmp_path / "sheets.pdf")
    assert res.pdf.read_bytes().startswith(b"%PDF") and src.read_bytes() == original


# --------------------------------------------------------------------------- G3 damaged TIFF page
def _damage_first_tiff_page(src: Path, dst: Path):
    """Point every strip of page 0 beyond the end of the file (page 0 cannot be decoded)."""
    raw = bytearray(src.read_bytes())
    assert raw[:2] == b"II"
    ifd = struct.unpack_from("<I", raw, 4)[0]
    for e in range(struct.unpack_from("<H", raw, ifd)[0]):
        p = ifd + 2 + 12 * e
        tag, typ, cnt, val = struct.unpack_from("<HHII", raw, p)
        if tag == 273:                         # StripOffsets
            assert typ == 4
            if cnt == 1:
                struct.pack_into("<I", raw, p + 8, len(raw) + 10 ** 6)
            else:
                for i in range(cnt):
                    struct.pack_into("<I", raw, val + 4 * i, len(raw) + 10 ** 6 + i)
    dst.write_bytes(raw)


@pytest.fixture(scope="module")
def damaged_tiff(multi_page, tmp_path_factory):
    data, backup = multi_page
    d = tmp_path_factory.mktemp("g3")
    pages = [to_bilevel_image(img, 600) for img in backup.images]
    good = d / "good.tif"
    pages[0].save(good, save_all=True, append_images=pages[1:], compression="group4", dpi=(600, 600))
    bad = d / "scan.tif"
    _damage_first_tiff_page(good, bad)
    with Image.open(bad) as im:
        assert im.n_frames == 3
    page0 = save_png(backup.images[0], d / "page0.png", 600)
    return data, bad, page0


def test_g3_damaged_tiff_page_does_not_hide_later_pages(damaged_tiff):
    data, bad, page0 = damaged_tiff
    res = decode_images([bad, page0])
    assert res.data == data and res.sha256 == sha(data)
    assert sorted(p.source for p in res.pages) == ["page0.png", "scan.tif[1]", "scan.tif[2]"]
    assert [label for label, _ in res.errors] == ["scan.tif[0]"]


def test_g3_damaged_tiff_alone_reports_missing_sheet_1_only(damaged_tiff):
    _, bad, _ = damaged_tiff
    with pytest.raises(DecodeError, match=r"missing sheet\(s\) 1 of 3"):
        decode_images([bad])


def test_g3_read_headers_per_page(damaged_tiff):
    _, bad, _ = damaged_tiff
    reps = read_headers(bad)
    assert [r.source for r in reps] == ["scan.tif[0]", "scan.tif[1]", "scan.tif[2]"]
    assert reps[0].error and reps[0].header is None
    assert [r.header.sheet_index for r in reps[1:]] == [1, 2]


def test_g3_cli(damaged_tiff, tmp_path):
    data, bad, page0 = damaged_tiff
    r = run_cli("decode", bad, page0, "-o", tmp_path / "out.bin")
    assert r.returncode == 0, r.stderr
    assert "scan.tif[0]: ERROR" in r.stdout
    assert (tmp_path / "out.bin").read_bytes() == data
    r = run_cli("info", "--page", bad)
    assert r.returncode == 2 and "[page 1/3]: ERROR" in r.stderr and "Traceback" not in r.stderr
    assert "[page 2/3]" in r.stdout and "[page 3/3]" in r.stdout


# --------------------------------------------------------------------------- G4 -o dir/ that does not exist
def test_g4_trailing_slash_missing_directory(small, tmp_path):
    data, backup = small
    png = save_png(backup.images[0], tmp_path / "scan.png", 600)
    r = run_cli("decode", png, "-o", str(tmp_path / "restored") + "/")
    assert_clean_error(r, "output directory does not exist")
    assert not (tmp_path / "restored").exists()
    (tmp_path / "restored").mkdir()
    r = run_cli("decode", png, "-o", str(tmp_path / "restored") + "/")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "restored" / "small.txt").read_bytes() == data


# --------------------------------------------------------------------------- G5 Pillow >= 9.3
def test_g5_pillow_minimum_version():
    text = (ROOT / "pyproject.toml").read_text()
    assert '"Pillow>=9.3"' in text and "Pillow>=9.2" not in text


# --------------------------------------------------------------------------- G6 pipes as input
def _feed_fifo(path: Path, data: bytes):
    def run():
        with open(path, "wb") as f:
            f.write(data)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


@posix_only
def test_g6_encode_from_fifo(tmp_path):
    data = os.urandom(5000) + b"from a pipe " * 500
    fifo = tmp_path / "stream.tar"
    os.mkfifo(fifo)
    existing_pdf = tmp_path / "out.pdf"          # exercises the G2 samefile() check with a pipe
    existing_pdf.write_bytes(b"old")
    t = _feed_fifo(fifo, data)
    res = encode_file(fifo, tmp_path / "sheets", pdf=existing_pdf)
    t.join(10)
    assert res.original_size == len(data)
    assert decode_images(res.paths).data == data


@posix_only
def test_g6_cli_process_substitution(tmp_path):
    data = os.urandom(3000)
    src = tmp_path / "data.bin"
    src.write_bytes(data)
    if shutil.which("bash") is None:
        pytest.skip("needs bash")
    cmd = f'"{sys.executable}" -m printedbck encode <(cat "{src}") -o "{tmp_path / "sheets"}"'
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    sheets = sorted((tmp_path / "sheets").glob("*.png"))
    assert len(sheets) == 1 and decode_images(sheets).data == data


def test_g6_directory_input_rejected(tmp_path):
    with pytest.raises(IsADirectoryError):
        encode_file(tmp_path, tmp_path / "sheets")
    r = run_cli("encode", tmp_path, "-o", tmp_path / "sheets")
    assert_clean_error(r, "input is a directory")
    with pytest.raises(FileNotFoundError):
        encode_file(tmp_path / "missing.bin", tmp_path / "sheets")


# --------------------------------------------------------------------------- G7 password prompt without terminal
@posix_only
def test_g7_encrypt_without_terminal_or_password(tmp_path):
    src = tmp_path / "secret.txt"
    src.write_bytes(b"secret")
    env = {k: v for k, v in os.environ.items() if k != "PRINTEDBCK_PASSWORD"}
    r = subprocess.run([sys.executable, "-m", "printedbck", "encode", str(src), "-o", str(tmp_path / "s"),
                        "--encrypt"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
                       env=env, start_new_session=True)     # new session: no controlling terminal
    assert_clean_error(r, "no password given; set PRINTEDBCK_PASSWORD or use --password")
    assert not (tmp_path / "s").exists()


# --------------------------------------------------------------------------- G8 invalid header values
def _hostile_sheet(changes, data=None, **kwargs):
    data = data if data is not None else os.urandom(1500)
    plan = plan_backup(data, "hostile.bin", **kwargs)
    orig = plan.header
    plan.header = lambda i, chunk: dataclasses.replace(orig(i, chunk), **changes)
    return plan.render(0).image


HOSTILE = [
    ({"dpi": 50}, "dpi 50"),
    ({"ecc_k": 255}, "ECC RS(255,255)"),
    ({"ecc_k": 3}, "ECC RS(255,3)"),
    ({"ecc_n": 200}, "code length 200"),
    ({"payload_size": 2 ** 60}, "payload size"),
    ({"chunk_length": 10 ** 6}, "chunk length"),
    ({"compression": 7}, "unknown compression id 7"),
    ({"sheet_index": 5, "total_sheets": 2}, "sheet 6 of 2"),
    ({"total_sheets": 0}, "sheet 1 of 0"),
    ({"module_px": 0}, "module size 0"),
    ({"sync_spacing": 4}, "sync spacing 4"),
]


@pytest.mark.parametrize("changes,needle", HOSTILE, ids=[n for _, n in HOSTILE])
def test_g8_invalid_header_rejected(changes, needle, small):
    img = _hostile_sheet(changes)
    with pytest.raises(DecodeError, match="invalid sheet header") as ei:
        decode_page(img)
    assert needle in str(ei.value)
    data, backup = small                       # a valid backup in the same run still decodes
    res = decode_images([img, backup.images[0]])
    assert res.data == data
    assert len(res.errors) == 1 and "invalid sheet header" in res.errors[0][1]


def test_g8_read_headers_reports_invalid_header():
    img = _hostile_sheet({"ecc_k": 3})
    rep, = read_headers(img)
    assert rep.header is None and "invalid sheet header" in rep.error


def test_g8_check_header_accepts_real_headers(small, multi_page):
    for backup in (small[1], multi_page[1]):
        for s in backup.sheets:
            check_header(s.header)


@pytest.mark.parametrize("real,claimed", [("none", 1), ("none", 2), ("zstd", 2), ("bzip2", 1)])
def test_g8_wrong_compression_type(real, claimed):
    data = b"compressible text " * 400 if real != "none" else os.urandom(1500)
    plan = plan_backup(data, "c.bin", compression=real)
    assert plan.compression == real
    orig = plan.header
    plan.header = lambda i, chunk: dataclasses.replace(orig(i, chunk), compression=claimed)
    with pytest.raises(DecodeError, match="could not be decompressed"):
        decode_images([plan.render(0).image])


def test_g8_original_size_too_small_for_decompressed_data():
    data = b"compressible text " * 400
    plan = plan_backup(data, "c.bin", compression="zstd")
    orig = plan.header
    plan.header = lambda i, chunk: dataclasses.replace(orig(i, chunk), original_size=10)
    with pytest.raises(DecodeError, match="could not be decompressed"):
        decode_images([plan.render(0).image])


@pytest.mark.parametrize("shape", [(0, 0), (0, 100), (100, 0), (0,), (10, 10, 2), (5, 5), (3, 3, 3, 3)])
def test_g8_empty_or_odd_arrays(shape):
    arr = np.zeros(shape, dtype=np.uint8)
    with pytest.raises(DecodeError):
        decode_page(arr)
    with pytest.raises(DecodeError, match="no sheet could be decoded"):
        decode_images([arr])


def test_g8_empty_array_among_valid_scans(small):
    data, backup = small
    res = decode_images([np.zeros((0, 0), dtype=np.uint8), backup.images[0]])
    assert res.data == data and len(res.errors) == 1


# --------------------------------------------------------------------------- G9 old sheets in the output directory
def test_g9_warns_about_old_sheets_and_keeps_them(tmp_path):
    src = tmp_path / "data.bin"
    src.write_bytes(os.urandom(200_000))
    out = tmp_path / "sheets"
    with warnings.catch_warnings():
        warnings.simplefilter("error")             # first run into an empty directory: no warning
        first = encode_file(src, out, compression="none")
    assert first.total_sheets == 2
    src.write_bytes(os.urandom(1000))
    with pytest.warns(UserWarning, match=r"0 will be overwritten, 2 will remain") as rec:
        second = encode_file(src, out)
    assert "data.bin-sheet-001-of-002.png" in str(rec[0].message)
    assert second.total_sheets == 1
    names = sorted(p.name for p in out.iterdir())
    assert names == ["data.bin-sheet-001-of-001.png", "data.bin-sheet-001-of-002.png",
                     "data.bin-sheet-002-of-002.png"]     # nothing deleted


def test_g9_same_layout_rerun_warns_overwrite(tmp_path):
    src = tmp_path / "x.bin"
    src.write_bytes(b"x" * 100)
    encode_file(src, tmp_path / "s")
    with pytest.warns(UserWarning, match="will be overwritten"):
        encode_file(src, tmp_path / "s")


def test_g9_other_prefix_no_warning(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "a.bin.old"
    a.write_bytes(b"a" * 100)
    b.write_bytes(b"b" * 100)
    encode_file(b, tmp_path / "s")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        encode_file(a, tmp_path / "s")


def test_g9_cli_warning(tmp_path):
    src = tmp_path / "d.bin"
    src.write_bytes(os.urandom(200_000))
    assert run_cli("encode", src, "-o", tmp_path / "s", "--compress", "none").returncode == 0
    src.write_bytes(b"small")
    r = run_cli("encode", src, "-o", tmp_path / "s")
    assert r.returncode == 0, r.stderr
    assert "WARNING:" in r.stderr and "will remain" in r.stderr
    assert len(list((tmp_path / "s").glob("*.png"))) == 3


# --------------------------------------------------------------------------- PDF decode gap
def _render_pdf(pdf: Path, out: Path, dpi: int = 600) -> list:
    if shutil.which("pdftoppm"):
        subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", str(pdf), str(out / "page")],
                       check=True, timeout=600)
        return sorted(out.glob("page*.png"))
    try:
        import pypdfium2 as pdfium
    except ImportError:
        pytest.skip("needs pdftoppm (poppler-utils) or pypdfium2 to render the PDF")
    paths = []
    doc = pdfium.PdfDocument(str(pdf))
    for n in range(len(doc)):
        p = out / f"page-{n + 1}.png"
        doc[n].render(scale=dpi / 72, grayscale=True).to_pil().save(p)
        paths.append(p)
    return paths


def test_pdf_rendered_pages_decode(tmp_path):
    data = os.urandom(200_000)
    src = tmp_path / "doc.bin"
    src.write_bytes(data)
    res = encode_file(src, tmp_path / "sheets", pdf=tmp_path / "doc.pdf", compression="none")
    assert res.total_sheets == 2
    pages = _render_pdf(res.pdf, tmp_path)
    assert len(pages) == 2
    with Image.open(pages[0]) as im:
        assert abs(im.width - 4961) <= 2 and abs(im.height - 7016) <= 2
    out = decode_images(pages)
    assert out.data == data and out.sha256 == sha(data)
    assert all(p.failed_blocks == 0 for p in out.pages)
