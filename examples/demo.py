#!/usr/bin/env python3
"""PrintedBck demo: programmatic API, simulated scan damage and the equivalent CLI calls.

The "scans" are simulated (printedbck.simulate); no printer or scanner is involved.
Works with PrintedBck 0.1.2 (runtime install is enough, no test dependencies needed).

Run from the repository root after "pip install -e .":

    python examples/demo.py
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import printedbck
from printedbck import capacity, decode_images, encode_bytes, encode_file, profile_layout, read_headers
from printedbck.simulate import blur_noise, rotate90, smudges, tilt_perspective


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    print(f"PrintedBck {printedbck.__version__}")
    work = Path(tempfile.mkdtemp(prefix="printedbck-demo-"))
    print(f"working directory: {work}")

    # 1) Capacity of the built-in profiles
    for name in ("reliable", "high-density"):
        cap = capacity(profile_layout(name))
        print(f"{name:13s}: {cap.payload_bytes:,} bytes per A4 sheet side")

    # 2) Encode some JSON in memory (zstd compression, AES-256-GCM encryption)
    data = json.dumps([{"id": i, "value": i * i} for i in range(30_000)]).encode()
    backup = encode_bytes(data, "demo.json", password="demo-password")
    print(f"encoded {len(data):,} B -> {backup.payload_size:,} B payload on {backup.total_sheets} sheet(s)")

    # 3) Simulate a rough print/scan: smudges, upside down, tilt, blur, noise
    lay = backup.layout
    region = (lay.grid_x0, lay.grid_y0, lay.grid_x0 + lay.cols * lay.module_px, lay.grid_y0 + lay.rows * lay.module_px)
    scans = [blur_noise(tilt_perspective(rotate90(smudges(img, region), 2), angle_deg=1.5)) for img in backup.images]

    # 4) Decode and verify
    res = decode_images(scans, password="demo-password", log=print)
    assert res.data == data
    print(f"restored {res.filename}: SHA-256 {res.sha256} verified")

    # 5) The same with the CLI (PNG files + print-ready PDF)
    src = work / "demo.json"
    src.write_bytes(data)
    out = work / "sheets"
    cli = [sys.executable, "-m", "printedbck"]
    subprocess.run(cli + ["encode", str(src), "-o", str(out), "--pdf", str(work / "demo.pdf")], check=True)
    pngs = sorted(str(p) for p in out.glob("*.png"))
    subprocess.run(cli + ["info", "--page", pngs[0]], check=True)
    # read_headers() is the API equivalent of "info --page" and reads every page of a multi-page TIFF
    for rep in read_headers(pngs[0]):
        print(f"header of {rep.source}: sheet {rep.header.sheet_index + 1}/{rep.header.total_sheets}"
              if rep.header else f"header of {rep.source}: {rep.error}")
    subprocess.run(cli + ["decode", *pngs, "-o", str(work / "restored.json")], check=True)
    assert hashlib.sha256((work / "restored.json").read_bytes()).digest() == hashlib.sha256(data).digest()

    # encode_file() is the programmatic twin of "printedbck encode"
    res2 = encode_file(src, work / "sheets-hd", profile="high-density")
    print(f"high-density: {res2.total_sheets} sheet(s): {[p.name for p in res2.paths]}")


if __name__ == "__main__":
    main()
