# PrintedBck sheet format, version 1

This document specifies everything a decoder needs. All scrambling streams are derived
from SHA-256 so the format can be re-implemented without this code base.

## Page geometry (A4, defined at 600 DPI)

Supported printer resolutions are exactly **300, 600, 1200** DPI (`SUPPORTED_DPI`); encoders must not
produce sheets at other resolutions. Geometry is **not** scaled linearly as a whole: every fixed element
is converted separately as

    px(v600) = max(1, round(v600 * dpi / 600))

(the fiducial unit U and the header module are additionally at least 2 px), where `round` is
**round half to even** (Python's `round()`, IEEE 754 default; e.g. round(2.5) = 2, round(3.5) = 4).
Page width/height are round(210 / 25.4 * dpi) and round(297 / 25.4 * dpi) with the same rule, and the
same rule is used everywhere else this document writes `round(...)` (marker positions, nsym).
A decoder locates the header in 600 DPI coordinates; at 300 and 1200 DPI all fixed elements are
exact multiples/halves of the 600 DPI values, so the header lands within 0.13 modules of its
expected position. At other resolutions per-element rounding accumulates to many modules, which is
why they are rejected.

The data module size is PROFILES[profile] * dpi / 600 printer pixels (reliable 4, high-density 3
at 600 DPI) and must be a whole number unless set explicitly: reliable 2/4/8 px and high-density
-/3/6 px at 300/600/1200 DPI. With an explicit module size the stored profile id is 0 (custom)
unless the size equals the profile's own size at that DPI. The module grid is then the same at every
supported DPI, except the reliable grid at 1200 DPI, which is 1165 x 1479 modules instead of
1165 x 1480 (per-element rounding of the data area); it still holds the same 822 codewords, so the
capacity (153,714 B) is unchanged. The grid stored in the header (grid_cols, grid_rows, grid_x0,
grid_y0) is authoritative, and the decoder checks it against its own layout.

| Element | 600 DPI value |
|---|---|
| Page | 4961 x 7016 px (210 x 297 mm) |
| Safe margin M | 150 px (6.35 mm) |
| Fiducial unit U | 24 px (1.016 mm); fiducial = 7U x 7U = 168 px |
| Quiet zone Q | 2U = 48 px |
| Fiducial top-left corners | TL (M, M), TR (W-M-7U, M), BR (W-M-7U, H-M-7U), BL (M, H-M-7U) |
| Text box | x M+7U+Q .. W-M-7U-Q, y M .. M+6*58 (6 lines, 58 px pitch, ~46 px monospace) |
| Header block | 576 x 20 modules of 8 x 8 px, centred horizontally, top y = max(M+7U+Q, text bottom + Q/2) = 522 |
| Data area | x M .. W-M, y header bottom + Q .. H-M-7U-Q; the module grid is centred in it |
| Footer text | between the bottom fiducials |

Fiducial: black 7U square, white 5U square, black 3U core. **The TL fiducial has an extra white
1U hole in its core**; this resolves 0/90/180/270 degree orientation. The decoder also orders the four
fiducials clockwise and checks portrait aspect, and as a last resort tries all four
assignments until a header CRC matches.

Coordinates use the OpenCV pixel-centre convention: the centre of module (r, c) is
grid_x0 + c*mp + (mp-1)/2, grid_y0 + r*mp + (mp-1)/2.

## Sync markers

A marker is a 5 x 5 module footprint: a white ring of one module around a black 3 x 3 core.
Marker rows/columns are round(linspace(0, n-5, count)) with count = max(2, ceil((n-5)/S)+1),
where S is the sync spacing (default 32 modules). Markers are placed at every row/column
combination; their modules carry no data. The decoder template-matches every marker,
refits the homography with RANSAC and interpolates the residual displacement bilinearly
to every module (nonlinear stretch, paper curl, scanner drift).

Reference decoder tolerances (v0.1.3, in modules of the data grid): markers are searched within
3.0 modules of the fiducial-based prediction, then within 1.5 modules of the first refit plus the
smooth distortion measured in the first pass (the residual displacement of the found markers,
median-filtered over the marker grid); RANSAC accepts markers within 3.0 modules of the refitted
homography, and a marker is used for the residual field if its template score exceeds 0.45 and it
lies within 1.2 modules of the distortion-corrected prediction. This keeps smooth sideways waves of
up to 8 px (1.5 periods over the page height, any start position, also with a 3 degree tilt) at
600 DPI readable for both profiles. These are decoder settings, not part of the format.

Sampling (v0.1.6): before the modules are read, the scan is smoothed with a Gaussian of 0.3 modules (at least 0.5 px). If any block then fails its Reed-Solomon decoding or CRC-32, the sheet is read a second time with half that smoothing (0.15 modules, at least 0.3 px), and only blocks that failed before and pass now are taken. The retry recovers sheets whose toner spread narrowed the white gaps; blocks already recovered are kept, so it cannot make a sheet worse. The first two passes decide that a module is black when its brightness is below the local mean (25 x 25 module window), clamped to between 30 % and 70 % of the range between the black and white reference levels [lo, hi]. If blocks still fail after these two passes, the decoder makes up to two further passes with a balanced threshold: first with smoothing of 0.15 modules, then with 0.05 modules (both at least 0.3 px), stopping as soon as every block is read. The balanced threshold uses the local mean over a 101 x 101 module window plus a shift, which is the average of the 45th and 55th percentiles of the difference between the sampled modules and that local mean, and clamps the result to [lo, hi]. The encoder whitens the data so that about half of the modules are black, and this threshold adapts to sheets where toner spread has darkened the white gaps. Each retry also takes only blocks that failed before and pass now. If any block was recovered by a retry, the page report counts those blocks in `retried_blocks` and appends `MARGINAL: <N> blocks needed a retry` to its report line, indicating that the sheet is close to the decoder's limit. If fewer than four corner fiducials are found, the search is repeated after a morphological closing that removes thin dark streaks (for example scanner-glass dust lines) from the reduced image.

## Data path per sheet

1. payload = compress(file) [zstd level 19 | bzip2 -9 | none; falls back to none if not smaller],
   then optionally AES-256-GCM(key = PBKDF2-HMAC-SHA256(password, salt16, iterations),
   nonce12, AAD = "PBCK" || file_id) with the 16-byte tag appended.
2. The payload is cut into sheet chunks of capacity = codewords * (k - 4) bytes.
3. The chunk is zero-padded and split into blocks of k-4 bytes. Each block gets a CRC-32
   (big-endian) of pack("<HI", sheet_index, block_index) || block.
4. Each block + CRC is RS(255, k) encoded (GF(2^8), poly 0x11D, generator 2, fcr 0,
   systematic, parity appended - identical to reedsolo defaults). k = 255 - nsym,
   nsym = 2*round(255*ecc/2) (ecc 0.25 -> RS(255,191)).
5. stream = all codewords concatenated, zero-padded to n_slots = floor(data_modules / 8).
6. Interleave: slots[perm[q]] = stream[q], perm = stable argsort of big-endian uint32 keys
   taken from keystream("PrintedBck/v1/data/perm/" || n_slots_be32, 4*n_slots).
7. Whiten: slots ^= keystream("PrintedBck/v1/data/white/" || n_slots_be32, n_slots).
8. Bits (MSB first) fill the non-marker modules in row-major order; 1 = black.

keystream(label, n) = first n bytes of SHA-256(label || be64(0)) || SHA-256(label || be64(1)) || ...

## Machine-readable header

Fields (little-endian, struct "<4s8B7HqQQQ3I16s32s32s16s12sB48s", 227 bytes):

magic "PBCK", version, flags (bit0 = encrypted), profile (0 custom, 1 reliable,
2 high-density), compression (0 none, 1 zstd, 2 bzip2), ecc_n, ecc_k, module_px,
sync_spacing, dpi, sheet_index (0-based), total_sheets, grid_cols, grid_rows, grid_x0,
grid_y0, timestamp (unix, UTC), original_size, payload_size, chunk_offset, chunk_length,
n_codewords, kdf_iterations, file_id[16], file_sha256[32], chunk_sha256[32], salt[16],
nonce[12], filename_len, filename[48] (UTF-8, truncated on a character boundary).

File name handling (encoder, since v0.1.1): before storing, the name is made valid UTF-8 (bytes that
cannot be decoded, e.g. from a Latin-1 file name, become `?`) and every non-printable
character (newline, tab, ...) becomes `_`. It is then cut to at most 48 UTF-8 bytes on a character
boundary; the encoder warns when a name is cut. Since v0.1.5 the decoder applies the same rule when reading: every non-printable character in the stored name becomes `_`, so a specially made sheet cannot send control characters to the terminal or into a restored file name.
When the command-line decoder restores into a directory, it uses only the base name (after the
last `/` or `\`), maps an empty name, `.` or `..` to `restored.bin`, and refuses to overwrite an
existing file unless `--force` is given.

The fields are zero-padded to 236 bytes and followed by CRC-32 (big-endian) = 240 bytes,
split into two 120-byte messages and encoded as RS(240,120) (50 % parity, 60 correctable
bytes each). The two codewords are byte-interleaved (480 bytes), permuted with
keystream("PrintedBck/v1/header/perm") and, for copy c in 0..2, whitened with
keystream("PrintedBck/v1/header/white/" || byte(c)). Each copy fills a 192 x 20 module region
(row-major, MSB first); the three copies sit side by side in the 576 x 20 header block printed
with 8 x 8 px modules. The decoder tries each copy and finally a bitwise majority vote.

Header validation (decoder, v0.1.2). The CRC only proves the header was read correctly, so
before any value sizes an array, a decoded header is rejected (the sheet is skipped like an
unreadable scan, other sheets are still used) unless: 150 <= dpi <= 2400, 1 <= module_px <= 64,
8 <= sync_spacing <= 255, 4 < ecc_k < ecc_n = 255, total_sheets >= 1,
0 <= sheet_index < total_sheets, compression in {0, 1, 2}, n_codewords >= 1, kdf_iterations >= 1
when encrypted, chunk_length <= n_codewords * (ecc_k - 4),
payload_size <= total_sheets * n_codewords * (ecc_k - 4) and
chunk_offset + chunk_length <= payload_size. The grid fields must equal the grid the decoder
computes from dpi / module_px / sync_spacing, all sheets of one file id must agree on the backup
parameters, and decompression never produces more than original_size bytes.

## Integrity layers

* RS per codeword (corrects up to nsym/2 byte errors in each codeword),
* CRC-32 per block (catches mis-corrections and misplaced blocks),
* SHA-256 per sheet chunk (header field, also printed),
* SHA-256 of the whole original file (header field, also printed),
* AES-GCM tag for encrypted payloads.

Note: for encrypted backups the file SHA-256 is still stored in clear, which lets someone
holding the sheets confirm a guess of the plaintext. Disable it in a future format version if that matters.

## Decoder input files

The reference decoder reads PNG, TIFF, JPEG and other formats supported by Pillow, in any order
and orientation. Every frame of a multi-page TIFF is treated as a separate scan (reported as
`file.tif[0]`, `file.tif[1]`, ...). Inputs that cannot be read (missing, not an image, or larger
than Pillow's hard pixel limit) are reported and skipped; the remaining scans are still decoded.
The page count is read first and each page is opened separately, so a damaged page n is reported
as `file.tif[n]` and pages n+1 ... are still read. Empty images are rejected as unreadable.
Several scans of the same sheet are merged block by block: a block is taken from the first scan
in which its RS decoding and CRC-32 succeed.
