import copy
import os

import numpy as np
import pytest

from printedbck import DecodeError, MissingSheetsError, PasswordError, decode_images, encode_bytes
from printedbck.header import SheetHeader, decode_header_block, encode_header_block
from printedbck.layout import Layout

from conftest import sha


def roundtrip(data, **kw):
    backup = encode_bytes(data, kw.pop("filename", "file.bin"), **kw)
    res = decode_images(backup.images, password=kw.get("password"))
    assert res.data == data
    assert res.sha256 == sha(data)
    return backup, res


def test_small_text_file():
    data = b"Hello PrintedBck!\nCold backups on paper.\n" * 10
    backup, res = roundtrip(data, filename="hello.txt")
    assert backup.total_sheets == 1
    assert res.filename == "hello.txt"
    assert backup.compression == "zstd"


def test_empty_file():
    roundtrip(b"")


def test_incompressible_random(random_page):
    data, backup = random_page
    assert backup.compression == "none"  # zstd gives no gain -> stored raw
    res = decode_images(backup.images)
    assert res.data == data and res.sha256 == sha(data)
    assert res.pages[0].failed_blocks == 0


def test_compressible_json(json_blob):
    backup, res = roundtrip(json_blob, filename="customers.json")
    assert len(json_blob) > 2 * backup.capacity.payload_bytes   # would need 3+ raw sheets
    assert backup.total_sheets == 1
    assert backup.payload_size < len(json_blob) / 5


@pytest.mark.parametrize("method", ["bzip2", "none"])
def test_other_compression(method, json_blob):
    data = json_blob[:100_000]
    backup, _ = roundtrip(data, compression=method)
    assert backup.compression == method


def test_multi_page_in_order(multi_page):
    data, backup = multi_page
    res = decode_images(backup.images)
    assert res.data == data
    assert sorted(p.sheet for p in res.pages) == [1, 2, 3]


def test_multi_page_out_of_order_and_rotated(multi_page):
    data, backup = multi_page
    imgs = backup.images
    shuffled = [np.rot90(imgs[2], 2), imgs[0], np.rot90(imgs[1], 1)]
    res = decode_images(shuffled)
    assert res.data == data and res.sha256 == sha(data)


def test_missing_sheet_reported(multi_page):
    _, backup = multi_page
    with pytest.raises(MissingSheetsError) as exc:
        decode_images([backup.images[0], backup.images[2]])
    assert exc.value.missing == [2]
    assert exc.value.total == 3
    assert "missing sheet(s) 2 of 3" in str(exc.value)


def test_sheets_from_different_backups_rejected(multi_page):
    _, backup = multi_page
    other = encode_bytes(b"other file", "other.txt")
    with pytest.raises(DecodeError, match="different backups"):
        decode_images([backup.images[0], other.images[0]])


def test_encrypted_roundtrip():
    data = os.urandom(5000) + b"secret" * 1000
    backup = encode_bytes(data, "secret.bin", password="correct horse", kdf_iterations=50_000)
    assert backup.encrypted
    res = decode_images(backup.images, password="correct horse")
    assert res.data == data and res.sha256 == sha(data)
    with pytest.raises(PasswordError):
        decode_images(backup.images, password="wrong")
    with pytest.raises(PasswordError):
        decode_images(backup.images)


def test_header_pack_unpack():
    h = SheetHeader(sheet_index=2, total_sheets=5, file_id=bytes(range(16)), filename="ž" * 40,
                    timestamp=1_800_000_000, original_size=10**9, payload_size=123456, file_sha256=b"\x11" * 32,
                    chunk_offset=99, chunk_length=12345, chunk_sha256=b"\x22" * 32, compression=1, encrypted=True,
                    salt=b"s" * 16, nonce=b"n" * 12, kdf_iterations=600000, ecc_n=255, ecc_k=191, n_codewords=822,
                    dpi=600, module_px=4, sync_spacing=32, profile=1, grid_cols=1165, grid_rows=1480,
                    grid_x0=150, grid_y0=730)
    raw = h.pack()
    assert len(raw) == 240
    back = SheetHeader.unpack(raw)
    assert back.filename == "ž" * 24  # truncated to 48 UTF-8 bytes on a character boundary
    h2 = copy.copy(h)
    h2.filename = back.filename
    assert back == h2


def test_header_block_majority_and_copy_loss():
    lay = Layout()
    h = SheetHeader(0, 1, b"x" * 16, "a", 0, 1, 1, b"\0" * 32, 0, 1, b"\0" * 32, 0, False, b"\0" * 16, b"\0" * 12, 0,
                    255, 191, 1, 600, 4, 32, 1, lay.cols, lay.rows, lay.grid_x0, lay.grid_y0)
    bits = encode_header_block(h.pack())
    damaged = bits.copy()
    damaged[:, :192] = 1                       # copy 1 destroyed
    damaged[:, 192:300] ^= 1                   # copy 2 heavily damaged
    hdr, info = decode_header_block(damaged)
    assert hdr == h and info["copy"] == 2


def test_header_corruption_on_page(random_page):
    data, backup = random_page
    lay = backup.layout
    img = backup.images[0].copy()
    hm, x0, y0 = lay.header_module, lay.header_x0, lay.header_y0
    img[y0:y0 + 20 * hm, x0:x0 + 192 * hm] = 0                         # first copy blacked out
    img[y0 + 5 * hm:y0 + 9 * hm, x0 + 192 * hm:x0 + 576 * hm] = 255    # white scratch across the rest
    res = decode_images([img])
    assert res.data == data
    assert res.pages[0].header_copy in (1, 2, "majority")


def test_unreadable_image_reported():
    blank = np.full((3508, 2480), 255, dtype=np.uint8)
    with pytest.raises(DecodeError, match="no sheet could be decoded"):
        decode_images([blank])


def test_300dpi_variant():
    data = os.urandom(20_000)
    backup, res = roundtrip(data, dpi=300, module_px=2, compression="none")
    assert backup.images[0].shape == (3508, 2480)
