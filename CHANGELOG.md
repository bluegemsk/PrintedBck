# Changelog

All notable changes to PrintedBck are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.6] - 2027-01-02

Fixes for findings K1-K5 of the v0.1.5 test report, with regression tests. The sheet format
(version 1) and the rendered sheets are unchanged; older sheets decode with 0.1.6.

### Fixed

- **K1** High-density sheets with toner spread of about 0.04 mm, scanned at 1200 DPI, can be read
  again even with blur and noise. If blocks still fail after the two existing reading passes, the
  decoder tries two more passes with a balanced threshold derived from the sheet itself (smoothing
  0.15 and 0.05 modules). Only blocks that failed before and now pass their checks are taken.
  The previous passes are unchanged, and clean sheets take no extra time.
- **K2** A restore no longer replaces a write-protected output file. `decode -o` and
  `decode_files()` stop with a permission error and leave the file as it was.
- **K3** A restore succeeds on file systems that refuse permission changes, such as some USB
  sticks and network shares. An error while setting the permissions of the new file is ignored;
  errors while writing or replacing the file are still reported.
- **K4** A sheet recovered with the help of a retry is no longer reported as perfect. Its report
  line ends with `MARGINAL: <N> blocks needed a retry`, and `PageReport.retried_blocks` holds
  that count, because such a sheet is close to the decoder's limit.
- **K5** If the output directory does not allow creating files, the error names that directory
  instead of a hidden temporary file. The restore is still refused, because the file cannot be
  replaced safely there.

### Changed

- Corrected the 0.1.5 changelog entry for J1: that fix covered the reliable profile and clean
  simulated sheets, but not high-density sheets with realistic blur and noise.

## [0.1.5] - 2026-12-28

Fixes for findings J1-J5 of the v0.1.4 test report, with regression tests. The sheet format
(version 1) and the rendered sheets are unchanged; older sheets decode with 0.1.5.

### Fixed

- **J1** With the reliable profile and with clean simulated sheets, toner spread of about one
  printer pixel (0.03-0.04 mm), which grows black areas and narrows white gaps, no longer makes a
  sheet unreadable. High-density sheets with this spread and realistic blur and noise could still
  be unreadable; this was fixed by K1 in 0.1.6. The decoder still reads the sheet with
  the usual smoothing of 0.3 modules; if any block fails, it reads the sheet again with half that
  smoothing and takes only the blocks that failed before and now pass their CRC-32. Blocks already
  recovered are kept, so the retry cannot make a sheet worse, and clean sheets take no extra time.
  The same retry helps when the toner is too thin.
- **J2** A thin black scanner streak (about 3 px at 600 DPI) running through the corner fiducials
  on one side no longer makes the sheet unreadable. If fewer than four fiducials are found, the
  search is repeated after thin dark lines are removed from the reduced image; the normal path is
  unchanged.
- **J3** A restore that fails while writing (for example because the disk is full) no longer
  destroys an existing output file or leaves a partial one. `decode -o` and the API function
  `decode_files()` write to a temporary file in the same directory and rename it over the target
  only when the write is complete. Permissions of an existing file are kept, a new file gets the
  usual permissions (0666 masked by the umask), a symbolic link stays a link and its target is
  replaced, and non-regular files such as `/dev/stdout` are written directly. If removing the
  temporary file fails, the original write error is still reported.
- **J4** Pillow's warning `Truncated File Read` for a structurally damaged TIFF page is hidden
  while the decoder loads the page (the damaged page is still reported), so the two I1 tests pass
  with `pytest -W error` on current Pillow versions.
- **J5** A stored file name is cleaned when the header is read, with the same rule as the encoder:
  every non-printable character becomes `_`. A specially made sheet can no longer send control
  characters to the terminal or create a file with such a name.

## [0.1.4] - 2026-12-28

Fixes for the two low-severity findings I1 and I2 of the v0.1.3 test report, with regression
tests. The sheet format (version 1) and the rendered sheets are unchanged; older sheets decode
with 0.1.4.

### Fixed

- **I1** A multi-page TIFF with a structurally damaged later page (for example a page without its
  `ImageWidth` tag) no longer discards the good pages before it. When counting the pages fails,
  the decoder counts the pages up to and including the first bad one; the good pages before it
  are decoded and used, the damaged page is reported with its index (`file.tif[n]`), and pages
  after it stay unreachable because each TIFF page points to the next. The same applies to an
  opened multi-page PIL image, to `read_headers()` and to `info --page`.
- **I2** When a password is needed but not given and the program was started with standard input
  closed (`sys.stdin` is `None`, for example under some service managers or with `<&-`),
  `encode --encrypt` and `decode` no longer end with an `AttributeError` traceback. They end
  like with standard input from `/dev/null`: exit code 2 and an `ERROR:` message asking for the
  password (`PRINTEDBCK_PASSWORD` or `--password`).

## [0.1.3] - 2026-12-28

Fixes for findings H1-H4 of the v0.1.2 test report, plus a password-prompt polish and regression
tests. The sheet format (version 1) and the rendered sheets are unchanged; older sheets decode
with 0.1.3.

### Fixed

- **H1** A TIFF whose structure is damaged (for example a later page without its `ImageWidth`
  tag, where Pillow raises `TypeError: Missing dimensions`) no longer ends `decode` with a
  traceback: `TypeError` and `LookupError` (`KeyError`, `IndexError`) are treated as unreadable
  input, the file is reported and skipped, and the other scans are used.
- **H2** Wave tolerance no longer depends on where the wave starts: the second sync-marker pass
  searches around the prediction corrected by the smooth distortion measured in the first pass,
  with narrower limits (1.5 modules search, 1.2 modules acceptance). Smooth sideways waves of up
  to 8 px (1.5 periods, 600 DPI) decode bit-exactly in both profiles at every tested start
  position, straight or tilted by 3 degrees.
- **H3** `decode -o` refuses an output file that is one of the input scans (also via a link)
  before decoding, instead of replacing the scan with the restored file. Restoring into a
  directory never replaces an input scan either, not even with `--force`.
- **H4** `pypdfium2>=4.0` (supports Python 3.9+) is part of the `test` extra, so the PDF decode
  test runs in a standard test install even without `pdftoppm` instead of being skipped.
- The `GetPassWarning` (typed password may be echoed) is hidden only when standard input is not
  a terminal; at an interactive terminal it is shown.

### Tests

- 32 new regression tests in `tests/test_regressions_v013.py`; the suite has 183 tests.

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

[0.1.6]: https://github.com/bluegemsk/PrintedBck/compare/v0.1.5...v0.1.6
[0.1.5]: https://github.com/bluegemsk/PrintedBck/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/bluegemsk/PrintedBck/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/bluegemsk/PrintedBck/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/bluegemsk/PrintedBck/compare/c3b4fc8...v0.1.2
[0.1.1]: https://github.com/bluegemsk/PrintedBck/compare/f877ddf...c3b4fc8
[0.1.0]: https://github.com/bluegemsk/PrintedBck/commit/f877ddf
