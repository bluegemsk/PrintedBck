import os

import pytest

from printedbck import capacity, encode_bytes, plan_backup, profile_layout


def test_reliable_capacity():
    cap = capacity(profile_layout("reliable"), 0.25)
    assert (cap.n, cap.k) == (255, 191)
    assert 150_000 <= cap.payload_bytes <= 210_000
    assert cap.payload_bytes == 153_714


def test_high_density_capacity():
    cap = capacity(profile_layout("high-density"), 0.25)
    assert 250_000 <= cap.payload_bytes <= 360_000
    assert cap.payload_bytes == 273_581


def test_page_geometry_is_a4_600dpi():
    lay = profile_layout("reliable")
    assert (lay.width, lay.height) == (4961, 7016)
    assert lay.margin >= 140  # >= 6 mm safe print margin


@pytest.mark.parametrize("ecc,lo,hi", [(0.2, 160_000, 175_000), (0.3, 140_000, 150_000)])
def test_ecc_ratio_changes_capacity(ecc, lo, hi):
    assert lo <= capacity(profile_layout("reliable"), ecc).payload_bytes <= hi


@pytest.mark.parametrize("profile", ["reliable", "high-density"])
def test_sheet_count_matches_capacity(profile):
    cap = capacity(profile_layout(profile))
    exact = plan_backup(os.urandom(cap.payload_bytes), compression="none", profile=profile)
    over = plan_backup(os.urandom(cap.payload_bytes + 1), compression="none", profile=profile)
    assert exact.total_sheets == 1 and over.total_sheets == 2


def test_full_capacity_sheet_roundtrip():
    from printedbck import decode_images
    cap = capacity(profile_layout("reliable"))
    data = os.urandom(cap.payload_bytes)
    backup = encode_bytes(data, compression="none")
    assert backup.total_sheets == 1
    assert decode_images(backup.images).data == data
