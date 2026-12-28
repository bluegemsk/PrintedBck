"""Command line interface: printedbck encode | decode | info."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
import warnings
from pathlib import Path

from . import __version__
from .constants import DEFAULT_KDF_ITERATIONS
from .layout import PROFILES, SUPPORTED_DPI, capacity, check_dpi, profile_layout


class CLIError(Exception):
    """A user error reported as 'ERROR: ...' with exit code 2."""


def _stdin_is_tty() -> bool:
    """True only if standard input is an interactive terminal.  sys.stdin is None when the
    program was started with standard input closed (some service managers, '<&-' in a shell)."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):  # closed or detached standard input
        return False


def _prompt(text: str) -> str:
    """getpass() that ends cleanly when there is no terminal and no input (cron, CI, pipes,
    closed standard input)."""
    try:
        with warnings.catch_warnings():
            if not _stdin_is_tty():  # no terminal: echo cannot matter, keep stderr clean
                warnings.simplefilter("ignore", getpass.GetPassWarning)
            return getpass.getpass(text)
    except (EOFError, AttributeError, ValueError, OSError):  # no input, or stdin is None/closed
        print(file=sys.stderr)
        raise CLIError("no password given; set PRINTEDBCK_PASSWORD or use --password") from None


def _password(args, confirm: bool) -> str:
    """Password for encryption.  "Not given" (None) and "empty" ("") are different things:
    an empty --password or PRINTEDBCK_PASSWORD is an error, never "no encryption"."""
    if args.password is not None:
        if not args.password:
            raise CLIError("password must not be empty (--password \"\")")
        return args.password
    env = os.environ.get("PRINTEDBCK_PASSWORD")
    if env is not None:
        if not env:
            raise CLIError("password must not be empty (PRINTEDBCK_PASSWORD is set but empty)")
        return env
    pw = _prompt("Password: ")
    if confirm and _prompt("Repeat password: ") != pw:
        raise CLIError("passwords do not match")
    if not pw:
        raise CLIError("password must not be empty")
    return pw


def cmd_encode(args) -> int:
    from .encoder import encode_file

    # --password (even an empty one) implies --encrypt; PRINTEDBCK_PASSWORD alone does not.
    wants_encryption = args.encrypt or args.password is not None
    password = _password(args, True) if wants_encryption else None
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


def _restore_name(stored: str) -> str:
    """Safe file name for restoring into a directory from the name stored on the sheet."""
    name = Path(stored.replace("\\", "/")).name
    return "restored.bin" if name in ("", ".", "..") else name


def cmd_decode(args) -> int:
    from .decoder import DecodeError, PasswordError, _write_output, decode_images

    out = Path(args.output)
    # Path() drops a trailing slash: "-o restored/" must mean a directory, never a file "restored".
    if args.output.endswith(("/", os.sep)) and not out.is_dir():
        raise CLIError(f"output directory does not exist: {out}")
    if not out.is_dir() and not out.parent.is_dir():
        raise CLIError(f"output directory does not exist: {out.parent}")

    if out.is_file() and any(Path(p).exists() and out.samefile(p) for p in args.images):
        raise CLIError(f"output file {out} is one of the input scans")

    def run(pw):
        return decode_images([Path(p) for p in args.images], password=pw, log=lambda s: print("  " + s))

    t0 = time.perf_counter()
    try:
        try:
            res = run(args.password or os.environ.get("PRINTEDBCK_PASSWORD"))
        except PasswordError as exc:
            if args.password or not _stdin_is_tty():
                raise
            print(str(exc))
            res = run(_prompt("Password: "))
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if out.is_dir():
        out = out / _restore_name(res.filename)
        if out.exists() and any(Path(p).exists() and out.samefile(p) for p in args.images):
            raise CLIError(f"output file {out} is one of the input scans")
        if out.exists() and not args.force:
            raise CLIError(f"{out} already exists (name taken from the sheet); use --force to overwrite "
                           f"or give an explicit output file with -o")
    _write_output(out, res.data)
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
        from .decoder import describe_header, read_headers
        rc = 0
        for page in args.page:
            reports = read_headers(page)
            many = len(reports) > 1
            for n, rep in enumerate(reports, 1):
                where = f"{page} [page {n}/{len(reports)}]" if many else page
                if rep.error is not None:
                    print(f"{where}: ERROR: {rep.error}", file=sys.stderr)
                    rc = 2
                    continue
                info = rep.info
                print(f"== {where} (rotation {info['rotation']:.1f} deg, header copy {info['copy']}, "
                      f"{info['corrected']} byte(s) corrected)")
                print(describe_header(rep.header))
        return rc
    check_dpi(args.dpi)
    profiles = [args.profile] if args.profile else list(PROFILES)
    layouts = []
    for name in profiles:  # validate everything before printing anything
        try:
            lay = profile_layout(name, dpi=args.dpi, module_px=args.module_px)
        except ValueError as exc:
            if args.profile:
                raise
            layouts.append((name, None, str(exc)))
            continue
        layouts.append((name, lay, capacity(lay, args.ecc)))
    print(f"PrintedBck {__version__} - A4 capacity per sheet side (ECC parity {args.ecc:.0%}, {args.dpi} DPI)")
    for name, lay, cap in layouts:
        if lay is None:
            print(f"\n[{name}] not available: {cap}")
            continue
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
    e.add_argument("--dpi", type=int, default=600, help=f"printer resolution, one of {SUPPORTED_DPI}")
    e.add_argument("--module-px", type=int, default=None, help="printer pixels per module (overrides profile)")
    e.add_argument("--ecc", type=float, default=0.25, help="Reed-Solomon parity ratio (default 0.25)")
    e.add_argument("--compress", choices=["zstd", "bzip2", "none"], default="zstd")
    e.add_argument("--encrypt", action="store_true",
                   help="encrypt with AES-256-GCM (password from PRINTEDBCK_PASSWORD or a prompt)")
    e.add_argument("--password", help="encryption password (implies --encrypt; must not be empty; prefer the prompt)")
    e.add_argument("--kdf-iterations", type=int, default=DEFAULT_KDF_ITERATIONS)
    e.add_argument("--name", help="file name stored in the header (default: input name)")
    e.add_argument("--pdf", help="also write a print-ready multi-page PDF")
    e.set_defaults(func=cmd_encode)

    d = sub.add_parser("decode", help="restore a file from scanned sheets")
    d.add_argument("images", nargs="+")
    d.add_argument("-o", "--output", required=True, help="output file (or directory)")
    d.add_argument("--password")
    d.add_argument("--force", action="store_true",
                   help="overwrite an existing file when restoring into a directory")
    d.set_defaults(func=cmd_decode)

    i = sub.add_parser("info", help="capacity estimates or inspect a scanned sheet header")
    i.add_argument("--profile", choices=list(PROFILES))
    i.add_argument("--dpi", type=int, default=600, help=f"one of {SUPPORTED_DPI}")
    i.add_argument("--module-px", type=int, default=None)
    i.add_argument("--ecc", type=float, default=0.25)
    i.add_argument("--page", nargs="+", help="scanned sheet image(s) to inspect")
    i.set_defaults(func=cmd_info)
    return p


def _show_warning(message, category, filename, lineno, file=None, line=None):
    print(f"WARNING: {message}", file=sys.stderr)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # never crash on undecodable file names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    args = build_parser().parse_args(argv)
    from .decoder import DecodeError
    with warnings.catch_warnings():
        warnings.simplefilter("always", UserWarning)
        warnings.showwarning = _show_warning
        try:
            return args.func(args)
        except (CLIError, DecodeError, OSError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
