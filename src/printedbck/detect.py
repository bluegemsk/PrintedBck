"""Scan geometry: fiducial detection, orientation, homography and sync-grid refinement."""
from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from itertools import combinations

import cv2
import numpy as np

from .layout import Layout


class DetectionError(ValueError):
    pass


@dataclass
class Fiducial:
    cx: float
    cy: float
    size: float
    has_hole: bool


def to_gray(img) -> np.ndarray:
    a = np.asarray(img)
    if a.size == 0 or 0 in a.shape:
        raise DetectionError(f"empty image (shape {a.shape})")
    if a.ndim == 3 and a.shape[2] == 1:
        a = a[:, :, 0]
    if a.ndim not in (2, 3) or (a.ndim == 3 and a.shape[2] not in (3, 4)):
        raise DetectionError(f"not a grey, RGB or RGBA image (shape {a.shape})")
    if a.dtype == bool:
        a = a.astype(np.uint8) * 255
    if a.ndim == 3:
        code = cv2.COLOR_RGBA2GRAY if a.shape[2] == 4 else cv2.COLOR_RGB2GRAY
        a = cv2.cvtColor(np.ascontiguousarray(a), code)
    if a.dtype == np.uint16:
        a = (a // 257).astype(np.uint8)
    elif a.dtype != np.uint8:
        a = np.clip(a, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(a)


def apply_h(H: np.ndarray, x, y):
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    w = H[2, 0] * x + H[2, 1] * y + H[2, 2]
    return (H[0, 0] * x + H[0, 1] * y + H[0, 2]) / w, (H[1, 0] * x + H[1, 1] * y + H[1, 2]) / w


# -- fiducials ------------------------------------------------------------
def _candidates(img: np.ndarray, min_frac: float, max_frac: float):
    blur = cv2.GaussianBlur(img, (3, 3), 0)
    _, bw = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    contours, hier = cv2.findContours(bw, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if hier is None:
        return []
    hier = hier[0]
    total = float(img.shape[0] * img.shape[1])
    area_cache = {}

    def area(i):
        if i not in area_cache:
            area_cache[i] = cv2.contourArea(contours[i])
        return area_cache[i]

    def largest_child(i):
        j, best, best_a, n = hier[i][2], -1, 0.0, 0
        while j >= 0 and n < 2000:
            a = area(j)
            if a > best_a:
                best, best_a = j, a
            j = hier[j][0]
            n += 1
        return best, best_a

    out = []
    for i in np.flatnonzero(hier[:, 2] >= 0):
        a = area(i)
        if not (min_frac * total <= a <= max_frac * total):
            continue
        (_, _), (rw, rh), _ = cv2.minAreaRect(contours[i])
        if rw <= 0 or rh <= 0 or not (0.6 < rw / rh < 1.67) or a / (rw * rh) < 0.75:
            continue
        j, aj = largest_child(i)
        if j < 0 or not (0.28 < aj / a < 0.78):
            continue
        k, ak = largest_child(j)
        if k < 0 or not (0.07 < ak / a < 0.35):
            continue
        h, ah = largest_child(k)
        hole = h >= 0 and 0.004 < ah / a < 0.07
        m = cv2.moments(contours[i])
        if m["m00"] <= 0:
            continue
        out.append((m["m10"] / m["m00"], m["m01"] / m["m00"], math.sqrt(a), hole))
    return out


def find_fiducials(gray: np.ndarray) -> list:
    """Locate the four corner fiducials (any orientation) in a grey image."""
    found = _find_fiducials(gray, False)
    if len(found) < 4:  # thin dark streaks can join a fiducial to its surroundings
        found = max(found, _find_fiducials(gray, True), key=len)
    return _select4(found)


def _find_fiducials(gray: np.ndarray, remove_streaks: bool) -> list:
    h, w = gray.shape
    scale = min(1.0, 2000.0 / max(h, w))
    small = gray
    if scale < 1.0:
        small = cv2.resize(gray, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                           interpolation=cv2.INTER_AREA)
    if remove_streaks:
        small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    found = []
    for cx, cy, size, hole in _candidates(small, 1.0e-4, 8e-3):
        X, Y, S = cx / scale, cy / scale, size / scale
        pad = int(S * 0.4) + 4
        x0, y0 = max(0, int(X - S / 2 - pad)), max(0, int(Y - S / 2 - pad))
        x1, y1 = min(w, int(X + S / 2 + pad)), min(h, int(Y + S / 2 + pad))
        sub = _candidates(gray[y0:y1, x0:x1], 0.05, 0.95)
        if sub:
            sx, sy, ss, sh = max(sub, key=lambda c: c[2])
            found.append(Fiducial(x0 + sx, y0 + sy, ss, bool(sh or hole)))
        else:
            found.append(Fiducial(X, Y, S, bool(hole)))
    return found


def _select4(fids: list) -> list:
    if len(fids) < 4:
        raise DetectionError(f"found {len(fids)} corner fiducial(s); all 4 must be visible")
    if len(fids) == 4:
        return fids
    fids = sorted(fids, key=lambda f: -f.size)[:10]
    best, best_key = None, None
    for combo in combinations(fids, 4):
        sizes = np.array([f.size for f in combo])
        spread = sizes.std() / sizes.mean()
        hull = cv2.convexHull(np.array([[f.cx, f.cy] for f in combo], dtype=np.float32))
        key = (spread > 0.2, -cv2.contourArea(hull))
        if best_key is None or key < best_key:
            best, best_key = list(combo), key
    return best


def orientation_candidates(fids: list) -> list:
    """Possible [TL, TR, BR, BL] assignments, most likely first."""
    cx = sum(f.cx for f in fids) / 4
    cy = sum(f.cy for f in fids) / 4
    cyc = sorted(fids, key=lambda f: math.atan2(f.cy - cy, f.cx - cx))  # clockwise on screen
    rots = [cyc[s:] + cyc[:s] for s in range(4)]

    def rank(o):
        tl, tr, _, bl = o
        portrait = math.hypot(tr.cx - tl.cx, tr.cy - tl.cy) < math.hypot(bl.cx - tl.cx, bl.cy - tl.cy)
        return (0 if tl.has_hole else 1, 0 if portrait else 1)

    return sorted(rots, key=rank)


def homography_from_fiducials(layout: Layout, order: list) -> np.ndarray:
    src = np.array(layout.fiducial_centers(), dtype=np.float32)
    dst = np.array([[f.cx, f.cy] for f in order], dtype=np.float32)
    return cv2.getPerspectiveTransform(src, dst)


def rotation_degrees(order: list) -> float:
    tl, tr = order[0], order[1]
    return math.degrees(math.atan2(tr.cy - tl.cy, tr.cx - tl.cx)) % 360.0


def module_scale(H: np.ndarray, layout: Layout, size: float) -> float:
    """Image pixels covered by 'size' layout pixels near the page centre."""
    cx, cy = layout.width / 2.0, layout.height / 2.0
    x0, y0 = apply_h(H, cx, cy)
    x1, y1 = apply_h(H, cx + 10 * size, cy)
    x2, y2 = apply_h(H, cx, cy + 10 * size)
    return float((math.hypot(x1 - x0, y1 - y0) + math.hypot(x2 - x0, y2 - y0)) / 20.0)


# -- sampling -------------------------------------------------------------
@dataclass
class Field:
    """Residual displacement field measured at the sync markers."""
    xs: np.ndarray   # marker centre x (layout coords)
    ys: np.ndarray
    dx: np.ndarray   # (len(ys), len(xs)) image-pixel displacement
    dy: np.ndarray

    def at(self, xs, ys):
        fc = np.interp(xs, self.xs, np.arange(len(self.xs))).astype(np.float32)
        fr = np.interp(ys, self.ys, np.arange(len(self.ys))).astype(np.float32)
        mx = np.ascontiguousarray(np.broadcast_to(fc[None, :], (len(ys), len(xs))))
        my = np.ascontiguousarray(np.broadcast_to(fr[:, None], (len(ys), len(xs))))
        dx = cv2.remap(self.dx, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        dy = cv2.remap(self.dy, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return dx, dy


def sample_grid(img: np.ndarray, H: np.ndarray, xs, ys, field: Field | None = None) -> np.ndarray:
    """Sample img at the projected layout points (xs x ys) -> float32 (len(ys), len(xs))."""
    xs = np.asarray(xs, dtype=np.float64)
    ys = np.asarray(ys, dtype=np.float64)
    X, Y = apply_h(H, xs[None, :], ys[:, None])
    X = X.astype(np.float32)
    Y = Y.astype(np.float32)
    if field is not None:
        dx, dy = field.at(xs, ys)
        X += dx
        Y += dy
    out = cv2.remap(img, X, Y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    return out.astype(np.float32)


def fiducial_levels(img: np.ndarray, H: np.ndarray, layout: Layout):
    """(black, white) reference levels measured inside the fiducials."""
    U = layout.unit
    bx, by, wx, wy = [], [], [], []
    for x, y in layout.fiducials.values():
        c = 3.5 * U - 0.5
        for o in (0.5, 6.5, 2.5):
            bx += [x + o * U - 0.5, x + c]
            by += [y + c, y + o * U - 0.5]
        for o in (1.5, 5.5):
            wx += [x + o * U - 0.5, x + c]
            wy += [y + c, y + o * U - 0.5]

    def samp(px, py):
        X, Y = apply_h(H, np.array(px), np.array(py))
        v = cv2.remap(img, X.astype(np.float32)[None, :], Y.astype(np.float32)[None, :],
                      cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return float(np.median(v))

    lo, hi = samp(bx, by), samp(wx, wy)
    if hi - lo < 16:
        lo, hi = 0.0, 255.0
    return lo, hi


def threshold(values: np.ndarray, lo: float, hi: float, window: int, balanced: bool = False) -> np.ndarray:
    """Adaptive threshold: local mean clamped to the central part of [lo, hi].  1 = black."""
    win = max(3, min(window, values.shape[0] | 1, values.shape[1] | 1))
    local = cv2.blur(values, (win, win), borderType=cv2.BORDER_REFLECT)
    rng = hi - lo
    if balanced:
        shift = float(np.percentile(values - local, (45, 55)).mean())
        return (values < np.clip(local + shift, lo, hi)).astype(np.uint8)
    thr = np.clip(local, lo + 0.3 * rng, lo + 0.7 * rng)
    return (values < thr).astype(np.uint8)


# -- sync grid ------------------------------------------------------------
def _nanmed3(A: np.ndarray) -> np.ndarray:
    P = np.pad(A, 1, constant_values=np.nan)
    stack = np.stack([P[i:i + A.shape[0], j:j + A.shape[1]] for i in range(3) for j in range(3)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(stack, axis=0)


def _clean_field(rx: np.ndarray, ry: np.ndarray, tol: float):
    mx, my = _nanmed3(rx), _nanmed3(ry)
    out = np.hypot(rx - mx, ry - my) > tol
    rx[out] = np.nan
    ry[out] = np.nan
    for _ in range(200):
        holes = np.isnan(rx)
        if not holes.any():
            break
        mx, my = _nanmed3(rx), _nanmed3(ry)
        fill = holes & ~np.isnan(mx)
        if not fill.any():
            break
        rx[fill] = mx[fill]
        ry[fill] = my[fill]
    return np.nan_to_num(rx).astype(np.float32), np.nan_to_num(ry).astype(np.float32)


def refine_with_markers(img: np.ndarray, H: np.ndarray, layout: Layout,
                        search=(3.0, 1.5), min_score: float = 0.45):
    """Locate the sync markers, refit the homography and build a residual field.

    Two passes: the first searches widely (3.0 modules) around the fiducial-based prediction.
    The smooth distortion measured there (residual field OX, OY) is added to the prediction of
    the narrower second pass (1.5 modules), so markers on a wavy page are still found near the
    centre of the search window.  A marker is accepted if it lies within 1.2 modules of that
    distortion-corrected prediction.

    Returns (H_refined, Field, markers_found, markers_total).
    """
    cxs, cys = layout.marker_centers()
    CX, CY = np.meshgrid(cxs, cys)
    s = module_scale(H, layout, layout.module_px)
    T = max(5, int(round(5 * s)))
    pat = np.full((5, 5), 255, dtype=np.uint8)
    pat[1:4, 1:4] = 0
    tmpl = cv2.resize(np.kron(pat, np.ones((16, 16), dtype=np.uint8)), (T, T), interpolation=cv2.INTER_AREA)
    h, w = img.shape
    half = (T - 1) / 2.0
    FX = np.full(CX.shape, np.nan)
    FY = np.full(CX.shape, np.nan)
    SC = np.zeros(CX.shape)
    OX = np.zeros(CX.shape)
    OY = np.zeros(CX.shape)
    for p, R in enumerate(search):
        PX, PY = apply_h(H, CX, CY)
        PX, PY = PX + OX, PY + OY
        r = R * s
        FX[:] = np.nan
        FY[:] = np.nan
        SC[:] = 0
        for i in range(PX.shape[0]):
            for j in range(PX.shape[1]):
                px, py = PX[i, j], PY[i, j]
                x0 = int(math.floor(px - half - r))
                y0 = int(math.floor(py - half - r))
                x1 = int(math.ceil(px + half + r)) + 1
                y1 = int(math.ceil(py + half + r)) + 1
                if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
                    continue
                res = cv2.matchTemplate(img[y0:y1, x0:x1], tmpl, cv2.TM_CCOEFF_NORMED)
                _, mx, _, (u, v) = cv2.minMaxLoc(res)
                du = dv = 0.0
                if 0 < u < res.shape[1] - 1:
                    a, b, c = res[v, u - 1], res[v, u], res[v, u + 1]
                    den = a - 2 * b + c
                    if den < 0:
                        du = 0.5 * (a - c) / den
                if 0 < v < res.shape[0] - 1:
                    a, b, c = res[v - 1, u], res[v, u], res[v + 1, u]
                    den = a - 2 * b + c
                    if den < 0:
                        dv = 0.5 * (a - c) / den
                FX[i, j] = x0 + u + du + half
                FY[i, j] = y0 + v + dv + half
                SC[i, j] = mx
        good = SC > min_score
        if p < len(search) - 1 and good.sum() >= 8:
            src = np.stack([CX[good], CY[good]], axis=1).astype(np.float64)
            dst = np.stack([FX[good], FY[good]], axis=1).astype(np.float64)
            H2, _ = cv2.findHomography(src, dst, cv2.RANSAC, max(1.0, 3.0 * s))
            if H2 is not None:
                H = H2
        QX, QY = apply_h(H, CX, CY)
        OX = np.where(good, FX - QX, np.nan)
        OY = np.where(good, FY - QY, np.nan)
        OX, OY = _clean_field(OX, OY, 0.75 * s)
    PX, PY = apply_h(H, CX, CY)
    rx, ry = FX - PX, FY - PY
    valid = (SC > min_score) & (np.hypot(rx - OX, ry - OY) < 1.2 * s)
    rx[~valid] = np.nan
    ry[~valid] = np.nan
    rx, ry = _clean_field(rx, ry, 0.5 * s)
    return H, Field(cxs, cys, rx, ry), int(valid.sum()), int(valid.size)
