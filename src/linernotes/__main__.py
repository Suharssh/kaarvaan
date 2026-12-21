"""Entry point: `python -m linernotes` or the `linernotes` console script."""

from __future__ import annotations

import argparse
from typing import get_args

from linernotes.config import DitherMode, load_settings


def build_arg_parser() -> argparse.ArgumentParser:
    """Define the CLI flags.

    Suggested flags (you choose which ones to support):
        --catalog PATH     JSON catalog to load (default: data/catalog.json)
        --palette NAME     palette file in palettes/ to use (default: from settings)
        --dither MODE      none | ordered | floyd-steinberg
        --no-cache         re-render art on every launch

    Done when: `python -m linernotes --help` lists your flags.
    """
    parser = argparse.ArgumentParser(prog="linernotes", description="Search an artist, see them as pixel art.")
    parser.add_argument("--catalog", metavar="PATH", help="JSON catalog to load (default: data/catalog.json)")
    parser.add_argument("--palette", metavar="NAME", help="palette file in palettes/ (default: mine)")
    parser.add_argument("--dither", choices=get_args(DitherMode), help="dithering mode (default: floyd-steinberg)")
    parser.add_argument("--no-cache", action="store_true", help="re-render art every time")
    parser.add_argument("--no-sixel", action="store_true", help="draw the portrait with braille even if Sixel works")
    return parser


def terminal_has_sixel() -> bool:
    """Ask the terminal whether it can show Sixel images, and how big a cell is in pixels.

    Must run BEFORE the Textual app starts: textual-image probes the terminal when
    it's first imported, and once Textual owns the input it can't read the reply.
    """
    from textual_image._terminal import get_cell_size
    from textual_image.renderable import Image, SixelImage

    # also need the real cell size in pixels, to make the image exactly the widget's size
    return Image is SixelImage and all(get_cell_size())


def main(argv: list[str] | None = None) -> int:
    """Parse args, build Settings, construct LinerNotesApp, run it.

    Hints:
      * Keep this function thin: parse, wire, run. No logic belongs here.
      * Build Settings with `linernotes.config.load_settings(...)`.
      * `LinerNotesApp(settings).run()` blocks until the user quits.
      * Return an exit code (0 for success) so the console script behaves.
    """
    args = build_arg_parser().parse_args(argv)
    settings = load_settings(
        catalog=args.catalog,
        palette=args.palette,
        dither=args.dither,
        use_cache=False if args.no_cache else None,
        sixel=not args.no_sixel and terminal_has_sixel(),
    )
    # imported here so `--help` stays fast and doesn't load Textual
    from linernotes.ui.app import LinerNotesApp

    app = LinerNotesApp(settings)
    app.run()
    return app.return_code or 0


if __name__ == "__main__":
    raise SystemExit(main())
