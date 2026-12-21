# quick check: can this terminal show real images inside a Textual app?
import sys

import textual_image.renderable  # noqa: F401  (import BEFORE the app starts: it probes terminal support)
from textual.app import App, ComposeResult
from textual_image.widget import Image


class SixelTest(App[None]):
    def compose(self) -> ComposeResult:
        yield Image(sys.argv[1])


SixelTest().run()
