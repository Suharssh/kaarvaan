"""Palettes: the colours YOU choose, loaded from palettes/*.toml.

File format (see palettes/mine.toml):

    name = "mono"
    background = "#000000"
    [ramps]
    mono = ["#000000", "#ffffff"]   # dark -> light
    [ui]                            # optional, UI-only colours (never used by the art)
    dim = "#3a3a3a"

The current palette is two colours. The code stays general (N colours, ramps)
so you can try other palettes later without rewriting anything. The quantizer
only needs the flat colour list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from linernotes.art.colorspace import luminance

RGB = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Palette:
    name: str
    colors: tuple[RGB, ...]                                   # art colours: flat, de-duplicated, stable order
    ramps: dict[str, tuple[RGB, ...]] = field(default_factory=dict)
    ui: dict[str, RGB] = field(default_factory=dict)         # UI-only extras, e.g. {"dim": ...}
    explicit_background: RGB | None = None

    @property
    def background(self) -> RGB:
        """Screen colour around the art. The explicit `background` key if set, else the darkest colour.

        "Darkest" needs a lightness measure: use colorspace.luminance.
        """
        if self.explicit_background is not None:
            return self.explicit_background
        return min(self.colors, key=luminance)

    @property
    def foreground(self) -> RGB:
        """The lightest art colour. In a 1-bit palette this is the "ink" (white on black)."""
        return max(self.colors, key=luminance)

    @property
    def is_one_bit(self) -> bool:
        """True when there are exactly two art colours. The pipeline uses this
        to switch to the faster grayscale + threshold/dither path."""
        return len(self.colors) == 2


def parse_hex(value: str) -> RGB:
    """'#ff8800' or 'ff8800' or '#f80' -> (255, 136, 0).

    Raise ValueError on anything else, with the bad value in the message.
    """
    digits = value.removeprefix("#")
    # "#f80" is shorthand for "#ff8800"
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    try:
        if len(digits) != 6:
            raise ValueError
        return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))
    except ValueError:
        raise ValueError(f"not a hex colour: {value!r} (expected '#rrggbb' or '#rgb')") from None


def to_hex(rgb: RGB) -> str:
    """(255, 136, 0) -> '#ff8800'. Textual/Rich styles accept this form."""
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def load_palette(path: Path) -> Palette:
    """Read a palette TOML file with stdlib `tomllib`.

    tomllib.load() takes a file opened in BINARY mode; tomllib.loads() takes a str.
    Validate: at least 2 colours, every entry parses, ramps non-empty.
    Flatten ramps into `colors` in file order, dropping duplicates.
    Parse the optional `background` key and `[ui]` table.
    """
    import tomllib

    with path.open("rb") as f:
        data = tomllib.load(f)

    raw_ramps = data.get("ramps")
    if not isinstance(raw_ramps, dict) or not raw_ramps:
        raise ValueError(f"{path.name}: needs a [ramps] table with at least one ramp")

    ramps: dict[str, tuple[RGB, ...]] = {}
    for ramp_name, values in raw_ramps.items():
        if not values:
            raise ValueError(f"{path.name}: ramp {ramp_name!r} is empty")
        ramps[ramp_name] = tuple(parse_hex(v) for v in values)

    # flatten every ramp in file order; dict.fromkeys drops duplicates and keeps the order
    colors = tuple(dict.fromkeys(c for ramp in ramps.values() for c in ramp))
    if len(colors) < 2:
        raise ValueError(f"{path.name}: a palette needs at least 2 distinct colours")

    background = data.get("background")
    return Palette(
        name=data.get("name", path.stem),
        colors=colors,
        ramps=ramps,
        ui={k: parse_hex(v) for k, v in data.get("ui", {}).items()},
        explicit_background=parse_hex(background) if background else None,
    )


def palette_from_image(path: Path, n_colors: int) -> Palette:
    """Starting point only: pull `n_colors` representative colours from an image.

    Not needed for the 1-bit palette. Useful if you later experiment with
    more colours. Algorithms to learn: median cut, k-means in OKLab, or
    Pillow's Image.quantize(colors=n) followed by getpalette().
    """
    from PIL import Image

    # Pillow's median cut; getpalette() is a flat [r, g, b, r, g, b, ...] list
    img = Image.open(path).convert("RGB").quantize(colors=n_colors)
    flat = img.getpalette()[: n_colors * 3]
    colors = tuple(dict.fromkeys(tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)))
    return Palette(name=path.stem, colors=colors)
