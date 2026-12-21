"""One call the UI makes: "give me this artist's art for a box this big"."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from linernotes.art.cache import ArtCache, cache_key
from linernotes.art.palette import Palette
from linernotes.art.pixelate import DitherMode, load_image, pixelate
from linernotes.art.render import CellGrid, Encoding, pixels_per_cell, to_cells


def pixel_size_for_box(cols: int, rows: int, encoding: Encoding = "half") -> tuple[int, int]:
    """Terminal box (cols x rows) -> pixel grid size, via render.pixels_per_cell.

    half 40x20 -> 40x40 px · quadrant -> 80x40 px · braille -> 80x80 px.
    Notice quadrant: 80x40 px fills a box that is physically square. Its pixels
    are tall. The image still looks right, because downscale() squashes it into
    that grid and the terminal stretches it back.
    """
    pw, ph = pixels_per_cell(encoding)
    return (cols * pw, rows * ph)


def render_art(
    image_path: Path,
    palette: Palette,
    cols: int,
    rows: int,
    *,
    encoding: Encoding = "half",
    dither: DitherMode = "floyd-steinberg",
    grain: float = 0.0,
    cache: ArtCache | None = None,
) -> CellGrid:
    """load -> crop to the BOX's physical aspect -> pixelate to pixel_size_for_box -> to_cells.

    Physical aspect of the box = cols / (2 * rows) (cells are 1:2).
    CPU work: runs in a Textual worker thread, never on the event loop. Keep it
    pure and thread-safe: no globals, no UI calls. (ARCHITECTURE.md D4)
    """
    # the crop uses the box's PHYSICAL shape; the pixel grid may be squashed (quadrant)
    img = _dithered(image_path, palette, pixel_size_for_box(cols, rows, encoding), cols / (2 * rows),
                    dither, grain, encoding, cache)
    return to_cells(img, encoding, background=palette.background, foreground=palette.foreground)


def render_sixel_image(
    image_path: Path,
    palette: Palette,
    cols: int,
    rows: int,
    cell_px: tuple[int, int],
    *,
    dither: DitherMode = "floyd-steinberg",
    grain: float = 0.0,
    cache: ArtCache | None = None,
) -> Image.Image:
    """Same 1-bit portrait, as an image of exactly cols x rows cells in SCREEN pixels.

    Dots are k x k screen pixels (about braille's dot density), enlarged with NEAREST
    so every dot stays a sharp square. The result is exactly the widget's pixel size,
    so textual-image never resizes it (its resize is smooth and would blur the dots).
    """
    cw, ch = cell_px
    target = (cols * cw, rows * ch)
    # ponytail: dot size fixed at braille density; make it a setting if you want chunkier/finer dots
    k = max(1, min(cw // 2, ch // 4))
    grid = (max(1, target[0] // k), max(1, target[1] // k))
    small = _dithered(image_path, palette, grid, target[0] / target[1], dither, grain, "sixel", cache)
    big = small.resize((grid[0] * k, grid[1] * k), Image.Resampling.NEAREST)
    # the grid rounds down, so centre it on a background canvas of the exact size
    canvas = Image.new("RGB", target, palette.background)
    canvas.paste(big, ((target[0] - big.width) // 2, (target[1] - big.height) // 2))
    return canvas


def _dithered(image_path: Path, palette: Palette, size: tuple[int, int], aspect: float,
              dither: DitherMode, grain: float, encoding: str, cache: ArtCache | None) -> Image.Image:
    """The cached load -> pixelate step both renderers share."""
    key = cache_key(image_path, palette, size, dither, encoding, grain) if cache is not None else None
    img = cache.get(key) if cache is not None else None
    if img is None:
        img = pixelate(load_image(image_path), palette, size, dither=dither, aspect=aspect, grain=grain)
        if cache is not None:
            cache.put(key, img)
    return img
