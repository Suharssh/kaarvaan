"""D12: one end-to-end UI test with Textual's Pilot. Asserts state (CSS class, display), not pixels."""

import asyncio

from PIL import Image

from linernotes.config import Settings
from linernotes.ui.app import LinerNotesApp
from linernotes.ui.screens.main import MainScreen
from linernotes.ui.widgets.pixel_art import PixelArt
from tests.conftest import ROOT


def make_settings(tmp_path, catalog_path) -> Settings:
    # a generated portrait, so the test doesn't depend on the git-ignored real photos
    assets = tmp_path / "artists"
    assets.mkdir()
    Image.new("RGB", (40, 60), (200, 200, 200)).save(assets / "kendrick-lamar.png")
    return Settings(project_root=ROOT, catalog_path=catalog_path, assets_dir=assets,
                    palettes_dir=ROOT / "palettes", cache_dir=tmp_path / "cache")


def test_search_select_and_clear(tmp_path, catalog_path):
    async def run() -> None:
        app = LinerNotesApp(make_settings(tmp_path, catalog_path))
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, MainScreen)
            art = screen.query_one(PixelArt)
            assert not screen.has_class("-showing") and not art.display

            # a nickname finds the artist, but the dropdown lists the real name
            await pilot.press(*"kdot")
            await pilot.pause()
            from textual.widgets import OptionList
            assert str(screen.query_one(OptionList).get_option_at_index(0).prompt) == "Kendrick Lamar"
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert screen.has_class("-showing") and art.display
            assert screen.artist.id == "kendrick-lamar"
            assert art.cells, "the portrait should have rendered"
            name = screen.query_one("#artist-name")
            assert name.display and str(name.render()) == "KENDRICK LAMAR"

            await pilot.press("escape")
            await pilot.pause()
            assert not screen.has_class("-showing") and not art.display and not name.display

    asyncio.run(run())
