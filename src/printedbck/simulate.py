"""Simulated print/scan degradations used by the test-suite and for experiments."""
from __future__ import annotations

import math

import cv2
import numpy as np


def rotate90(img: np.ndarray, quarter_turns: int) -> np.ndarray:
    """Rotate counter-clockwise by 90 degrees * quarter_turns (lossless)."""
    return np.ascontiguousarray(np.rot90(img, quarter_turns))


def tilt_perspective(img: np.ndarray, angle_deg: float = 2.0, warp: float = 0.006,
                     pad: float = 0.04, seed: int = 1) -> np.ndarray:
    """Rotate by a small angle and apply a mild random perspective warp on a white canvas."""
    rng = np.random.default_rng(seed)
    h, w = img.shape[:2]
    p = int(pad * max(h, w))
    src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    cx, cy = (w - 1) / 2, (h - 1) / 2
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    dst = []
    for x, y in src:
        dx, dy = x - cx, y - cy
        rx = cx + ca * dx - sa * dy + p + rng.uniform(-warp, warp) * w
        ry = cy + sa * dx + ca * dy + p + rng.uniform(-warp, warp) * h
        dst.append([rx, ry])
    M = cv2.getPerspectiveTransform(src, np.float32(dst))
    return cv2.warpPerspective(img, M, (w + 2 * p, h + 2 * p), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=255)


def wave(img: np.ndarray, amplitude: float = 4.0, periods: float = 1.5, phase: float = 0.0) -> np.ndarray:
    """Smooth sideways wave (paper curl / uneven feed): row y is shifted by
    amplitude * sin(2 pi periods y / height + phase) pixels."""
    h, w = img.shape[:2]
    ys = np.arange(h, dtype=np.float32)
    shift = amplitude * np.sin(2 * np.pi * periods * ys / h + phase).astype(np.float32)
    map_x = np.arange(w, dtype=np.float32)[None, :] - shift[:, None]
    map_y = np.repeat(ys[:, None], w, axis=1)
    return cv2.remap(img, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)


def blur_noise(img: np.ndarray, sigma: float = 1.0, noise: float = 12.0, contrast: float = 0.75,
               brightness: float = 30.0, gradient: float = 20.0, seed: int = 2) -> np.ndarray:
    """Gaussian blur, contrast/brightness shift, uneven illumination and Gaussian noise."""
    f = cv2.GaussianBlur(img, (0, 0), sigma).astype(np.float32)
    f *= contrast
    f += brightness
    h, w = f.shape
    f += np.linspace(-gradient / 2, gradient / 2, w, dtype=np.float32)[None, :]
    n = np.empty_like(f)
    cv2.randn(n, 0.0, noise) if seed is None else (cv2.setRNGSeed(seed), cv2.randn(n, 0.0, noise))
    f += n
    return np.clip(f, 0, 255).astype(np.uint8)


def smudges(img: np.ndarray, region=None, n_black: int = 4, n_white: int = 4, radius: int = 110,
            line_width: int = 9, seed: int = 3) -> np.ndarray:
    """Draw black blobs (toner smudges / dirt) and white scratches inside region (x0, y0, x1, y1)."""
    rng = np.random.default_rng(seed)
    out = img.copy()
    h, w = out.shape[:2]
    x0, y0, x1, y1 = region or (0, 0, w, h)
    for _ in range(n_black):
        c = (int(rng.uniform(x0 + radius, x1 - radius)), int(rng.uniform(y0 + radius, y1 - radius)))
        axes = (int(radius * rng.uniform(0.6, 1.0)), int(radius * rng.uniform(0.4, 0.9)))
        cv2.ellipse(out, c, axes, float(rng.uniform(0, 180)), 0, 360, 0, -1)
    for _ in range(n_white):
        p1 = (int(rng.uniform(x0, x1)), int(rng.uniform(y0, y1)))
        p2 = (int(rng.uniform(x0, x1)), int(rng.uniform(y0, y1)))
        cv2.line(out, p1, p2, 255, line_width)
    return out
