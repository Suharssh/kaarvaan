"""Fast feedback loop for the art pipeline, without Textual.

    python scripts/preview_art.py assets/artists/kendrick-lamar.png --palette mine --cols 80
    python scripts/preview_art.py <img> --compare-dither     # none | ordered | atkinson | floyd-steinberg
    python scripts/preview_art.py <img> --compare-encoding   # half | quadrant | braille, same box size
    python scripts/preview_art.py <img> --compare-luma       # Pillow convert("L") vs your luminance()

You will tune the art 100x more often than you change the UI. Make this loop fast.
Use Windows Terminal: it supports 24-bit colour; the old console may not.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import get_args

from PIL import Image

from linernotes.art.palette import load_palette
from linernotes.art.pipeline import render_art
from linernotes.art.pixelate import crop_to_aspect, downscale, load_image, to_grayscale
from linernotes.art.render import cells_to_ansi, to_cells
from linernotes.config import DitherMode, Encoding, load_settings

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Render one image as terminal pixel art, without Textual.")
    p.add_argument("image", type=Path)
    p.add_argument("--palette", default="mine", help="palette file in palettes/ (default: mine)")
    p.add_argument("--cols", type=int, default=60, help="box width in cells (default: 60)")
    p.add_argument("--rows", type=int, help="box height in cells (default: from the image's aspect)")
    p.add_argument("--encoding", choices=get_args(Encoding), help="default: from settings")
    p.add_argument("--dither", choices=get_args(DitherMode), help="default: from settings")
    p.add_argument("--grain", type=float, help="film grain strength, 0 = none (default: from settings)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--compare-dither", action="store_true", help="all four dithers side by side")
    mode.add_argument("--compare-encoding", action="store_true", help="half / quadrant / braille side by side")
    mode.add_argument("--compare-luma", action="store_true", help="Pillow convert('L') vs your luminance()")
    return p.parse_args(argv)


def side_by_side(blocks: list[str], gap: int = 2) -> str:
    """Join several multi-line ANSI strings horizontally, for comparisons.

    Careful: ANSI escape codes have zero display width, so len(line) is wrong
    for padding. Pad using the known cell width instead.
    """
    split = [b.split("\n") for b in blocks]
    # every glyph is one cell wide, so display width = length with the escape codes removed
    widths = [max((len(ANSI.sub("", line)) for line in lines), default=0) for lines in split]
    height = max(len(lines) for lines in split)
    out = []
    for y in range(height):
        row = []
        for lines, w in zip(split, widths):
            line = lines[y] if y < len(lines) else ""
            row.append(line + " " * (w - len(ANSI.sub("", line))))
        out.append((" " * gap).join(row))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    """load_settings -> load_palette -> render_art -> cells_to_ansi -> print."""
    args = parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")   # Windows consoles may default to a legacy codepage
    settings = load_settings(palette=args.palette)
    palette = load_palette(settings.palettes_dir / f"{settings.palette_name}.toml")
    with Image.open(args.image) as img:
        aspect = img.width / img.height
    cols = args.cols
    rows = args.rows or max(1, round(cols / (2 * aspect)))   # cells are ~1:2

    encoding_default = args.encoding or settings.art_encoding
    dither_default = args.dither or settings.dither
    grain = settings.grain if args.grain is None else args.grain

    def art(encoding: str = encoding_default, dither: str = dither_default) -> str:
        return cells_to_ansi(render_art(args.image, palette, cols, rows, encoding=encoding, dither=dither, grain=grain))

    def labelled(pairs: list[tuple[str, str]]) -> str:
        return side_by_side([f"{name}\n{block}" for name, block in pairs])

    if args.compare_dither:
        print(labelled([(d, art(dither=d)) for d in get_args(DitherMode)]))
    elif args.compare_encoding:
        print(labelled([(e, art(encoding=e)) for e in get_args(Encoding)]))
    elif args.compare_luma:
        # show the two grey maps themselves (no dithering), as half blocks in grey
        small = downscale(crop_to_aspect(load_image(args.image), cols / (2 * rows)), (cols, rows * 2))
        greys = {"pillow convert('L')": small.convert("L"), "luminance() (Rec. 709)": to_grayscale(small)}
        print(labelled([(name, cells_to_ansi(to_cells(g.convert("RGB"), "half"))) for name, g in greys.items()]))
    else:
        print(art())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
