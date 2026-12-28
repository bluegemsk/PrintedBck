import numpy as np
import pytest
import reedsolo

from printedbck.rs import RSCodec


@pytest.mark.parametrize("nsym", [16, 64, 120])
def test_encode_matches_reedsolo(nsym):
    rng = np.random.default_rng(nsym)
    rs = RSCodec(nsym)
    ref = reedsolo.RSCodec(nsym)
    msgs = rng.integers(0, 256, (20, 255 - nsym), dtype=np.uint8)
    cws = rs.encode(msgs)
    for i in range(len(msgs)):
        assert bytes(cws[i]) == bytes(ref.encode(bytes(msgs[i])))


def test_corrects_up_to_t_errors():
    rng = np.random.default_rng(1)
    rs = RSCodec(64)
    msgs = rng.integers(0, 256, (300, 191), dtype=np.uint8)
    cws = rs.encode(msgs)
    bad = cws.copy()
    counts = rng.integers(0, 33, len(bad))
    for i, c in enumerate(counts):
        pos = rng.choice(255, size=c, replace=False)
        bad[i, pos] ^= rng.integers(1, 256, c, dtype=np.uint8)
    data, nerr, ok = rs.decode(bad)
    assert ok.all()
    assert (data == msgs).all()
    assert (nerr == counts).all()


def test_too_many_errors_reported():
    rng = np.random.default_rng(2)
    rs = RSCodec(32)
    cws = rs.encode(rng.integers(0, 256, (50, 223), dtype=np.uint8))
    bad = cws.copy()
    bad[:, :40] ^= 0x5A
    _, _, ok = rs.decode(bad)
    assert not ok.any()


def test_shortened_header_code_against_reedsolo():
    rng = np.random.default_rng(3)
    rs = RSCodec(120, n=240)
    msg = rng.integers(0, 256, 120, dtype=np.uint8)
    cw = rs.encode(msg)
    assert bytes(cw) == bytes(reedsolo.RSCodec(120).encode(bytes(msg)))
    bad = cw.copy()
    bad[rng.choice(240, 60, replace=False)] ^= 0xFF
    data, n, ok = rs.decode(bad)
    assert ok and n == 60 and (data == msg).all()
