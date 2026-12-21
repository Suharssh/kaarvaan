"""Settings: every path and tunable lives here, not scattered through the code."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DitherMode = Literal["none", "ordered", "atkinson", "floyd-steinberg"]
Encoding = Literal["half", "quadrant", "braille"]


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable app configuration.

    DECISION (ARCHITECTURE.md D3): why frozen? Think about what could go wrong if
    a screen mutated settings mid-session, and how you would "change palette" at
    runtime if you later want that (hint: dataclasses.replace).
    """

    project_root: Path
    catalog_path: Path
    assets_dir: Path          # artist source images live here (you pick them)
    palettes_dir: Path
    cache_dir: Path           # rendered art cache (see art/cache.py)
    palette_name: str = "mine"
    dither: DitherMode = "floyd-steinberg"   # D8: finest grain
    art_encoding: Encoding = "braille"       # D2: braille beat half blocks on real photos
    grain: float = 0.03                      # film grain strength; 0 = none
    art_margin_cells: int = 2         # minimum gap between art and terminal edge
    art_scale: float = 0.7            # portrait size vs the largest box that fits (0.7 = 30% smaller)
    use_cache: bool = True
    sixel: bool = False               # draw the portrait as a real Sixel image (set at startup if supported)

    @property
    def db_path(self) -> Path:        # the fact store (git-ignored)
        return self.project_root / "data" / "linernotes.db"

    @property
    def raw_dir(self) -> Path:        # cached raw API responses (git-ignored)
        return self.project_root / "data" / "raw"


def find_project_root(start: Path | None = None) -> Path:
    """Walk up from `start` (default: this file) until a dir containing pyproject.toml.

    Why this exists: so `python -m linernotes` works no matter which directory
    you launch it from. Alternative to research: importlib.resources (what you
    would use once the package is installed somewhere else).
    """
    here = (start or Path(__file__)).resolve()
    # check the folder itself, then every parent up to the drive root
    for folder in (here, *here.parents):
        if (folder / "pyproject.toml").is_file():
            return folder
    raise FileNotFoundError(f"no pyproject.toml found above {here}; run linernotes from inside the project")


def load_settings(
    *,
    catalog: str | None = None,
    palette: str | None = None,
    dither: DitherMode | None = None,
    use_cache: bool | None = None,
    sixel: bool | None = None,
) -> Settings:
    """Build Settings from defaults, overridden by any non-None argument.

    Optional stretch: also read overrides from environment variables
    (e.g. LINERNOTES_PALETTE). Decide precedence: CLI > env > defaults.
    """
    root = find_project_root()
    # only pass the overrides that were actually given, so the dataclass defaults apply otherwise
    extras = {k: v for k, v in {"palette_name": palette, "dither": dither, "use_cache": use_cache,
                                     "sixel": sixel}.items()
              if v is not None}
    return Settings(
        project_root=root,
        catalog_path=Path(catalog).resolve() if catalog else root / "data" / "catalog.json",
        assets_dir=root / "assets" / "artists",
        palettes_dir=root / "palettes",
        cache_dir=root / ".art-cache",
        **extras,
    )
