"""Simulated print/scan degradations - every case must restore the file bit-exactly."""
import cv2
import numpy as np
import pytest

from printedbck import decode_images
from printedbck.simulate import blur_noise, rotate90, smudges, tilt_perspective

from conftest import sha


def check(data, img):
    res = decode_images([img])
    assert res.data == data
    assert res.sha256 == sha(data)
    return res.pages[0]


@pytest.mark.parametrize("turns", [1, 2, 3])
def test_rotation(random_page, turns):
    data, backup = random_page
    rep = check(data, rotate90(backup.images[0], turns))
    assert round(rep.rotation) % 360 == (360 - 90 * turns) % 360


def test_tilt_and_perspective(random_page):
    data, backup = random_page
    rep = check(data, tilt_perspective(backup.images[0], angle_deg=2.0, warp=0.006))
    assert abs(rep.rotation - 2.0) < 0.5


def test_blur_noise_brightness_contrast(random_page):
    data, backup = random_page
    check(data, blur_noise(backup.images[0], sigma=1.0, noise=14, contrast=0.7, brightness=40, gradient=30))


def test_smudges_and_scratches(random_page):
    data, backup = random_page
    lay = backup.layout
    region = (lay.grid_x0, lay.grid_y0, lay.grid_x0 + lay.cols * lay.module_px,
              lay.grid_y0 + lay.rows * lay.module_px)
    rep = check(data, smudges(backup.images[0], region, n_black=5, n_white=5, radius=120, line_width=10))
    assert rep.corrected_bytes > 1000          # the damage was real and was repaired by RS
    assert rep.markers_found < rep.markers_total


def test_combined_scan_chain(random_page):
    """Rotation + tilt/perspective + blur/noise/illumination + smudges + JPEG, all at once."""
    data, backup = random_page
    lay = backup.layout
    region = (lay.grid_x0, lay.grid_y0, lay.grid_x0 + lay.cols * lay.module_px,
              lay.grid_y0 + lay.rows * lay.module_px)
    img = smudges(backup.images[0], region, n_black=3, n_white=3, radius=90, seed=11)
    img = tilt_perspective(rotate90(img, 2), angle_deg=-1.5, warp=0.005, seed=5)
    img = blur_noise(img, sigma=0.9, noise=10, contrast=0.8, brightness=25, seed=9)
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    check(data, cv2.imdecode(jpg, cv2.IMREAD_GRAYSCALE))


def test_high_density_degraded(hd_page):
    data, backup = hd_page
    img = tilt_perspective(backup.images[0], angle_deg=1.0, warp=0.004, seed=21)
    img = blur_noise(img, sigma=0.8, noise=10, contrast=0.8, brightness=25, seed=4)
    check(data, img)


def test_high_density_rotation_and_smudges(hd_page):
    data, backup = hd_page
    lay = backup.layout
    region = (lay.grid_x0, lay.grid_y0, lay.grid_x0 + lay.cols * lay.module_px,
              lay.grid_y0 + lay.rows * lay.module_px)
    check(data, rotate90(smudges(backup.images[0], region, n_black=4, n_white=4, radius=100), 3))
