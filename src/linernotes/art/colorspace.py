"""Colour and brightness.

With a black-and-white palette, "which palette colour is nearest?" reduces to
"is this pixel brighter than some threshold?". So the function that matters most
is `luminance`: how bright a colour LOOKS. (R + G + B) / 3 is wrong. Pure green
looks far brighter than pure blue. Compare Rec. 709 luma and OKLab L on the same
portrait. Skin tones and coloured backgrounds come out visibly different.

DECISION D7: `nearest` (RGB vs OKLab) only matters if you ever use a palette
with more than two colours. Implement it anyway: it is the general case, and
the tests cover it.
"""

from __future__ import annotations

from collections.abc import Sequence

RGB = tuple[int, int, int]
Lab = tuple[float, float, float]


def srgb_to_linear(channel: int) -> float:
    """0..255 sRGB channel -> 0..1 linear light. (Gamma curve; see the OKLab post.)"""
    c = channel / 255
    # the sRGB curve: a short straight segment near black, then a 2.4 power curve
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rgb_to_oklab(rgb: RGB) -> Lab:
    """sRGB -> OKLab. Björn Ottosson's post gives the two 3x3 matrices and a cube root."""
    r, g, b = (srgb_to_linear(c) for c in rgb)
    # linear sRGB -> LMS cone response (Ottosson's M1)
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    # the cube root squashes it towards how bright things LOOK
    l, m, s = (v ** (1 / 3) for v in (l, m, s))
    # LMS' -> Lab (Ottosson's M2)
    return (
        0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
    )


def luminance(rgb: RGB) -> float:
    """Perceived brightness in [0, 1]. 0 = black, 1 = white.

    Options: Rec. 709 relative luminance on LINEAR channels
    (0.2126 R + 0.7152 G + 0.0722 B), or OKLab L. Pick one, write down why.
    Either way: pure green must come out brighter than pure blue.
    """
    # D7: Rec. 709 on LINEAR light. Cheaper than OKLab and the weights alone fix green-vs-blue.
    r, g, b = (srgb_to_linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def distance_rgb(a: RGB, b: RGB) -> float:
    """Squared Euclidean distance in RGB. (Why squared? You only compare, never display.)"""
    return sum((x - y) ** 2 for x, y in zip(a, b))


def distance_oklab(a: Lab, b: Lab) -> float:
    """Squared Euclidean distance in OKLab."""
    return sum((x - y) ** 2 for x, y in zip(a, b))


def nearest(rgb: RGB, palette: Sequence[RGB], *, space: str = "oklab") -> RGB:
    """Return the palette colour closest to `rgb`.

    Performance: this runs once per pixel (e.g. 160x100 = 16,000 times per render).
    Convert the palette to OKLab ONCE, not once per pixel. Later options to look
    up: functools.lru_cache on the input colour, or a 32x32x32 lookup table.
    """
    if space == "rgb":
        return min(palette, key=lambda p: distance_rgb(rgb, p))
    if space != "oklab":
        raise ValueError(f"unknown colour space {space!r}; use 'rgb' or 'oklab'")
    target = rgb_to_oklab(rgb)
    # ponytail: converts the palette on every call; cache it if colour palettes get big
    return min(palette, key=lambda p: distance_oklab(target, rgb_to_oklab(p)))
