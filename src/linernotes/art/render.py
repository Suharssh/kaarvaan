"""Pixel grid -> terminal cells.

A terminal cell is about twice as tall as it is wide. Several Unicode tricks
pack more than one "pixel" into a cell:

  encoding  pixels/cell  glyphs                      colours per cell
  half      1 x 2        ▀ ▄ █ (space)               2 (fg + bg), any colours
  quadrant  2 x 2        ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█ (space)     2
  braille   2 x 4        U+2800..U+28FF (⠁ ... ⣿)    2

With a full-colour palette, half blocks win (every pixel keeps its exact
colour). With a BLACK-AND-WHITE palette the 2-colours-per-cell limit costs
nothing, so quadrant (2x the pixels) and braille (4x) become real options.

DECISION D2:
  * half: chunky, square pixels. The "pixel art" look of your first reference.
  * braille: 4x the resolution, dots with gaps between them. Reads as a
    fine dot-matrix print.
  * quadrant: 2x the resolution, but its pixels are 1:2 TALL rectangles
    (not square). Works, looks odd on diagonals.
Render the same portrait all three ways (scripts/preview_art.py --compare-encoding)
and decide with your eyes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from PIL import Image

from linernotes.art.palette import RGB

Encoding = Literal["half", "quadrant", "braille"]

UPPER_HALF = "▀"  # ▀
LOWER_HALF = "▄"  # ▄
FULL_BLOCK = "█"  # █
BRAILLE_BASE = 0x2800  # empty braille cell; add dot bits to get the glyph


@dataclass(frozen=True, slots=True)
class Cell:
    char: str
    fg: RGB | None
    bg: RGB | None


CellGrid = list[list[Cell]]  # rows of cells, top to bottom

PIXELS_PER_CELL: dict[str, tuple[int, int]] = {"half": (1, 2), "quadrant": (2, 2), "braille": (2, 4)}

# quadrant glyph by 4-bit mask: upper-left=1, upper-right=2, lower-left=4, lower-right=8
QUADRANTS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"
QUADRANT_BITS = ((1, 2), (4, 8))

# braille dot bit for pixel (x, y) inside the 2x4 cell, indexed [y][x]; Unicode's order, not row-major
BRAILLE_BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))

BLACK: RGB = (0, 0, 0)
WHITE: RGB = (255, 255, 255)


def pixels_per_cell(encoding: Encoding) -> tuple[int, int]:
    """(px wide, px tall) one cell holds: half (1, 2), quadrant (2, 2), braille (2, 4)."""
    try:
        return PIXELS_PER_CELL[encoding]
    except KeyError:
        raise ValueError(f"unknown encoding {encoding!r}") from None


def to_cells(img: Image.Image, encoding: Encoding = "half", *, background: RGB | None = None,
             foreground: RGB | None = None) -> CellGrid:
    """Dispatch to the encoder below. The image size should be an exact multiple of
    pixels_per_cell(encoding). Pad with `background` if not (decide: pad or crop?)."""
    pw, ph = pixels_per_cell(encoding)
    bg = background if background is not None else BLACK
    fg = foreground if foreground is not None else WHITE
    w, h = img.size
    # pad (not crop) up to a whole number of cells, so no pixel is ever lost
    pad_w, pad_h = -w % pw, -h % ph
    if pad_w or pad_h:
        canvas = Image.new("RGB", (w + pad_w, h + pad_h), bg)
        canvas.paste(img, (0, 0))
        img = canvas
    if encoding == "half":
        return to_cells_half(img, background=bg)
    if encoding == "quadrant":
        return to_cells_quadrant(img, background=bg, foreground=fg)
    return to_cells_braille(img, background=bg, foreground=fg)


def to_cells_half(img: Image.Image, *, background: RGB | None = None) -> CellGrid:
    """Pack pixel rows (0,1), (2,3), ... into half-block Cells: '▀' fg=top, bg=bottom.

    Edge cases: odd height (use `background` for the missing bottom pixel);
    top == bottom (a space with bg, or '█' with fg: same look, different cost).
    Done when: W x H px -> ceil(H/2) rows of W cells.
    """
    px = img.convert("RGB").load()
    w, h = img.size
    missing = background if background is not None else BLACK
    rows: CellGrid = []
    for y in range(0, h, 2):
        row = []
        for x in range(w):
            top = px[x, y]
            bottom = px[x, y + 1] if y + 1 < h else missing
            # same colour twice: a plain space with that background is the cheapest cell
            row.append(Cell(" ", None, top) if top == bottom else Cell(UPPER_HALF, top, bottom))
        rows.append(row)
    return rows


def to_cells_quadrant(img: Image.Image, *, background: RGB, foreground: RGB) -> CellGrid:
    """2x2 pixels -> one quadrant glyph. A pixel is "on" if it != background.

    Build a 16-entry lookup table indexed by a 4-bit mask, with your own bit order,
    e.g. upper-left=1, upper-right=2, lower-left=4, lower-right=8.
    mask 0 -> ' ', mask 15 -> '█', upper-left only -> '▘'. Fill in the other 13 from
    the Unicode Block Elements chart. Cell fg=foreground, bg=background.
    """
    return _mask_cells(img, QUADRANT_BITS, lambda mask: QUADRANTS[mask], background, foreground)


def to_cells_braille(img: Image.Image, *, background: RGB, foreground: RGB) -> CellGrid:
    """2x4 pixels -> one braille glyph: chr(BRAILLE_BASE + mask).

    Unicode's dot numbering is NOT row-major. Bits by (x, y) inside the cell:
        (0,0)=0x01  (1,0)=0x08
        (0,1)=0x02  (1,1)=0x10
        (0,2)=0x04  (1,2)=0x20
        (0,3)=0x40  (1,3)=0x80
    (dots 7 and 8 were added to braille later, hence the odd bottom row).
    All 8 on -> '⣿' (U+28FF). Only top-left -> '⠁' (U+2801).
    """
    return _mask_cells(img, BRAILLE_BITS, lambda mask: chr(BRAILLE_BASE + mask), background, foreground)


def _mask_cells(img: Image.Image, bits: tuple[tuple[int, ...], ...], glyph: Callable[[int], str],
                background: RGB, foreground: RGB) -> CellGrid:
    """Shared by quadrant and braille: OR together the bit of every "on" pixel in each cell.

    bits[y][x] is the bit for pixel (x, y) inside a cell, so its shape sets the cell size.
    Pixels past the image edge count as off.
    """
    ph, pw = len(bits), len(bits[0])
    px = img.convert("RGB").load()
    w, h = img.size
    rows: CellGrid = []
    for cy in range(0, h, ph):
        row = []
        for cx in range(0, w, pw):
            mask = 0
            for y in range(cy, min(cy + ph, h)):
                for x in range(cx, min(cx + pw, w)):
                    if px[x, y] != background:
                        mask |= bits[y - cy][x - cx]
            row.append(Cell(glyph(mask), foreground, background))
        rows.append(row)
    return rows


def cells_to_ansi(cells: CellGrid) -> str:
    """Debug helper: 24-bit ANSI escape codes, so you can print() the art without Textual.

    Foreground: ESC[38;2;R;G;Bm   Background: ESC[48;2;R;G;Bm   Reset: ESC[0m
    scripts/preview_art.py uses this.
    """
    def code(kind: int, rgb: RGB | None) -> str:
        return "" if rgb is None else f"\x1b[{kind};2;{rgb[0]};{rgb[1]};{rgb[2]}m"

    return "\n".join(
        "".join(code(38, c.fg) + code(48, c.bg) + c.char for c in row) + "\x1b[0m" for row in cells
    )
