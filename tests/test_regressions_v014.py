"""Regression tests for the findings of the v0.1.3 test report (I1, I2)."""
import os
import struct
import subprocess
import sys

import pytest
from PIL import Image

from printedbck import decode_images, encode_bytes
from printedbck.decoder import iter_frames, read_headers
from printedbck.render import save_png, to_bilevel_image

from conftest import assert_clean_error, run_cli, sha
from test_regressions_v013 import _remove_tag


def _ifd_offsets(raw: bytes) -> list:
    offs, o = [], struct.unpack_from("<I", raw, 4)[0]
    while o:
        offs.append(o)
        o = struct.unpack_from("<I", raw, o + 2 + 12 * struct.unpack_from("<H", raw, o)[0])[0]
    return offs


def _tiff_with_damaged_page(pages, damaged: int, path):
    """Multi-page TIFF of the given bilevel pages, with the ImageWidth tag removed from page
    'damaged' (Pillow then raises TypeError: Missing dimensions for that page)."""
    good = path.with_name("good-" + path.name)
    pages[0].save(good, save_all=True, append_images=pages[1:], compression="group4", dpi=(600, 600))
    raw = bytearray(good.read_bytes())
    assert raw[:2] == b"II"
    offs = _ifd_offsets(raw)
    assert len(offs) == len(pages)
    _remove_tag(raw, offs[damaged], 256)
    path.write_bytes(raw)
    return path


@pytest.fixture(scope="module")
def two_sheets(tmp_path_factory):
    data = os.urandom(200_000)
    backup = encode_bytes(data, "i1.bin", timestamp=1_798_000_000)
    assert backup.total_sheets == 2
    return data, backup, tmp_path_factory.mktemp("i1")


# --------------------------------------------------------------------------- I1 good pages before a damaged TIFF page
def test_i1_pages_before_damaged_last_page_restore_backup(two_sheets, tmp_path):
    """3-page TIFF: pages 1 and 2 are the two sheets of the backup, page 3 has no ImageWidth."""
    data, backup, _ = two_sheets
    pages = [to_bilevel_image(img, 600) for img in backup.images]
    bad = _tiff_with_damaged_page(pages + [pages[0]], 2, tmp_path / "three.tif")

    assert [(l, g is not None) for l, g, _ in iter_frames(bad)] == [
        ("three.tif[0]", True), ("three.tif[1]", True), ("three.tif[2]", False)]
    res = decode_images([bad])
    assert res.data == data and res.sha256 == sha(data)
    assert sorted(p.source for p in res.pages) == ["three.tif[0]", "three.tif[1]"]
    assert [label for label, _ in res.errors] == ["three.tif[2]"]

    out = tmp_path / "restored.bin"
    r = run_cli("decode", bad, "-o", out)
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr and "three.tif[2]: ERROR" in r.stdout
    assert out.read_bytes() == data


def test_i1_page_before_damaged_middle_page_is_used(two_sheets, tmp_path):
    """3-page TIFF: page 1 is sheet 1, page 2 is damaged, page 3 unreachable; sheet 2 separately."""
    data, backup, _ = two_sheets
    pages = [to_bilevel_image(img, 600) for img in backup.images]
    bad = _tiff_with_damaged_page([pages[0], pages[1], pages[1]], 1, tmp_path / "middle.tif")
    sheet2 = save_png(backup.images[1], tmp_path / "sheet2.png", 600)

    res = decode_images([bad, sheet2])
    assert res.data == data and res.sha256 == sha(data)
    assert sorted(p.source for p in res.pages) == ["middle.tif[0]", "sheet2.png"]
    assert [label for label, _ in res.errors] == ["middle.tif[1]"]

    out = tmp_path / "restored.bin"
    r = run_cli("decode", bad, sheet2, "-o", out)
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr and "middle.tif[1]: ERROR" in r.stdout
    assert out.read_bytes() == data

    # without sheet 2 the good page 1 is still reported as decoded, only sheet 2 is missing
    r = run_cli("decode", bad, "-o", tmp_path / "partial.bin")
    assert r.returncode == 2 and "Traceback" not in r.stderr
    assert "missing sheet(s) 2 of 2" in r.stderr and "middle.tif[1]: ERROR" in r.stdout


def test_i1_read_headers_and_info_report_pages_before_damage(two_sheets, tmp_path):
    _, backup, _ = two_sheets
    pages = [to_bilevel_image(img, 600) for img in backup.images]
    bad = _tiff_with_damaged_page(pages + [pages[0]], 2, tmp_path / "three.tif")

    reps = read_headers(bad)
    assert [r.source for r in reps] == ["three.tif[0]", "three.tif[1]", "three.tif[2]"]
    assert [r.header.sheet_index for r in reps[:2]] == [0, 1]
    assert reps[2].header is None and reps[2].error

    with Image.open(bad) as im:  # the same for an opened PIL image
        reps = read_headers(im)
    assert [r.source for r in reps] == ["<image>[0]", "<image>[1]", "<image>[2]"]
    assert [r.header.sheet_index for r in reps[:2]] == [0, 1] and reps[2].error

    r = run_cli("info", "--page", bad)
    assert "Traceback" not in r.stderr
    assert "[page 1/3]" in r.stdout and "[page 2/3]" in r.stdout
    assert "[page 3/3]: ERROR" in r.stderr and r.returncode == 2


# --------------------------------------------------------------------------- I2 closed standard input
def _env():
    env = dict(os.environ)
    env.pop("PRINTEDBCK_PASSWORD", None)
    return env


def _closed_stdin_run(args, cwd):
    """Real subprocess started with file descriptor 0 closed ('<&-' in a shell)."""
    cmd = "exec \"$0\" \"$@\" <&-"
    return subprocess.run(["bash", "-c", cmd, sys.executable, "-m", "printedbck", *map(str, args)],
                          capture_output=True, text=True, timeout=300, env=_env(), cwd=cwd)


def _none_stdin_run(args, cwd):
    """In-process run with sys.stdin set to None, as Python does when fd 0 is closed."""
    code = ("import sys; sys.stdin = None; sys.path.insert(0, sys.argv[1]); "
            "from printedbck.cli import main; sys.exit(main(sys.argv[2:]))")
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    return subprocess.run([sys.executable, "-c", code, src, *map(str, args)], capture_output=True,
                          text=True, timeout=300, env=_env(), cwd=cwd)


@pytest.fixture(scope="module")
def encrypted_sheet(tmp_path_factory):
    d = tmp_path_factory.mktemp("i2")
    src = d / "secret.txt"
    src.write_bytes(b"secret " * 200)
    r = run_cli("encode", src, "-o", d / "sheets", "--password", "pw", "--kdf-iterations", "1000")
    assert r.returncode == 0, r.stderr
    sheets = sorted((d / "sheets").glob("*.png"))
    assert len(sheets) == 1
    return d, src, sheets[0]


@pytest.mark.parametrize("runner", [_closed_stdin_run, _none_stdin_run], ids=["fd0-closed", "stdin-none"])
def test_i2_encode_encrypt_with_closed_stdin(encrypted_sheet, runner, tmp_path):
    _, src, _ = encrypted_sheet
    r = runner(["encode", src, "-o", tmp_path / "o", "--encrypt"], tmp_path)
    assert_clean_error(r, "no password given")
    # same output as with standard input from /dev/null: the prompt text, then one ERROR line
    assert r.stderr.strip().splitlines()[-1].startswith("ERROR:"), r.stderr


@pytest.mark.parametrize("runner", [_closed_stdin_run, _none_stdin_run], ids=["fd0-closed", "stdin-none"])
def test_i2_decode_encrypted_with_closed_stdin(encrypted_sheet, runner, tmp_path):
    _, _, sheet = encrypted_sheet
    r = runner(["decode", sheet, "-o", tmp_path / "out.txt"], tmp_path)
    assert_clean_error(r, "password is required")
    assert r.stderr.strip().splitlines() == ["ERROR: backup is encrypted: a password is required"]
    assert not (tmp_path / "out.txt").exists()


def test_i2_stdin_helper_handles_none_and_closed(monkeypatch):
    from printedbck import cli
    monkeypatch.setattr(sys, "stdin", None)
    assert cli._stdin_is_tty() is False
