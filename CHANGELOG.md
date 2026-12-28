# Changelog

All notable changes to PrintedBck are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.2] - 2026-12-28

Fixes for findings G1-G9 of the v0.1.1 test report, plus regression tests. The sheet format
(version 1) and the rendered sheets are unchanged; 0.1.0 and 0.1.1 sheets decode with 0.1.2.

### Fixed

- **G1** Smooth distortion (paper curl, uneven feed) no longer makes sheets unreadable: the
  sync-marker search (3.0 then 2.5 modules), the RANSAC refit threshold (3.0 modules) and the
  marker acceptance limit (2.5 modules) were widened. A 1.5-period sideways wave of 3-6 px at
  600 DPI now decodes bit-exactly in both profiles.
- **G2** `--pdf` pointing to the input file (directly, via a link or another spelling of the path)
  is rejected before any work instead of overwriting the original; sheet PNGs can't overwrite the
  input either.
- **G3** A damaged page of a multi-page TIFF no longer hides the pages after it: the page count is
  read first and each page is loaded with its own error handling, so the damaged page is reported
  as `file.tif[n]` (decode, `read_headers()`, `info --page`) and the others are used.
- **G4** `decode -o restored/` with a trailing slash and a missing directory is an error instead
  of writing a file named `restored`.
- **G5** Minimum Pillow version raised to 9.3 (9.2 writes PDF pages as JPEG, about 15 MB each,
  so `--pdf` memory and size grew with the number of sheets).
- **G6** Pipes and FIFOs are accepted as input again (`printedbck encode <(tar c dir) ...`); only a
  missing path or a directory is rejected.
- **G7** `--encrypt` without a terminal and without a password ends with
  `ERROR: no password given; set PRINTEDBCK_PASSWORD or use --password` instead of an `EOFError`
  traceback (also for the decode password prompt).
- **G8** Header values are validated right after decoding (DPI, module size, sync spacing,
  `4 < ecc_k < ecc_n = 255`, sheet index / total, compression id, codewords, chunk and payload
  sizes); a sheet with invalid values raises `DecodeError` and is skipped while the other sheets
  are still decoded. Sheets of one backup must agree on the backup parameters. Decompression is
  bounded by the original size and its errors (wrong method, corrupt data) become `DecodeError`.
  Empty or malformed arrays raise `DecodeError` instead of `ZeroDivisionError` / `cv2.error`.
- **G9** Re-encoding into a directory that already holds sheets of the same input name prints a
  warning listing the old sheets that remain (nothing is deleted automatically).

### Added

- 52 regression tests in `tests/test_regressions_v012.py`, including a multi-page PDF rendered
  back to 600 DPI images (pdftoppm or pypdfium2) and decoded to the exact original bytes (the
  previous PDF test only decoded the PNG files). The suite has 151 tests.
- `printedbck.simulate.wave()` for smooth sideways wave distortion; `printedbck.decoder.check_header()`.

## [0.1.1] - 2026-12-28

Fixes for findings F1-F13 of the v0.1.0 test report, plus regression tests. The sheet format
(version 1) is unchanged, so sheets made with 0.1.0 decode with 0.1.1.

### Fixed

- **F1** `encode` and `info` accept only `--dpi` 300, 600 or 1200 and reject other values before
  any work. `Layout` still accepts 150-2400 DPI so older sheets can be read.
- **F2** Every page of a multi-page TIFF is decoded; `read_headers()` and `info --page` report
  every page (`[page i/N]`).
- **F3** An empty password (`--password ""`, an empty `PRINTEDBCK_PASSWORD` with `--encrypt`, or
  `password=""` in the API) is an error instead of a silently unencrypted backup.
- **F4** Unreadable inputs among the scans (not an image, missing, too large) are reported and
  skipped; the other scans are still decoded.
- **F5** A page without fiducials raises `DecodeError`; `info --page` reports it and continues
  with the other pages.
- **F6** CLI user errors (`OSError`, `ValueError`) print a one-line `ERROR: ...` and exit with
  code 2. A missing parent directory of the decode output and a missing `--pdf` directory are
  reported before decoding or writing starts.
- **F7** File names are sanitised once to valid single-line UTF-8 (undecodable bytes become `?`,
  non-printable characters `_`), so odd names no longer crash the encoder; console output never
  fails on undecodable names.
- **F8** `--pdf` is written page by page, so memory stays flat (about one sheet) for any number
  of sheets.
- **F9** The encoder warns when a file name is cut to 48 UTF-8 bytes. When restoring into a
  directory, only the base name is used, an empty name, `.` or `..` becomes `restored.bin`, and an
  existing file is not overwritten without the new `--force` option.
- **F10** 1200 DPI A4 scans (~139 MP) load without Pillow's decompression-bomb warning (silenced
  locally only); images above Pillow's hard limit give a clear error with a hint.
- **F11** A profile whose module size is not a whole number of pixels at the chosen DPI
  (`high-density` at 300 DPI) is rejected unless `--module-px` is given; `info --dpi 300` lists it
  as not available.
- **F12** README capacity numbers for `--ecc 0.2` (163,578 B) and `--ecc 0.3` (143,850 B) and the
  note that `PRINTEDBCK_PASSWORD` alone does not enable encryption; `docs/format.md` documents the
  supported DPI and the round-half-to-even rule.
- **F13** `reedsolo` moved to the `test` extra; `license = "MIT"` with `setuptools>=77`; unused
  imports removed.

### Added

- 56 regression tests in `tests/test_regressions.py`, including merging of duplicate scans of the
  same sheet that are damaged in different blocks, and a check that the README capacity numbers
  match the code. The suite has 99 tests.

## [0.1.0] - 2026-12-28

### Added

- Initial release: encoder and decoder for cold backups of binary files on printed A4 sheets.
- Compression (zstd, bzip2 or none), optional AES-256-GCM encryption, interleaved
  Reed-Solomon ECC (default RS(255,191)) with CRC-32 per block and SHA-256 checks.
- A4 layout with corner fiducials, sync marker grid, human-readable header and a
  machine-readable header printed three times with 50 % parity.
- Profiles `reliable` (4x4 px modules, 153,714 B per sheet) and `high-density` (3x3 px,
  273,581 B per sheet) at 600 DPI; 1-bit PNG and multi-page PDF output.
- Command-line interface `printedbck encode | decode | info`, Python API, tests with simulated
  scans, `examples/demo.py`, format specification and print media evaluation.

[0.1.2]: https://github.com/bluegemsk/PrintedBck/compare/c3b4fc8...v0.1.2
[0.1.1]: https://github.com/bluegemsk/PrintedBck/compare/f877ddf...c3b4fc8
[0.1.0]: https://github.com/bluegemsk/PrintedBck/commit/f877ddf
