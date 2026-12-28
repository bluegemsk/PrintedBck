# PrintedBck

**Cold backups of binary files on printed A4 sheets.** PrintedBck compresses a file,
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

## Contents

- [Density: what is realistic](#density-what-is-realistic)
- [Architecture](#architecture)
- [A4 layout](#a4-layout)
- [Installation](#installation)
- [Usage](#usage)
- [Printing, scanning and media](#printing-scanning-and-media)
- [Testing](#testing)
- [Roadmap](#roadmap)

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

Supported printer resolutions: `--dpi` 300, 600 (default) or 1200. The module grid, and therefore the
capacity, is the same at every supported DPI (reliable = 2 / 4 / 8 px modules, high-density = 3 / 6 px;
high-density is not available at 300 DPI because it would need 1.5 px modules, unless you set
`--module-px` explicitly). Other values are rejected before anything is written, because the fixed page
elements are rounded to whole pixels and would not land where the decoder expects them.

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

Requires Python 3.9+.

```bash
git clone https://github.com/bluegemsk/PrintedBck.git
cd PrintedBck
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
```

Dependencies: NumPy, Pillow, opencv-python-headless, zstandard, cryptography and reedsolo
(used to cross-check the built-in vectorised RS codec).

## Usage

```bash
# capacity of the built-in profiles
printedbck info

# encode (default: reliable profile, zstd, RS 25 %) -> sheets/*.png + a print-ready PDF
printedbck encode backup.tar -o sheets/ --pdf backup.pdf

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
# restore into a directory under the name stored on the sheet (never overwrites without --force)
printedbck decode scans/*.tif -o restored/
```

Encryption and passwords:

* `--password` implies `--encrypt`. An **empty** password (`--password ""`, e.g. from an unset shell
  variable, or an empty `PRINTEDBCK_PASSWORD`) is an error - it never silently produces an
  unencrypted backup.
* `PRINTEDBCK_PASSWORD` alone **does not enable encryption**: without `--encrypt` (or `--password`)
  the backup is written unencrypted. When encrypting, it replaces the interactive prompt; when
  decoding, it is used as the password.

Other CLI behaviour:

* Unreadable inputs among the scans (a stray text file, a missing file, an image too large for
  Pillow's safety limit) are reported and skipped; decoding continues with the other sheets.
* User errors (missing input, missing output or PDF directory, invalid `--ecc`, `--dpi` or
  `--kdf-iterations`) end with a one-line `ERROR: ...` and exit code 2, and are detected before
  any sheet is written or decoded.
* File names are stored as single-line UTF-8 (non-printable characters become `_`, undecodable
  bytes `?`) and cut to 48 bytes; a warning is printed when the name is cut. When restoring into a
  directory, only the base name is used and `..`, `.` or an empty name become `restored.bin`.
* `--pdf` is written page by page, so memory stays flat (about one sheet) for any number of sheets.
* 1200 DPI A4 scans (~139 MP) load without Pillow's decompression-bomb warning; scans beyond
  Pillow's hard limit (~179 MP) are rejected with a hint to crop or lower the resolution.

Example decode output:

```
  scan-2.png: sheet 1/1, rotation 181.5 deg, sync markers 1810/1824, codewords 822,
  corrected 3556 byte errors in 806 codewords (max 11/codeword), failed blocks 0, header copy 0 (0 fixes), 0.53s
recovered    : restored.json (1,024,264 B) from 1 sheet(s)
SHA-256      : d230b8f6...a775  VERIFIED
```

If sheets are missing, the decoder names them (missing sheet(s) 2, 4 of 5); if a sheet has
unrecoverable blocks it tells you which sheet to rescan. Several scans of the same sheet
are merged block by block.

Python API:

```python
from printedbck import encode_bytes, encode_file, decode_images, decode_files

backup = encode_bytes(open("notes.txt", "rb").read(), "notes.txt", profile="reliable")
pages = backup.images                    # list of 4961 x 7016 uint8 arrays (0 = black)
result = decode_images(pages)            # arrays, PIL images or file paths
assert result.data == open("notes.txt", "rb").read()

encode_file("backup.tar", "sheets/", pdf="backup.pdf", profile="high-density", password="...")
decode_files(["scan1.png", "scan2.png"], "restored.tar", password="...")
```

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
pytest -v
```

The suite (`pip install -e ".[test]"`, which also installs reedsolo as the reference RS codec)
runs in about 1-2 minutes (a full 600 DPI A4 sheet encodes in ~0.2 s and decodes in ~0.5-1 s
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

## License

MIT - see [LICENSE](LICENSE). Copyright (c) 2026 BLUEGEM.
