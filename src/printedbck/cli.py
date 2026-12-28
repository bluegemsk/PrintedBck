"""Command line interface: printedbck encode | decode | info."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
from pathlib import Path

from . import __version__
from .constants import DEFAULT_KDF_ITERATIONS
from .layout import PROFILES, capacity, profile_layout


def _password(args, confirm: bool) -> str | None:
    if args.password:
        return args.password
    env = os.environ.get("PRINTEDBCK_PASSWORD")
    if env:
        return env
    pw = getpass.getpass("Password: ")
    if confirm and getpass.getpass("Repeat password: ") != pw:
        raise SystemExit("passwords do not match")
    if not pw:
        raise SystemExit("empty password")
    return pw


def cmd_encode(args) -> int:
    from .encoder import encode_file

    password = _password(args, True) if (args.encrypt or args.password) else None
    t0 = time.perf_counter()
    res = encode_file(args.input, args.out_dir, pdf=args.pdf, profile=args.profile, dpi=args.dpi,
                      module_px=args.module_px, ecc=args.ecc, compression=args.compress,
                      password=password, kdf_iterations=args.kdf_iterations,
                      **({"filename": args.name} if args.name else {}))
    cap = res.capacity
    print(f"input        : {args.input} ({res.original_size:,} B, SHA-256 {res.file_sha256})")
    print(f"payload      : {res.payload_size:,} B (compression {res.compression}, "
          f"encryption {'AES-256-GCM' if res.encrypted else 'none'})")
    print(f"profile      : {res.profile}: {cap.module_px} px/module @ {cap.dpi} DPI "
          f"({cap.effective_dpi:.0f} modules/inch), RS({cap.n},{cap.k}) + CRC-32")
    print(f"capacity     : {cap.payload_bytes:,} B per sheet")
    print(f"sheets       : {res.total_sheets}")
    for p in res.paths:
        print(f"  {p}")
    if res.pdf:
        print(f"pdf          : {res.pdf}")
    print(f"done in {time.perf_counter() - t0:.1f}s - print at 100 % scale (no 'fit to page')")
    return 0


def cmd_decode(args) -> int:
    from .decoder import DecodeError, PasswordError, decode_images

    def run(pw):
        return decode_images([Path(p) for p in args.images], password=pw, log=lambda s: print("  " + s))

    t0 = time.perf_counter()
    try:
        try:
            res = run(args.password or os.environ.get("PRINTEDBCK_PASSWORD"))
        except PasswordError as exc:
            if args.password or not sys.stdin.isatty():
                raise
            print(str(exc))
            res = run(getpass.getpass("Password: "))
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    out = Path(args.output)
    if out.is_dir():
        out = out / Path(res.filename).name
    out.write_bytes(res.data)
    corrected = sum(p.corrected_bytes for p in res.pages)
    print(f"recovered    : {out} ({len(res.data):,} B) from {res.header.total_sheets} sheet(s)")
    print(f"original name: {res.filename}")
    print(f"SHA-256      : {res.sha256}  VERIFIED")
    print(f"corrected    : {corrected} byte error(s) in total; {time.perf_counter() - t0:.1f}s")
    if res.errors:
        print(f"ignored      : {len(res.errors)} unreadable image(s)")
    return 0


def cmd_info(args) -> int:
    if args.page:
        from .decoder import DecodeError, describe_header, read_header
        rc = 0
        for page in args.page:
            try:
                hdr, info = read_header(page)
            except DecodeError as exc:
                print(f"{page}: ERROR {exc}", file=sys.stderr)
                rc = 2
                continue
            print(f"== {page} (rotation {info['rotation']:.1f} deg, header copy {info['copy']}, "
                  f"{info['corrected']} byte(s) corrected)")
            print(describe_header(hdr))
        return rc
    profiles = [args.profile] if args.profile else list(PROFILES)
    print(f"PrintedBck {__version__} - A4 capacity per sheet side (ECC parity {args.ecc:.0%}, {args.dpi} DPI)")
    for name in profiles:
        lay = profile_layout(name, dpi=args.dpi, module_px=args.module_px)
        cap = capacity(lay, args.ecc)
        print(f"\n[{name}] {lay.module_px}x{lay.module_px} px modules @ {lay.dpi} DPI "
              f"({lay.effective_dpi:.0f} effective DPI, {25.4 / lay.effective_dpi:.3f} mm)")
        print(f"  page            : {lay.width} x {lay.height} px")
        print(f"  data grid       : {lay.cols} x {lay.rows} modules, {lay.n_markers} sync markers")
        print(f"  raw data bits   : {cap.data_modules:,} ({cap.raw_bytes:,} B)")
        print(f"  ECC             : {cap.codewords} x RS({cap.n},{cap.k}) + CRC-32 per block")
        print(f"  recoverable     : {cap.payload_bytes:,} B = {cap.payload_bytes / 1000:.1f} kB "
              f"({cap.payload_bytes / 1024:.1f} KiB) per sheet")
        print(f"  burst tolerance : up to {cap.nsym // 2} wrong bytes in every codeword "
              f"(~{cap.codewords * (cap.nsym // 2):,} B per sheet when spread by the interleaver)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="printedbck", description="Cold backup of files on printed A4 sheets.")
    p.add_argument("--version", action="version", version=f"printedbck {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("encode", help="encode a file into printable A4 sheets")
    e.add_argument("input")
    e.add_argument("-o", "--out-dir", required=True)
    e.add_argument("--profile", choices=list(PROFILES), default="reliable")
    e.add_argument("--dpi", type=int, default=600)
    e.add_argument("--module-px", type=int, default=None, help="printer pixels per module (overrides profile)")
    e.add_argument("--ecc", type=float, default=0.25, help="Reed-Solomon parity ratio (default 0.25)")
    e.add_argument("--compress", choices=["zstd", "bzip2", "none"], default="zstd")
    e.add_argument("--encrypt", action="store_true", help="encrypt with AES-256-GCM (password prompt)")
    e.add_argument("--password", help="encryption password (implies --encrypt; prefer the prompt)")
    e.add_argument("--kdf-iterations", type=int, default=DEFAULT_KDF_ITERATIONS)
    e.add_argument("--name", help="file name stored in the header (default: input name)")
    e.add_argument("--pdf", help="also write a print-ready multi-page PDF")
    e.set_defaults(func=cmd_encode)

    d = sub.add_parser("decode", help="restore a file from scanned sheets")
    d.add_argument("images", nargs="+")
    d.add_argument("-o", "--output", required=True, help="output file (or directory)")
    d.add_argument("--password")
    d.set_defaults(func=cmd_decode)

    i = sub.add_parser("info", help="capacity estimates or inspect a scanned sheet header")
    i.add_argument("--profile", choices=list(PROFILES))
    i.add_argument("--dpi", type=int, default=600)
    i.add_argument("--module-px", type=int, default=None)
    i.add_argument("--ecc", type=float, default=0.25)
    i.add_argument("--page", nargs="+", help="scanned sheet image(s) to inspect")
    i.set_defaults(func=cmd_info)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
