"""Reusable "type to search, arrow to pick, Enter to choose" widget.

It knows nothing about artists. It gets a `search` function and emits a Selected
message carrying whatever item was chosen. That keeps it reusable and easy to test.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Input, OptionList

from linernotes.search import Match

SearchFn = Callable[[str], Sequence[Match[Any]]]


class SearchBox(Widget):
    # focus stays in the Input, so the OptionList never sees the arrows: move its highlight from here
    BINDINGS = [
        Binding("up", "move(-1)", "Previous", show=False),
        Binding("down", "move(1)", "Next", show=False),
    ]

    class Selected(Message):
        """Posted when the user chooses a result. `item` is whatever the index holds (an Artist)."""

        def __init__(self, item: Any) -> None:
            super().__init__()
            self.item = item

    def __init__(self, search: SearchFn, *, label: Callable[[Any], str] | None = None,
                 placeholder: str = "search", id: str | None = None) -> None:
        super().__init__(id=id)
        self._search = search
        # how a result row reads; None = show the name/alias that matched (e.g. "K.Dot")
        self._label = label
        self._placeholder = placeholder
        self._matches: Sequence[Match[Any]] = []    # what the dropdown rows currently stand for

    def compose(self) -> ComposeResult:
        """An Input on top, a results list below.

        Results widget: OptionList is the natural fit (keyboard navigation for free).
        Read its docs. You'll need to map an option back to its Match.item.
        """
        yield Input(placeholder=self._placeholder)
        results = OptionList()
        results.can_focus = False   # clicks still select; typing stays in the Input
        results.display = False     # hidden until there's something to show
        yield results

    def on_input_changed(self, event: Input.Changed) -> None:
        """Every keystroke: run self._search(event.value), refresh the results list.

        Your search is synchronous and fast (measure it), so calling it here is fine.
        If it ever isn't, this is where a worker or a debounce goes.
        """
        self._matches = self._search(event.value)
        results = self.query_one(OptionList)
        results.clear_options()
        results.add_options([self.render_match_label(m) for m in self._matches])
        results.display = bool(self._matches)
        if self._matches:
            results.highlighted = 0

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in the input: choose the highlighted (or top) result, post Selected."""
        event.stop()
        highlighted = self.query_one(OptionList).highlighted
        self._choose(highlighted if highlighted is not None else 0)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        """Mouse click on a result: same as Enter on that row."""
        event.stop()
        self._choose(event.option_index)

    def action_move(self, delta: int) -> None:
        """Up/down: move the highlight, stopping at the first and last row."""
        results = self.query_one(OptionList)
        if results.option_count:
            current = results.highlighted if results.highlighted is not None else 0
            results.highlighted = min(max(current + delta, 0), results.option_count - 1)

    def clear(self) -> None:
        """Empty the input; the Changed event that follows also empties the dropdown."""
        self.query_one(Input).value = ""

    def _choose(self, index: int) -> None:
        if not 0 <= index < len(self._matches):
            return                                  # no results: Enter does nothing
        item = self._matches[index].item
        self.clear()                                # D11: start the next search fresh
        self.query_one(Input).focus()
        self.post_message(self.Selected(item))

    def render_match_label(self, match: Match[Any]) -> Text:
        """How one result row looks, in black and white: no colour to lean on.

        Use match.spans to emphasise the matched characters with bold or underline.
        CLI touch: prefix rows with "  " and the highlighted one with "> ".
        Rich markup ("[b]Kend[/b]rick") or rich.text.Text with stylize(): pick one.
        Escape user-controlled text if you use markup (rich.markup.escape).
        """
        # rich Text, not markup: an artist name with "[" in it can't break anything
        if self._label is not None:
            # spans point into matched_text, not this label, so no highlighting here
            return Text(self._label(match.item))
        label = Text(match.matched_text)
        for start, end in match.spans:
            label.stylize("bold underline", start, end)
        return label
