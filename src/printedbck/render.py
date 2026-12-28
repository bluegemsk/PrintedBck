"""Rasterisation of sheets (NumPy) and export to PNG / PDF."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .layout import Layout

_FONTS = ("DejaVuSansMono.ttf", "LiberationMono-Regular.ttf", "Menlo.ttc", "consola.ttf",
          "cour.ttf", "Courier New.ttf", "FreeMono.ttf")


@lru_cache(maxsize=8)
def get_font(size: int):
    for name in _FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # very old Pillow
        return ImageFont.load_default()


def draw_fiducial(page: np.ndarray, x: int, y: int, unit: int, orientation_mark: bool) -> None:
    U = unit
    page[y:y + 7 * U, x:x + 7 * U] = 0
    page[y + U:y + 6 * U, x + U:x + 6 * U] = 255
    page[y + 2 * U:y + 5 * U, x + 2 * U:x + 5 * U] = 0
    if orientation_mark:  # white centre hole marks the top-left corner
        page[y + 3 * U:y + 4 * U, x + 3 * U:x + 4 * U] = 255


def _blit_modules(page: np.ndarray, bits: np.ndarray, x0: int, y0: int, size: int) -> None:
    big = np.repeat(np.repeat(bits.astype(np.uint8), size, axis=0), size, axis=1)
    page[y0:y0 + big.shape[0], x0:x0 + big.shape[1]] = 255 - big * 255


def _draw_text(page: np.ndarray, box, lines, font_px: int, pitch: int) -> None:
    x0, y0, x1, y1 = box
    region = Image.fromarray(page[y0:y1, x0:x1].copy())
    draw = ImageDraw.Draw(region)
    font = get_font(font_px)
    width = x1 - x0
    for i, line in enumerate(lines):
        while line and draw.textlength(line, font=font) > width:
            line = line[:-2] + "~"
        draw.text((0, i * pitch), line, font=font, fill=0)
    arr = np.asarray(region)
    page[y0:y1, x0:x1] = np.where(arr < 128, 0, 255).astype(np.uint8)


def render_page(layout: Layout, header_bits: np.ndarray, grid: np.ndarray, lines, footer) -> np.ndarray:
    """Return the sheet as a (height, width) uint8 array with values 0 (black) / 255 (white)."""
    page = np.full((layout.height, layout.width), 255, dtype=np.uint8)
    for name, (x, y) in layout.fiducials.items():
        draw_fiducial(page, x, y, layout.unit, name == "tl")
    _blit_modules(page, header_bits, layout.header_x0, layout.header_y0, layout.header_module)
    _blit_modules(page, grid, layout.grid_x0, layout.grid_y0, layout.module_px)
    _draw_text(page, layout.text_box, lines, layout.font_px, layout.line_pitch)
    _draw_text(page, layout.footer_box, footer, int(layout.font_px * 0.85), layout.line_pitch)
    return page


def to_bilevel_image(page: np.ndarray, dpi: int) -> Image.Image:
    img = Image.fromarray(page > 127)
    img.info["dpi"] = (dpi, dpi)
    return img


def save_png(page: np.ndarray, path, dpi: int) -> Path:
    path = Path(path)
    to_bilevel_image(page, dpi).save(path, format="PNG", dpi=(dpi, dpi))
    return path


class PdfPageWriter:
    """Write a multi-page PDF one page at a time.

    Pillow materialises every image passed in ``append_images`` (a generator included), which
    costs ~33 MB per 600 DPI A4 sheet.  Appending each page to the file (``append=True``)
    keeps memory flat: only the current page is held.
    """

    def __init__(self, path, dpi: int):
        self.path = Path(path)
        self.dpi = int(dpi)
        self.pages = 0

    def add(self, page) -> None:
        img = page if isinstance(page, Image.Image) else to_bilevel_image(page, self.dpi)
        img.save(self.path, format="PDF", append=self.pages > 0, resolution=float(self.dpi))
        self.pages += 1

    def close(self) -> Path:
        if not self.pages:
            raise ValueError("no pages")
        return self.path


def save_pdf(images, path, dpi: int) -> Path:
    """Save pages (uint8 arrays or PIL images, any iterable) as a PDF without holding them all."""
    writer = PdfPageWriter(path, dpi)
    for img in images:
        writer.add(img)
        del img  # do not keep the previous page alive while the next one is produced
    return writer.close()
