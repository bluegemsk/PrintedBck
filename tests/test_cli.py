import hashlib
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image


def run(*args, cwd=None):
    r = subprocess.run([sys.executable, "-m", "printedbck", *map(str, args)], capture_output=True, text=True,
                       cwd=cwd, timeout=300)
    return r


def test_info():
    r = run("info")
    assert r.returncode == 0, r.stderr
    assert "153,714 B" in r.stdout and "273,581 B" in r.stdout


def test_encode_decode_cli(tmp_path):
    src = tmp_path / "notes.txt"
    src.write_bytes(os.urandom(2000) + b"PrintedBck " * 3000)
    out = tmp_path / "sheets"
    r = run("encode", src, "-o", out, "--pdf", tmp_path / "notes.pdf", "--profile", "high-density")
    assert r.returncode == 0, r.stderr
    pngs = sorted(out.glob("*.png"))
    assert len(pngs) == 1
    with Image.open(pngs[0]) as im:
        assert im.size == (4961, 7016) and im.mode == "1"
        assert round(im.info["dpi"][0]) == 600
    assert (tmp_path / "notes.pdf").stat().st_size > 10_000

    r = run("info", "--page", pngs[0])
    assert r.returncode == 0, r.stderr
    assert "notes.txt" in r.stdout and "sheet            : 1 / 1" in r.stdout

    restored = tmp_path / "restored.txt"
    r = run("decode", *pngs, "-o", restored)
    assert r.returncode == 0, r.stderr
    assert restored.read_bytes() == src.read_bytes()
    assert hashlib.sha256(src.read_bytes()).hexdigest() in r.stdout


def test_encrypted_cli(tmp_path):
    src = tmp_path / "secret.bin"
    src.write_bytes(os.urandom(3000))
    out = tmp_path / "s"
    assert run("encode", src, "-o", out, "--password", "pw-123", "--kdf-iterations", "20000").returncode == 0
    pngs = sorted(out.glob("*.png"))
    bad = run("decode", *pngs, "-o", tmp_path / "x", "--password", "nope")
    assert bad.returncode == 2 and "wrong password" in bad.stderr
    ok = run("decode", *pngs, "-o", tmp_path / "x", "--password", "pw-123")
    assert ok.returncode == 0, ok.stderr
    assert (tmp_path / "x").read_bytes() == src.read_bytes()


def test_decode_missing_sheet_cli(tmp_path):
    src = tmp_path / "big.bin"
    src.write_bytes(os.urandom(300_000))
    out = tmp_path / "s"
    assert run("encode", src, "-o", out, "--compress", "none").returncode == 0
    pngs = sorted(out.glob("*.png"))
    assert len(pngs) == 2
    r = run("decode", pngs[1], "-o", tmp_path / "x")
    assert r.returncode == 2 and "missing sheet(s) 1 of 2" in r.stderr
