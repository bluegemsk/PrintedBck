# Changelog

All notable changes to PrintedBck are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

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

[0.1.1]: https://github.com/bluegemsk/PrintedBck/compare/f877ddf...c3b4fc8
[0.1.0]: https://github.com/bluegemsk/PrintedBck/commit/f877ddf
