"""Draws a CellGrid (from art/render.py) using Textual's Line API.

Why the Line API (render_line) rather than render() returning a big Text?
Textual asks for one line at a time and caches the result as a Strip, so the art
doesn't get rebuilt into one giant Text on every refresh. Read
"Line API" in the Textual widgets guide.
"""

from __future__ import annotations

from functools import lru_cache

from rich.color import Color
from rich.segment import Segment
from rich.style import Style
from textual.reactive import reactive
from textual.strip import Strip
from textual.widget import Widget

from linernotes.art.render import Cell, CellGrid


class PixelArt(Widget):
    # Setting this triggers a refresh. layout=True also re-measures the widget size.
    cells: reactive[CellGrid | None] = reactive(None, layout=True)

    def __init__(self, *, id: str | None = None, classes: str | None = None) -> None:
        super().__init__(id=id, classes=classes)
        self._strips: list[Strip] = []

    def get_content_width(self, container, viewport) -> int:  # noqa: ANN001
        """Width in cells = len(row). Lets CSS `width: auto` size the widget to the art."""
        return len(self.cells[0]) if self.cells else 0

    def get_content_height(self, container, viewport, width) -> int:  # noqa: ANN001
        """Height in cells = number of rows."""
        return len(self.cells) if self.cells else 0

    def render_line(self, y: int) -> Strip:
        """Return row `y` as a Strip of rich Segments.

        Each Cell becomes Segment(cell.char, Style(color=..., bgcolor=...)).
        Out-of-range y -> Strip.blank(self.size.width).
        Performance: build each row's Strip ONCE when `cells` changes (watch_cells),
        store them, and just index here. Combining runs of identical cells
        into one Segment cuts output size a lot. Measure the difference.
        """
        if 0 <= y < len(self._strips):
            return self._strips[y]
        return Strip.blank(self.size.width)

    def watch_cells(self, cells: CellGrid | None) -> None:
        """Called when `cells` changes: pre-build and store the row Strips."""
        # simplify() merges neighbouring segments with the same style into one
        self._strips = [Strip([cell_to_segment(c) for c in row]).simplify() for row in cells or ()]


def cell_to_segment(cell: Cell):  # -> rich.segment.Segment
    """Cell -> rich Segment. Cache rich Style objects: with a 2-colour palette there
    are at most 4 fg/bg combinations in the whole image."""
    return Segment(cell.char, _style(cell.fg, cell.bg))


@lru_cache(maxsize=256)
def _style(fg, bg) -> Style:  # noqa: ANN001
    """One rich Style per (fg, bg) pair; a 1-bit palette only ever makes a handful."""
    return Style(color=Color.from_rgb(*fg) if fg else None, bgcolor=Color.from_rgb(*bg) if bg else None)
