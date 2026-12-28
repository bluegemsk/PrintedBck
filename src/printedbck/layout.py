"""A4 page geometry and capacity calculations."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

A4_MM = (210.0, 297.0)
#: Built-in profiles: printer pixels per data module at 600 DPI.
PROFILES = {"reliable": 4, "high-density": 3}
#: Printer resolutions the encoder accepts.  Fixed elements are defined at 600 DPI and
#: rounded per element, so only these values keep the header where the decoder expects
#: it (see docs/format.md).  Layout itself accepts a wider range so that any sheet that
#: was ever written can still be read.
SUPPORTED_DPI = (300, 600, 1200)
HEADER_COLS = 576
HEADER_ROWS = 20
HEADER_COPIES = 3
MARKER_SIZE = 5
DEFAULT_SYNC_SPACING = 32
TEXT_LINES = 6
RS_N = 255
CRC_BYTES = 4


def check_dpi(dpi) -> int:
    """Raise ValueError unless dpi is one of SUPPORTED_DPI (encoder / capacity side)."""
    if dpi not in SUPPORTED_DPI:
        raise ValueError(f"dpi must be one of {SUPPORTED_DPI}")
    return int(dpi)


def _px(v600: float, scale: float) -> int:
    return max(1, int(round(v600 * scale)))


def _marker_positions(n: int, spacing: int) -> list:
    if n < MARKER_SIZE:
        return []
    count = max(2, math.ceil((n - MARKER_SIZE) / spacing) + 1)
    return sorted({int(round(v)) for v in np.linspace(0, n - MARKER_SIZE, count)})


class Layout:
    """Geometry of one sheet rendered at dpi with module_px pixels per module.

    All coordinates are pixel indices of the rendered page; "centres" use the
    OpenCV convention (pixel i is centred on coordinate i).
    Fixed elements (margins, fiducials, header) are defined at 600 DPI and scaled.
    """

    def __init__(self, dpi: int = 600, module_px: int = 4, sync_spacing: int = DEFAULT_SYNC_SPACING):
        if not 150 <= dpi <= 2400:
            raise ValueError("dpi must be between 150 and 2400")
        if not 1 <= module_px <= 64:
            raise ValueError("module_px must be between 1 and 64")
        if not 8 <= sync_spacing <= 255:
            raise ValueError("sync_spacing must be between 8 and 255")
        self.dpi = int(dpi)
        self.module_px = int(module_px)
        self.sync_spacing = int(sync_spacing)
        s = self.scale = self.dpi / 600.0
        self.width = W = int(round(A4_MM[0] / 25.4 * self.dpi))
        self.height = H = int(round(A4_MM[1] / 25.4 * self.dpi))
        self.margin = M = _px(150, s)            # 6.35 mm safe print margin
        self.unit = U = max(2, _px(24, s))       # fiducial unit (1 mm)
        self.fid_size = F = 7 * U
        self.quiet = Q = 2 * U
        self.fiducials = {
            "tl": (M, M), "tr": (W - M - F, M),
            "br": (W - M - F, H - M - F), "bl": (M, H - M - F),
        }
        self.line_pitch = _px(58, s)
        self.font_px = _px(46, s)
        self.text_box = (M + F + Q, M, W - M - F - Q, M + TEXT_LINES * self.line_pitch)
        self.footer_box = (M + F + Q, H - M - F, W - M - F - Q, H - M)
        self.header_module = hm = max(2, _px(8, s))
        self.header_x0 = (W - HEADER_COLS * hm) // 2
        self.header_y0 = max(M + F + Q, self.text_box[3] + Q // 2)
        hy1 = self.header_y0 + HEADER_ROWS * hm
        ax0, ax1 = M, W - M
        ay0, ay1 = hy1 + Q, H - M - F - Q
        mp = self.module_px
        self.cols = (ax1 - ax0) // mp
        self.rows = (ay1 - ay0) // mp
        if self.cols < 16 or self.rows < 16:
            raise ValueError("module size too large for an A4 page")
        self.grid_x0 = ax0 + ((ax1 - ax0) - self.cols * mp) // 2
        self.grid_y0 = ay0 + ((ay1 - ay0) - self.rows * mp) // 2
        self.marker_rows = _marker_positions(self.rows, self.sync_spacing)
        self.marker_cols = _marker_positions(self.cols, self.sync_spacing)
        mask = np.ones((self.rows, self.cols), dtype=bool)
        for r in self.marker_rows:
            for c in self.marker_cols:
                mask[r:r + MARKER_SIZE, c:c + MARKER_SIZE] = False
        self.data_mask = mask
        self.data_index = np.flatnonzero(mask.ravel())
        self.n_slots = self.data_index.size // 8

    @property
    def effective_dpi(self) -> float:
        return self.dpi / self.module_px

    @property
    def n_markers(self) -> int:
        return len(self.marker_rows) * len(self.marker_cols)

    def fiducial_centers(self):
        """Centres of the TL, TR, BR, BL fiducials."""
        h = (self.fid_size - 1) / 2.0
        return [(self.fiducials[k][0] + h, self.fiducials[k][1] + h) for k in ("tl", "tr", "br", "bl")]

    def marker_grid(self) -> np.ndarray:
        g = np.zeros((self.rows, self.cols), dtype=np.uint8)
        for r in self.marker_rows:
            for c in self.marker_cols:
                g[r + 1:r + 4, c + 1:c + 4] = 1
        return g

    def module_centers(self):
        mp = self.module_px
        xs = self.grid_x0 + np.arange(self.cols) * mp + (mp - 1) / 2.0
        ys = self.grid_y0 + np.arange(self.rows) * mp + (mp - 1) / 2.0
        return xs, ys

    def marker_centers(self):
        mp = self.module_px
        xs = self.grid_x0 + (np.asarray(self.marker_cols) + 2) * mp + (mp - 1) / 2.0
        ys = self.grid_y0 + (np.asarray(self.marker_rows) + 2) * mp + (mp - 1) / 2.0
        return xs, ys

    def header_centers(self):
        hm = self.header_module
        xs = self.header_x0 + np.arange(HEADER_COLS) * hm + (hm - 1) / 2.0
        ys = self.header_y0 + np.arange(HEADER_ROWS) * hm + (hm - 1) / 2.0
        return xs, ys


def ecc_nsym(ecc: float) -> int:
    """Number of RS parity bytes per 255-byte codeword for a parity ratio."""
    if not 0.02 <= ecc <= 0.6:
        raise ValueError("ecc ratio must be between 0.02 and 0.6")
    return max(2, 2 * int(round(RS_N * ecc / 2)))


def profile_layout(profile: str = "reliable", dpi: int = 600, module_px=None,
                   sync_spacing: int = DEFAULT_SYNC_SPACING) -> Layout:
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r} (choose from {', '.join(PROFILES)})")
    if module_px is None:
        if (PROFILES[profile] * dpi) % 600 != 0:
            raise ValueError(
                f"profile {profile!r} needs {PROFILES[profile] * dpi / 600:g} printer pixels per module at "
                f"{dpi} DPI; choose another DPI or give --module-px / module_px explicitly")
        module_px = PROFILES[profile] * dpi // 600
    return Layout(dpi=dpi, module_px=module_px, sync_spacing=sync_spacing)


@dataclass(frozen=True)
class Capacity:
    dpi: int
    module_px: int
    cols: int
    rows: int
    markers: int
    data_modules: int
    slots: int
    n: int
    k: int
    nsym: int
    codewords: int
    payload_bytes: int

    @property
    def effective_dpi(self) -> float:
        return self.dpi / self.module_px

    @property
    def raw_bytes(self) -> int:
        return self.data_modules // 8

    @property
    def parity_ratio(self) -> float:
        return self.nsym / self.n


def capacity(layout: Layout, ecc: float = 0.25) -> Capacity:
    nsym = ecc_nsym(ecc)
    k = RS_N - nsym
    cw = layout.n_slots // RS_N
    return Capacity(
        dpi=layout.dpi, module_px=layout.module_px, cols=layout.cols, rows=layout.rows,
        markers=layout.n_markers, data_modules=int(layout.data_index.size), slots=layout.n_slots,
        n=RS_N, k=k, nsym=nsym, codewords=cw, payload_bytes=cw * (k - CRC_BYTES),
    )
