# PrintedBck

**Cold backups on printed A4 sheets.** PrintedBck compresses a file,
optionally encrypts it, protects it with interleaved Reed-Solomon ECC and CRC-32, and
renders dense black/white module grids that survive an ordinary office laser printer,
years in a drawer and a flatbed scanner. A dedicated decoder rebuilds the file bit-exactly
and verifies its SHA-256.

* ~**154 kB** per A4 side with the **reliable** profile (4x4 printer pixels per module at 600 DPI)
* ~**274 kB** per A4 side with the **high-density** profile (3x3 px per module at 600 DPI)
* more with compressible data (zstd level 19), e.g. 1 MB of JSON fits on one sheet
* any number of sheets, scanned in any order and orientation (0/90/180/270 degrees, tilt, perspective)
* strong per-sheet header: printed for humans and machine-readable with 50 % parity, three times

![Sample sheet](docs/images/sample-sheet.png)

**Status: v0.1.6** (see [CHANGELOG.md](CHANGELOG.md)). All tests so far use simulated scans
(rotation, tilt, perspective, smooth wave distortion, blur, noise, uneven light, smudges, scratches, JPEG). Validation on a
real printer and scanner is still the next step (see the [roadmap](#roadmap)).

## Contents

- [Density: what is realistic](#density-what-is-realistic)
- [Architecture](#architecture)
- [A4 layout](#a4-layout)
- [Installation](#installation)
- [Usage](#usage)
- [Command-line reference](#command-line-reference)
- [Python API](#python-api)
- [Printing, scanning and media](#printing-scanning-and-media)
- [Testing](#testing)
- [Security notes](#security-notes)
- [Roadmap](#roadmap)
- [Changelog and license](#changelog-and-license)

## Density: what is realistic

| System | Data per A4 side | Notes |
|---|---|---|
| Theoretical raw ceiling, 300 DPI, 1 bit/pixel | ~1.1 MB of bits | 2480 x 3508 px; no ECC, no sync, not recoverable in practice |
| [Optar](http://ronja.twibright.com/optar/) | ~100-200 kB | Golay code, calibration grid |
| Custom 2D-symbol thesis designs | ~300 kB | RS, 3x3-module symbols at 600 DPI, dense marker grid |
| [PaperBack](https://3.14.by/en/read/paperback-paper-backup-timecapsule) | ~500 kB claimed (600 DPI, RS) | up to ~3 MB of text with compression; real-world reproducibility is lower |
| **PrintedBck reliable** | **153,714 B** | 4x4 px modules, RS(255,191) + CRC-32, 1824 sync markers |
| **PrintedBck high-density** | **273,581 B** | 3x3 px modules, RS(255,191) + CRC-32, 3150 sync markers |

The design targets reliable recovery at 150-300 kB of incompressible binary data per side
on common office laser printers and flatbed scanners. Density should only be pushed
further after real print/scan testing on your own devices (see the [roadmap](#roadmap)).

Detailed capacity (printedbck info):

| | reliable | high-density |
|---|---|---|
| module | 4 x 4 px @ 600 DPI (0.169 mm, 150 modules/inch) | 3 x 3 px @ 600 DPI (0.127 mm, 200 modules/inch) |
| data grid | 1165 x 1480 modules | 1553 x 1973 modules |
| raw data bits | 1,678,600 (209,825 B) | 2,985,319 (373,164 B) |
| ECC | 822 x RS(255,191) | 1463 x RS(255,191) |
| **recoverable payload** | **153,714 B (150.1 KiB)** | **273,581 B (267.2 KiB)** |
| correctable damage | 32 bytes in every codeword, ~26 kB/sheet when spread | ~46 kB/sheet when spread |

The ECC ratio is configurable: on a reliable sheet `--ecc 0.2` (RS(255,203)) gives 163,578 B (~164 kB),
the default `--ecc 0.25` (RS(255,191)) 153,714 B and `--ecc 0.3` (RS(255,179)) 143,850 B (~144 kB).

Supported printer resolutions: `--dpi` 300, 600 (default) or 1200. The capacity is the same at every
supported DPI (reliable = 2 / 4 / 8 px modules, high-density = 3 / 6 px; high-density is not available
at 300 DPI because it would need 1.5 px modules, unless you set `--module-px` explicitly). The module
grid is the same too, with one exception: the reliable grid at 1200 DPI has 1165 x 1479 modules instead
of 1165 x 1480 because of per-element rounding, but the number of codewords (822) and the capacity do
not change. Other DPI values are rejected before anything is written, because the fixed page elements
are rounded to whole pixels and would not land where the decoder expects them.

## Architecture

```
file ──► SHA-256 ──► compress (zstd | bzip2 | none)
                 ──► optional AES-256-GCM (PBKDF2-HMAC-SHA256, 600k iterations, random salt + nonce)
                 ──► split into sheet chunks (capacity = codewords x 187 B)
per sheet:   blocks of 187 B + CRC-32 (bound to sheet # and block #)
         ──► Reed-Solomon RS(255,191) (vectorised NumPy, reedsolo-compatible)
         ──► byte interleaving across the whole sheet (SHA-256-derived permutation)
         ──► whitening (SHA-256 keystream) ─► bits ─► module grid with sync markers
         ──► page: fiducials + human-readable header + machine header (3 x RS(240,120)) + footer
         ──► lossless 1-bit PNG at 600 DPI (+ optional multi-page PDF)

scan ──► grey ──► corner fiducials (contour hierarchy) ──► orientation (TL hole) ──► homography
     ──► machine header (adaptive threshold, RS + CRC, 3 copies + majority vote)
     ──► sync markers: template matching ─► RANSAC homography ─► residual displacement field
     ──► sample every module centre (vectorised remap) ─► local adaptive threshold
     ──► de-whiten ─► de-interleave ─► RS correction ─► CRC-32 per block
     ──► merge sheets (duplicate scans are merged block by block) ─► chunk SHA-256
     ──► decrypt ─► decompress ─► verify file SHA-256
```

Why it is robust:

* **Interleaving.** Consecutive bytes on paper belong to different codewords, so a scratch,
  a smudge, a crease or a coffee stain becomes a few byte errors in many codewords, each of
  which can fix 32 errors. In the test-suite five black blobs and five white scratches cause
  thousands of byte errors, and all of them are corrected.
* **Whitening** keeps black and white modules balanced for any input (even all-zero files), which
  makes local adaptive thresholding reliable.
* **Geometry in two stages.** Four large fiducials give a coarse homography; ~1800-3150 sync
  markers then fix the residual nonlinear distortion of printer, paper and scanner.
* **Layered integrity:** RS, then CRC-32 per block, then SHA-256 per sheet, then SHA-256 of the file.
* **Version-independent scrambling:** permutation and whitening come from SHA-256, not a library
  PRNG, so sheets printed today decode with a re-implementation decades later.
  The complete format is specified in [docs/format.md](docs/format.md).

## A4 layout

```
 ┌──────────────────────────────── 210 mm (4961 px @ 600 DPI) ────────────────────────────────┐
 │  6.35 mm safe margin                                                                       │
 │  ┏━━━━━┓  PrintedBck cold backup | Sheet 2 / 5 | File: archive.tar          ┏━━━━━┓        │
 │  ┃ ┏━┓ ┃  Created: 2026-12-28 ... UTC | File ID ... | Format v1             ┃ ┏━┓ ┃        │
 │  ┃ ┃○┃ ┃  File SHA-256: 66aea448...                                         ┃ ┃■┃ ┃  TR    │
 │  ┃ ┗━┛ ┃  Sheet data SHA-256: ... | payload bytes ...                       ┃ ┗━┛ ┃        │
 │  ┗━━━━━┛  Original / payload size, compression, encryption, profile, ECC    ┗━━━━━┛        │
 │   TL (white centre hole = orientation)                                                     │
 │  ▓▓▓▓▓▓▓▓ machine-readable header: 576 x 20 modules @ 8x8 px, 3 copies ▓▓▓▓▓▓▓▓            │
 │                                                                                            │
 │  ░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░  │
 │  ░░ data grid: 4x4 px (reliable) or 3x3 px (high-density) modules ░░░░░░░░░░░░░░░░░░░░░░░  │
 │  ░░ ■ sync marker every 32 modules (5x5 footprint: white ring, black 3x3 core) ░░░░░░░░░  │
 │  ░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░  │
 │                                   ...                                    297 mm (7016 px)  │
 │  ┏━━━━━┓  Restore: scan at >= 600 DPI, printedbck decode <scans> -o <file>  ┏━━━━━┓        │
 │  ┃ BL  ┃  Print at 100 % scale ... Sheet 2 / 5                              ┃ BR  ┃        │
 │  ┗━━━━━┛                                                                    ┗━━━━━┛        │
 └────────────────────────────────────────────────────────────────────────────────────────────┘
```

| Header region (top-left) | Data modules, 1:1 zoomed |
|---|---|
| ![corner](docs/images/sample-sheet-corner.png) | ![zoom](docs/images/sample-modules-zoom.png) |

The human-readable header contains the file name, Sheet N / Total, UTC timestamp, file
SHA-256, sheet-data SHA-256 and byte range, original and payload size, compression,
encryption, profile and ECC parameters. The machine-readable header stores the same
metadata plus everything needed to decode the grid (see [docs/format.md](docs/format.md)).

## Installation

Requires Python 3.9+. The package metadata uses `license = "MIT"`, so building needs
`setuptools>=77` (pip installs a suitable version automatically).

```bash
git clone https://github.com/bluegemsk/PrintedBck.git
cd PrintedBck
python3 -m venv .venv
. .venv/bin/activate
pip install -e .            # runtime only
pip install -e ".[test]"    # plus pytest, reedsolo and pypdfium2, to run the test suite
```

Runtime dependencies: NumPy, Pillow (9.3 or newer), opencv-python-headless, zstandard and cryptography.
The Reed-Solomon codec is built in (vectorised NumPy); reedsolo is only a test dependency, used
to cross-check that codec. pypdfium2 (test extra) renders the generated PDF in the PDF decode
test when `pdftoppm` (poppler-utils) is not installed, so that test never has to be skipped. After installation the `printedbck` command is on the PATH;
`python -m printedbck` works as well.

## Usage

```bash
# capacity of the built-in profiles
printedbck info

# encode (default: reliable profile, zstd, RS 25 %) -> sheets/*.png + a print-ready PDF
printedbck encode backup.tar -o sheets/ --pdf backup.pdf
# input from a pipe / process substitution works too
printedbck encode <(tar c documents/) -o sheets/ --name documents.tar

# denser, encrypted (password prompt; or --password / PRINTEDBCK_PASSWORD)
printedbck encode keys.kdbx -o sheets/ --profile high-density --encrypt
# non-interactive: the variable is only used together with --encrypt
PRINTEDBCK_PASSWORD="$BACKUP_PW" printedbck encode keys.kdbx -o sheets/ --encrypt

# custom geometry / ECC
printedbck encode data.bin -o sheets/ --dpi 600 --module-px 5 --ecc 0.30 --compress bzip2

# inspect the machine-readable header of a scan
printedbck info --page scans/page1.png

# restore: scans in any order / orientation, PNG, TIFF (also multi-page) or JPEG
printedbck decode scans/*.tif -o restored.tar
# restore into an existing directory under the name stored on the sheet (never overwrites without --force);
# a trailing slash always means a directory: if it does not exist, this is an error
printedbck decode scans/*.tif -o restored/
```

Encryption and passwords:

* `--password` implies `--encrypt`. An **empty** password (`--password ""`, e.g. from an unset shell
  variable, or an empty `PRINTEDBCK_PASSWORD`) is an error - it never silently produces an
  unencrypted backup.
* `PRINTEDBCK_PASSWORD` alone **does not enable encryption**: without `--encrypt` (or `--password`)
  the backup is written unencrypted. When encrypting, it replaces the interactive prompt; when
  decoding, it is used as the password.
* Without a terminal (cron, CI) and without `--password` / `PRINTEDBCK_PASSWORD`, `--encrypt` ends
  with `ERROR: no password given; set PRINTEDBCK_PASSWORD or use --password` (exit code 2).

Other CLI behaviour:

* Unreadable inputs among the scans (a stray text file, a missing file, an image too large for
  Pillow's safety limit) are reported and skipped; decoding continues with the other sheets. A
  damaged page of a multi-page TIFF is reported as `file.tif[n]` and the following pages are still
  read. A sheet whose header carries impossible values (faulty or hostile software) is skipped the
  same way.
* User errors (missing input, a missing parent directory of the decode `-o` file, a missing
  directory for `--pdf`, invalid `--ecc`, `--dpi` or `--kdf-iterations`, an empty password, a
  profile that does not fit the DPI) end with a one-line `ERROR: ...` on stderr and exit code 2,
  without a traceback. Parameter and `--pdf` directory errors are detected before any sheet is
  written. A missing `encode -o` directory is created (including parent directories).
* `decode -o` refuses an output file that is one of the input scans (also via a hard or symbolic
  link), and restoring into a directory never replaces an input scan, not even with `--force`.
* A restore writes the output to a temporary file in the same directory and then replaces the
  target in one step. An existing write-protected output file is not replaced. Permissions are
  kept or set as usual when the file system allows it; if the file system refuses to change
  permissions, the restored data is still saved. If the target file is hard-linked, this atomic
  replacement updates only the target filename, and the other hard links keep the old content.
* The encoder never overwrites its own input: `--pdf` pointing to the input file (also via a link
  or another spelling of the path) is rejected before any work. The input may be a regular file or
  a pipe (`<(tar c dir)`, FIFO); a directory is rejected.
* If the `encode -o` directory already holds sheet PNGs of an earlier backup of the same input
  name, a `WARNING:` lists the ones that will remain and do not belong to the new backup (they are
  never deleted automatically; remove them before printing or decoding `*.png`).
* File names are stored as single-line UTF-8 (non-printable characters become `_`, undecodable
  bytes `?`) and cut to 48 bytes; a warning is printed when the name is cut. When restoring into a
  directory, only the base name is used and `..`, `.` or an empty name become `restored.bin`.
* `--pdf` is written page by page, so memory stays flat (about one sheet) for any number of sheets.
* 1200 DPI A4 scans (~139 MP) load without Pillow's decompression-bomb warning; scans beyond
  Pillow's hard limit (~179 MP) are rejected with a hint to crop or lower the resolution.

Example decode output (the per-sheet numbers vary slightly between runs of the simulation):

```
  scan-2.png: sheet 1/1, rotation 181.5 deg, sync markers 1809/1824, codewords 822,
  corrected 3524 byte errors in 809 codewords (max 12/codeword), failed blocks 0, header copy 0 (0 fixes), 0.66s
recovered    : restored.json (1,024,264 B) from 1 sheet(s)
original name: demo.json
SHA-256      : d230b8f6ba4a82c62f57bfe7d9a6b66c7923c1e9deb1c4214f3997d1db73a775  VERIFIED
corrected    : 3524 byte error(s) in total; 0.7s
```

If a sheet was read only because a retry rescued some of its blocks, its line ends with
`MARGINAL: <N> blocks needed a retry` (`PageReport.retried_blocks` in the API). The data is still
verified, but the sheet is close to the decoder's limit: rescan at a higher resolution, or check the
printer and toner. When testing a printer, accept it only if no retry was needed and `max` is below
about 10 of 32 (a rough guide).

If sheets are missing, the decoder names them (missing sheet(s) 2, 4 of 5); if a sheet has
unrecoverable blocks it tells you which sheet to rescan. Several scans of the same sheet
are merged block by block.

## Command-line reference

`printedbck --version` prints the version; `printedbck <command> --help` shows the same options.

### `printedbck encode INPUT -o OUT_DIR [options]`

Writes `OUT_DIR/<name>-sheet-NNN-of-MMM.png` (lossless 1-bit PNG). `OUT_DIR` is created if missing;
if it already contains sheets of an earlier backup with the same `<name>`, a warning is printed.
`INPUT` can be a file or a pipe.

| Option | Default | Meaning |
|---|---|---|
| `-o`, `--out-dir OUT_DIR` | required | directory for the sheet PNGs |
| `--profile {reliable,high-density}` | `reliable` | 4 or 3 printer pixels per module at 600 DPI |
| `--dpi {300,600,1200}` | `600` | printer resolution; other values are rejected |
| `--module-px N` | profile value | printer pixels per module, overrides the profile (the sheet is then marked `custom` if it differs) |
| `--ecc RATIO` | `0.25` | Reed-Solomon parity ratio, 0.02-0.6 (0.25 = RS(255,191)) |
| `--compress {zstd,bzip2,none}` | `zstd` | zstd level 19 or bzip2 level 9; falls back to `none` if compression does not help |
| `--encrypt` | off | AES-256-GCM; password from `PRINTEDBCK_PASSWORD` or an interactive prompt (asked twice) |
| `--password PW` | none | encryption password, implies `--encrypt`; must not be empty; visible in the process list, so prefer the prompt or the variable |
| `--kdf-iterations N` | `600000` | PBKDF2-HMAC-SHA256 iterations, 1-4294967295 |
| `--name NAME` | input file name | file name stored in the sheet header |
| `--pdf FILE` | none | also write a print-ready multi-page PDF, page by page (low memory); the directory of `FILE` must exist and `FILE` must not be the input file |

### `printedbck decode IMAGES... -o OUTPUT [options]`

`IMAGES` are scans in any order and orientation: PNG, TIFF (single- or multi-page), JPEG, or other
formats Pillow can read. Every frame of a multi-page TIFF is decoded.

| Option | Default | Meaning |
|---|---|---|
| `-o`, `--output OUTPUT` | required | output file, or an existing directory to restore under the stored file name (`OUTPUT/` with a trailing slash must be an existing directory) |
| `--password PW` | `PRINTEDBCK_PASSWORD` or prompt | password for encrypted backups |
| `--force` | off | overwrite an existing file when restoring into a directory (an explicit output file is overwritten, unless it is one of the input scans or write-protected) |

When `OUTPUT` is an existing directory, the stored name is reduced to its base name, an empty name,
`.` or `..` becomes `restored.bin`, and an existing file is not overwritten unless `--force` is given.
The parent directory of an output file must exist. Exit code 0 on success, 2 on error.

### `printedbck info [options]`

Without `--page`, prints the capacity of the built-in profiles.

| Option | Default | Meaning |
|---|---|---|
| `--profile {reliable,high-density}` | both | show one profile only |
| `--dpi {300,600,1200}` | `600` | printer resolution; at 300 DPI `high-density` is listed as not available unless `--module-px` is given |
| `--module-px N` | profile value | printer pixels per module |
| `--ecc RATIO` | `0.25` | parity ratio used for the estimate |
| `--page IMAGES...` | none | decode and print the machine-readable header of scanned sheets; every page of a multi-page TIFF is listed as `[page i/N]`; unreadable or blank pages print `ERROR: ...` and the exit code is 2, the other pages are still shown |

## Python API

```python
from printedbck import encode_bytes, encode_file, decode_images, decode_files, read_header, read_headers

backup = encode_bytes(open("notes.txt", "rb").read(), "notes.txt", profile="reliable")
pages = backup.images                    # list of 4961 x 7016 uint8 arrays (0 = black)
result = decode_images(pages)            # arrays, PIL images or file paths (multi-page TIFFs too)
assert result.data == open("notes.txt", "rb").read()

encode_file("backup.tar", "sheets/", pdf="backup.pdf", profile="high-density", password="...")
decode_files(["scan1.png", "scan2.png"], "restored.tar", password="...")

hdr, info = read_header("scan1.png")      # (SheetHeader, info dict) of one sheet / the first TIFF page
for rep in read_headers("scans.tif"):     # every page of a multi-page file: HeaderReport objects
    print(rep.source, rep.header.sheet_index + 1 if rep.header else rep.error)
```

`encode_bytes`, `encode_file` and `plan_backup` accept `profile`, `dpi`, `module_px`, `ecc`,
`compression`, `password` (`None` = no encryption, `""` raises `ValueError`), `kdf_iterations`,
`timestamp`, `file_id` and `sync_spacing`.
Decoding errors raise `DecodeError` (subclasses `MissingSheetsError` and `PasswordError`).

See [examples/demo.py](examples/demo.py) for a complete script (API, simulated damage, CLI).

## Printing, scanning and media

**Printing**

* Laser printer, 600 DPI (or 1200), black only, toner saving off, highest darkness that does not bleed.
* Print the PNG/PDF at **100 % / actual size** - never "fit to page" (scaling destroys the module grid).
* One-sided printing is the default. Duplex is possible on opaque 100-120 gsm paper, but test show-through first.
* After printing, run a test decode of a scan of each sheet before you put the sheets away.

**Scanning**

* Flatbed, 600 DPI for reliable, **1200 DPI recommended for high-density**; grey or B/W, saved as
  PNG or TIFF (lossless). JPEG works at high quality but is not recommended.
* Scan high-density at 1200 DPI, and do not scan any sheet below 600 DPI. In simulations,
  high-density sheets with about 0.04 mm of toner spread were fully recovered at 1200 DPI but not
  at 600 DPI; reliable sheets with the same spread failed at 300 and 400 DPI. Use reliable for
  business data, and high-density only if your own printer passes a test without any `MARGINAL:` report.
* Disable "descreen", sharpening and auto-cropping; keep the page flat (lid closed).
* Any orientation is fine; small tilt is corrected automatically. All four corner fiducials must be visible.

**Media** - summary of [docs/media-evaluation.md](docs/media-evaluation.md):

* **Default: matte archival ISO 9706 laser paper, 90-120 gsm.** Best mix of contrast, toner
  anchoring, reliable feeding, cost (~£0.04-0.11 per sheet) and archival life (several hundred years).
* **Waterproof / tear-resistant backups: opaque white synthetic laser paper** such as **Teslin** or
  **Xerox NeverTear**. It scans exactly like paper, so the decoder needs no changes.
* **Clear PET / acetate / OHP film is not recommended on standard reflective flatbeds.** Light
  crosses the film twice over a white backing; a ~100 µm film gap shifts edges by ~2.4 px at
  600 DPI (comparable to a 3-4 px module), glossy film adds glare and Newton's rings, laser toner
  on film is often not fully opaque, PET must be printed with the cooler "Transparency" setting
  (weaker fusing, toner more prone to flaking), and it costs ~5-10x more (~£0.40-0.60 per sheet).
  Acetate softens at ~60-97 °C (melts in a laser fuser) and degrades by vinegar syndrome; inkjet
  film smears and is not archival. Clear laser PET only makes sense with a transparency-unit
  (backlit) scanner, as an experiment.
* Storage: dark, dry, cool; archival polyester sleeves or interleaved unbuffered paper; keep
  a second set in another place.

## Testing

```bash
pip install -e ".[test]"
pytest -v -W error
```

The suite has **220 tests**; v0.1.6 passes all of them, with no warnings even under `-W error`.
It needs the test extra (`pip install -e ".[test]"`, which also installs reedsolo as the
reference RS codec and pypdfium2 for the PDF decode test) and runs in about 1-2 minutes (a full 600 DPI A4 sheet encodes in ~0.2 s and decodes in ~0.5-1 s
thanks to vectorised NumPy/OpenCV code):

* Reed-Solomon: bit-identical to reedsolo, correction of up to t errors, failure detection.
* Round trips: small text, empty file, incompressible random data, compressible JSON, bzip2/none,
  multi-page (in order, shuffled and rotated), missing sheet, mixed backups, AES-256-GCM (right/wrong/missing
  password), header corruption (one copy blacked out + scratch), 300 DPI variant, full-capacity sheet.
* **Simulated print/scan degradation** (each must restore the file bit-exactly, SHA-256 verified):
  90/180/270 degree rotation, 2 degree tilt + perspective warp, Gaussian blur + noise + brightness/contrast
  shift + uneven illumination, black smudges and white scratches over the data, a combined chain
  (smudges + 180 degrees + tilt/perspective + blur/noise + JPEG) and high-density variants.
* Capacity assertions (150-210 kB reliable, 250-360 kB high-density) and CLI smoke tests.
* Regression tests for every finding of the v0.1.0 test report (`tests/test_regressions.py`):
  round trips at 300/600/1200 DPI, rejected DPI values, multi-page TIFF (decode and `info --page`),
  empty passwords, unreadable files among scans, blank pages in `info --page`, clean CLI errors,
  odd file names, page-by-page PDF memory, safe restore names, large scans, profile checks,
  documentation numbers, packaging, and merging duplicate scans with different damaged blocks.
* Regression tests for every finding of the v0.1.1 test report (`tests/test_regressions_v012.py`):
  smooth sideways wave distortion (1.5 periods, 3-6 px at 600 DPI) for both profiles, `--pdf` equal
  to the input (same path, symlink, relative spelling), a damaged first page of a multi-page TIFF,
  `-o dir/` for a missing directory, the Pillow minimum version, input from a FIFO and from process
  substitution, `--encrypt` without a terminal, crafted invalid headers and wrong compression ids,
  empty arrays, the warning about old sheets, and a multi-page PDF rendered back to 600 DPI
  (pdftoppm or pypdfium2) and decoded bit-exactly.
* Regression tests for every finding of the v0.1.2 test report (`tests/test_regressions_v013.py`):
  a TIFF whose structure makes Pillow raise `TypeError` is skipped while the valid scans restore
  the file, smooth sideways waves of 6 and 8 px at three start positions (straight and tilted by
  3 degrees) for both profiles, `decode -o` pointing to an input scan (same path, hard link, or a
  directory restore onto the scan, also with `--force`), pypdfium2 available and the PDF decode
  test run through pypdfium2, and no `GetPassWarning` when there is no terminal.
* Regression tests for both findings of the v0.1.3 test report (`tests/test_regressions_v014.py`):
  the good pages before a structurally damaged page of a multi-page TIFF are decoded and restore
  the file (decode, `read_headers()` and `info --page`), and `encode --encrypt` / `decode` end
  with a clean error instead of a traceback when a password is needed and standard input is
  closed.
* Regression tests for every finding of the v0.1.4 test report (`tests/test_regressions_v015.py`):
  toner spread and thin toner of 1 px on every edge for both profiles, 4 % dust on high-density,
  a 3 px black streak through the left or right corner fiducials, a failed write over an existing
  file from the CLI and from `decode_files()` (old content and mode kept, no temporary file left),
  writing through a symbolic link, `/dev/stdout`, and control characters in a stored file name.
* Regression tests for every finding of the v0.1.5 test report (`tests/test_regressions_v016.py`):
  high-density with 0.042 mm of toner spread, blur, noise and tilt at 1200 DPI, a write-protected
  output file, file systems that refuse permission changes, the `MARGINAL:` report marker, and
  the error message for a read-only output directory.

## Security notes

* Encryption is optional AES-256-GCM with a key from PBKDF2-HMAC-SHA256 (600,000 iterations by
  default, random 16-byte salt and 12-byte nonce). An empty password is rejected.
* For encrypted backups the SHA-256 of the **original, unencrypted file** is still stored in clear in
  every sheet header and printed in the human-readable header. Someone holding the sheets can use it
  to confirm a guess of a known file. An option to omit it is on the [roadmap](#roadmap).
* File name, sizes, timestamp and compression/encryption settings are also stored in clear.
* `--password PW` on the command line can be seen by other users in the process list; prefer the
  interactive prompt or `PRINTEDBCK_PASSWORD`.
* The decoder restores only the base name stored on the sheet and never writes outside the target
  directory; it does not overwrite an existing file in a directory without `--force`.

## Roadmap

1. **Real print/scan campaign** on several laser printers and scanners (300/600/1200 DPI scans),
   measuring raw bit-error rates per profile, then tuning the default ECC ratio.
2. Erasure decoding: detect smudged regions and mark them as erasures (doubles RS strength there).
3. Cross-sheet parity sheets (e.g. one RS parity sheet per N sheets) to survive a lost sheet.
4. Optional bigger RS codes or LDPC for higher density; experiments with 2x2 px modules at 1200 DPI.
5. Symbol shaping (constant-weight / RLL module patterns) to fight toner spread at high density.
6. Faster native decoder (Rust/C) and a standalone, dependency-light reference decoder for archives.
7. Optional printed decoder specification sheet and QR code with the project URL on every sheet.
8. Option to omit the plaintext SHA-256 from encrypted backups.

## Changelog and license

Release notes: [CHANGELOG.md](CHANGELOG.md).

MIT - see [LICENSE](LICENSE). Copyright (c) 2026 BLUEGEM.
