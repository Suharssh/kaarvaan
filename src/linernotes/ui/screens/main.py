"""The only screen. Two states, one layout, toggled by a CSS class.

STATE 1: idle (no artist yet). The search bar is centred.

    ┌──────────────────────────────────────────────────────┐
    │                                                      │
    │                                                      │
    │                 > kend█                              │  <- SearchBox, centred
    │                   Kendrick Lamar                     │  <- live results
    │                                                      │
    │                                                      │
    └──────────────────────────────────────────────────────┘

STATE 2: showing an artist. The search bar moves to the top-left and the art
fills the middle with equal padding on all sides.

    ┌──────────────────────────────────────────────────────┐
    │ > search█                                            │  <- SearchBox, top-left
    │                                                      │
    │          ┌────────────────────────────────┐          │
    │          │▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀│          │
    │          │▀▀▀▀▀▀▀  1-bit portrait  ▀▀▀▀▀▀▀│          │  <- PixelArt, centred
    │          │▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀│          │
    │          └────────────────────────────────┘          │
    │                                                      │
    └──────────────────────────────────────────────────────┘

Typing in the top-left bar searches again. Its results drop down OVER the art.
Choosing a new artist swaps the art. Esc clears the artist and goes back to state 1.

Why one screen and not two? The search bar is the same widget in both states,
with the same focus and the same typed text. Pushing a second screen would mean
rebuilding it. One screen plus a CSS class (`-showing`) just moves it.
(DECISION D3: write down this reasoning in your own words.)

Layout decisions you'll make here:
  * Layers: put the SearchBox on a layer ABOVE the art (TCSS `layers`), so its
    dropdown can overlap the portrait without pushing anything around.
  * Equal padding vs the corner bar: the art must not sit under the search bar.
    Simplest rule that keeps padding equal on all four sides: use
    margin = max(settings.art_margin_cells, search bar height + 1) in
    layout.compute_art_box. The bar then lives inside the top margin.
  * The move itself: an instant jump (just the class toggle), or animated?
    Textual can animate styles (`widget.styles.animate("offset", ...)`). Do the
    instant version first. Animation is a stretch goal.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.reactive import reactive
from textual.screen import Screen
from textual.timer import Timer
from textual.widgets import Input, Label
from textual.worker import get_current_worker

from linernotes.art.pipeline import render_art, render_sixel_image
from linernotes.domain import Artist
from linernotes.search import SearchIndex
from linernotes.ui.layout import compute_art_box
from linernotes.ui.widgets.pixel_art import PixelArt
from linernotes.ui.widgets.search_box import SearchBox

RESIZE_DEBOUNCE_SECONDS = 0.15


class MainScreen(Screen[None]):
    BINDINGS = [Binding("escape", "clear", "Clear")]

    # None = idle (state 1); an Artist = showing (state 2).
    artist: reactive[Artist | None] = reactive(None)

    def __init__(self, index: SearchIndex[Artist]) -> None:
        super().__init__()
        self._index = index
        self._resize_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        """Yield the SearchBox and the PixelArt widget.

        Both always exist. In state 1, PixelArt is hidden (TCSS `display: none`
        under `MainScreen:not(.-showing)`), so there's no widget creation or
        destruction when switching states: CSS does it all.
        """
        # match on names, aliases and typos, but always list the artist's real name
        yield SearchBox(lambda q: self._index.search(q), label=lambda a: a.name, placeholder="search an artist")
        yield Label(id="artist-name")      # hidden until an artist is chosen (TCSS)
        if self.app.settings.sixel:
            from textual_image.widget import SixelImage   # only loaded when the terminal supports it
            yield SixelImage(classes="portrait")
        else:
            yield PixelArt(classes="portrait")

    def on_mount(self) -> None:
        """Focus the search input so the user can type immediately."""
        self.query_one(Input).focus()

    def on_search_box_selected(self, message: SearchBox.Selected) -> None:
        """An artist was picked: self.artist = message.item.

        Should the input text clear after choosing, or keep the artist's name?
        Try both and see which feels better for searching again.
        """
        self.artist = message.item

    def watch_artist(self, old: Artist | None, new: Artist | None) -> None:
        """React to the state change. This is the heart of the screen.

          None -> Artist:   add the "-showing" class (moves the bar via CSS), render art
          Artist -> Artist: keep the class, render the new art
          Artist -> None:   remove the class (bar returns to centre), clear the art

        Use self.set_class(new is not None, "-showing").
        Artist with no image / missing file: decide what to show (placeholder? notify?).
        """
        self.set_class(new is not None, "-showing")
        self.query_one("#artist-name", Label).update(new.name.upper() if new else "")
        if new is None:
            self._show(None)
            return
        if self._image_path(new) is None:
            self._show(None)
            self.notify(f"no portrait for {new.name} yet", title=new.name)
            return
        self.request_render()

    def action_clear(self) -> None:
        """Esc: back to state 1. If already idle, maybe clear the input text instead."""
        if self.artist is not None:
            self.artist = None
        else:
            self.query_one(SearchBox).clear()

    def on_resize(self, event: events.Resize) -> None:
        """Terminal resized while showing an artist -> recompute the Box -> re-render.

        Resizing by dragging fires MANY events. Rendering on each one wastes work.
        Look up "debounce", then see how Textual's set_timer can implement it.
        """
        if self.artist is None:
            return
        # restart a short timer on every event; only the last one in a burst actually renders
        if self._resize_timer is not None:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(RESIZE_DEBOUNCE_SECONDS, self.request_render)

    def request_render(self) -> None:
        """Compute the Box (layout.compute_art_box, margin rule above), then start a
        worker that calls art.pipeline.render_art(...) and hands the CellGrid to PixelArt.

        Use @work(thread=True, exclusive=True) so a newer request (new artist,
        new size) cancels an older one still running.
        Thread workers cannot touch widgets directly. Find out how Textual lets a
        thread hand results back (call_from_thread, or post a message).
        """
        if self.artist is None or (path := self._image_path(self.artist)) is None:
            return
        settings = self.app.settings
        # D11: the corner bar lives inside the top margin, so padding stays equal on all sides
        bar_rows = self.query_one(Input).outer_size.height
        margin = max(settings.art_margin_cells, bar_rows + 1)
        self._render_art(self.artist, path, self.size.width, self.size.height, margin)

    @work(thread=True, exclusive=True)
    def _render_art(self, artist: Artist, path: Path, term_cols: int, term_rows: int, margin: int) -> None:
        """Runs in a thread: no widget access here except through call_from_thread."""
        settings = self.app.settings
        with Image.open(path) as img:
            aspect = img.width / img.height      # only reads the header, not the pixels
        box = compute_art_box(term_cols, term_rows, aspect, margin=margin)
        # shrink both sides by the same factor, so the aspect ratio is kept
        cols = max(1, round(box.cols * settings.art_scale))
        rows = max(1, round(box.rows * settings.art_scale))
        if settings.sixel:
            from textual_image._terminal import get_cell_size   # cached at startup, safe from a thread
            art = render_sixel_image(path, self.app.palette, cols, rows, get_cell_size(),
                                     dither=settings.dither, grain=settings.grain, cache=self.app.art_cache)
        else:
            art = render_art(path, self.app.palette, cols, rows,
                             encoding=settings.art_encoding, dither=settings.dither, grain=settings.grain,
                             cache=self.app.art_cache)
        # a newer request (another artist, another size) replaced this one: drop the result
        if not get_current_worker().is_cancelled:
            self.app.call_from_thread(self._show, art, cols, rows, artist)

    def _show(self, art, cols: int = 0, rows: int = 0, artist: Artist | None = None) -> None:  # noqa: ANN001
        """Hand a portrait (CellGrid for braille, PIL image for Sixel) to the widget; None clears it."""
        if art is not None and self.artist is not artist:
            return          # Esc or another artist since this render started: don't show stale art
        widget = self.query_one(".portrait")
        if isinstance(widget, PixelArt):
            widget.cells = art
            return
        if art is not None:
            # exact size in cells, so the image (already that many pixels) is never resampled
            widget.styles.width, widget.styles.height = cols, rows
        widget.image = art

    def _image_path(self, artist: Artist) -> Path | None:
        """The artist's image file, or None if the catalog has none or the file is missing."""
        if not artist.image:
            return None
        path = self.app.settings.assets_dir / artist.image
        return path if path.is_file() else None
