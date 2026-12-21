"""Image -> small, palette-limited pixel grid (a Pillow Image in mode "RGB").

With the black-and-white palette, this module decides how a photo of a face
becomes a pattern of black and white pixels. Dithering is the core of it.
"""

from __future__ import annotations

import random
from collections import deque
from pathlib import Path
from typing import Literal

from PIL import Image, ImageFilter, ImageOps

from linernotes.art.colorspace import RGB, luminance
from linernotes.art.palette import Palette

DitherMode = Literal["none", "ordered", "atkinson", "floyd-steinberg"]

def _linear_to_srgb(v: float) -> float:
    """0..1 linear light -> 0..1 sRGB (the inverse of colorspace.srgb_to_linear)."""
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def load_image(path: Path) -> Image.Image:
    """Open, apply EXIF orientation (ImageOps.exif_transpose), convert to RGB.

    Phone photos are often stored sideways and rotated by an EXIF flag. Skip
    this step and some portraits will render lying down.
    """
    with Image.open(path) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def crop_to_aspect(img: Image.Image, aspect: float, *, focus: tuple[float, float] = (0.5, 0.4)) -> Image.Image:
    """Crop (never stretch) to width/height == aspect.

    `focus` is where to keep, as fractions of (width, height). For portraits the
    face is usually above centre, hence 0.4.
    """
    w, h = img.size
    fx, fy = focus
    if w / h > aspect:
        # too wide: keep full height, cut the sides
        new_w = max(1, round(h * aspect))
        left = round((w - new_w) * fx)
        return img.crop((left, 0, left + new_w, h))
    # too tall (or exact): keep full width, cut top/bottom around the face
    new_h = max(1, round(w / aspect))
    top = round((h - new_h) * fy)
    return img.crop((0, top, w, top + new_h))


def to_grayscale(img: Image.Image) -> Image.Image:
    """RGB -> mode "L" (0..255) using YOUR luminance choice (colorspace.luminance).

    Pillow's img.convert("L") uses a fixed formula on gamma-encoded values.
    Compare it with yours on a colourful photo.
    """
    # luminance() is LINEAR light; encode it back to sRGB so mid-grey stays ~128, not ~55
    cache: dict[RGB, int] = {}
    out = []
    for p in img.convert("RGB").get_flattened_data():
        if p not in cache:
            cache[p] = round(_linear_to_srgb(luminance(p)) * 255)
        out.append(cache[p])
    gray = Image.new("L", img.size)
    gray.putdata(out)
    return gray


def preprocess(img: Image.Image, *, cutoff: float = 3, gamma: float = 1.1) -> Image.Image:
    # stretch the darkest/brightest `cutoff`% to pure black/white -> the face uses the full range
    img = ImageOps.autocontrast(img, cutoff=cutoff)
    # gamma > 1 darkens the mid-tones a little -> fewer stray dots in flat areas
    if gamma != 1.0:
        lut = [round(255 * (i / 255) ** gamma) for i in range(256)]
        img = img.point(lut * len(img.getbands()))
    return img


def sharpen(img: Image.Image) -> Image.Image:
    # run AFTER downscaling: makes eyes, nose and mouth edges crisp so dithering keeps them
    return img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=140, threshold=1))


def drop_background(v: list[list[float]], tol: float = 0.10) -> list[list[float]]:
    # brightness of the border = the background's brightness (median, so a few odd pixels don't matter)
    h, w = len(v), len(v[0])
    border = sorted([v[0][x] for x in range(w)] + [v[h - 1][x] for x in range(w)]
                    + [v[y][0] for y in range(h)] + [v[y][w - 1] for y in range(h)])
    bg = border[len(border) // 2]

    # flood fill inward from every border pixel that looks like background
    is_bg = [[False] * w for _ in range(h)]
    queue = deque()
    for y in range(h):
        for x in range(w):
            if (y in (0, h - 1) or x in (0, w - 1)) and abs(v[y][x] - bg) < tol:
                is_bg[y][x] = True
                queue.append((y, x))
    while queue:
        y, x = queue.popleft()
        for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
            if 0 <= ny < h and 0 <= nx < w and not is_bg[ny][nx] and abs(v[ny][nx] - bg) < tol:
                is_bg[ny][nx] = True
                queue.append((ny, nx))

    # background -> black (0); the subject stays as it was
    return [[0.0 if is_bg[y][x] else v[y][x] for x in range(w)] for y in range(h)]


def downscale(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Resize to exactly `size` (width, height) pixels.

    Filters: NEAREST (noisy), BOX (clean average), LANCZOS (sharp, can halo).
    For dithering, a slightly SHARP downscale (LANCZOS) often reads better:
    dithering softens edges, so you want them crisp going in. Compare. (D8a)

    Note: `size` need not have the image's aspect ratio. For quadrant
    encoding the pixel grid is deliberately squashed (render.pixels_per_cell).
    """
    # D8a: LANCZOS. Dithering softens edges, so feed it a crisp image.
    return img.resize(size, Image.Resampling.LANCZOS)


def bayer_matrix(n: int) -> list[list[float]]:
    """n x n ordered-dither threshold matrix (n a power of 2), values in [0, 1).

    Build it recursively from the 2x2 base (Wikipedia "Ordered dithering").
    """
    if n < 1 or n & (n - 1):
        raise ValueError(f"bayer size must be a power of 2, got {n}")
    m = [[0]]
    # each step: M(2k) = [[4M, 4M+2], [4M+3, 4M+1]]
    while len(m) < n:
        top = [[4 * v for v in row] + [4 * v + 2 for v in row] for row in m]
        bottom = [[4 * v + 3 for v in row] + [4 * v + 1 for v in row] for row in m]
        m = top + bottom
    return [[v / (n * n) for v in row] for row in m]


# Floyd-Steinberg: where a pixel's rounding error goes, and how much of it (out of 16)
#        [ x ] 7
#    3     5    1
_FLOYD_STEINBERG = ((1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1))
# Atkinson: 1/8 to six neighbours (only 6/8 of the error is spread -> crisper)
_ATKINSON = ((1, 0, 1), (2, 0, 1), (-1, 1, 1), (0, 1, 1), (1, 1, 1), (0, 2, 1))
_KERNELS = {"floyd-steinberg": (_FLOYD_STEINBERG, 16), "atkinson": (_ATKINSON, 8)}


def _brightness(rgb: tuple[int, int, int]) -> float:
    # how bright a colour LOOKS, 0..1 (Rec. 709 weights: green looks brightest, blue darkest)
    r, g, b = rgb
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def quantize(
    img: Image.Image,
    palette: Palette,
    *,
    dither: DitherMode = "floyd-steinberg",
    strength: float = 1.0,
    grain: float = 0.0,
    seed: int = 7,
    remove_bg: bool = False,
) -> Image.Image:
    """Map every pixel to a palette colour.

    DECISION D8b, dithering. With 2 colours this choice IS the look:
      none            -> hard threshold. Bold, poster-like silhouettes. Faces lose detail.
      ordered (Bayer) -> regular cross-hatch texture. Each pixel decided
                         independently, so stable if you ever animate it.
      atkinson        -> classic 1-bit Macintosh look. Spreads only 6/8 of the
                         error, so highlights and shadows stay clean and contrasty.
                         Usually the best-looking for 1-bit portraits.
      floyd-steinberg -> spreads all the error. Smoothest greys, but muddier and
                         "noisier" than Atkinson in 1-bit.
    Error-diffusion methods (atkinson, floyd-steinberg) ripple when one input
    pixel changes, so they flicker in animation. Ordered dithering doesn't.

    1-bit fast path (palette.is_one_bit): work in grayscale, compare against a
    threshold, output palette.background / palette.foreground. No colour search.

    Done when: every pixel of the result is in palette.colors (there's a test).
    """
    # the two colours to draw with: darkest = "off" (background), lightest = "on" (ink)
    off = min(palette.colors, key=_brightness)
    on = max(palette.colors, key=_brightness)

    # work on brightness values 0..1, one row per list: v[y][x]
    w, h = img.size
    px = img.convert("RGB").load()
    v = [[_brightness(px[x, y]) for x in range(w)] for y in range(h)]

    # plain background -> black, so the face stands out
    if remove_bg:
        v = drop_background(v)

    # film grain: a little random noise BEFORE dithering
    # fixed seed -> the same grain every redraw, so the portrait doesn't shimmer on resize
    if grain > 0:
        rng = random.Random(seed)
        for y in range(h):
            row = v[y]
            for x in range(w):
                row[x] += rng.gauss(0.0, grain)

    out = Image.new("RGB", (w, h), off)
    put = out.load()

    # ordered (Bayer): compare each pixel against a repeating threshold pattern
    if dither == "ordered":
        m = bayer_matrix(4)
        for y in range(h):
            for x in range(w):
                t = 0.5 + (m[y % 4][x % 4] + 1 / 32 - 0.5) * strength
                if v[y][x] > t:
                    put[x, y] = on
        return out

    # error diffusion (floyd-steinberg / atkinson) or plain threshold ("none")
    kernel, total = _KERNELS.get(dither, ((), 1))
    for y in range(h):
        for x in range(w):
            old = v[y][x]
            lit = old > 0.5                     # snap to white or black
            if lit:
                put[x, y] = on
            # the rounding error: how far the snapped pixel is from what it should have been
            err = (old - (1.0 if lit else 0.0)) * strength / total
            # push that error onto neighbours not yet visited -> they compensate -> grain
            for dx, dy, share in kernel:
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and ny < h:
                    v[ny][nx] += err * share
    return out


def pixelate(
    img: Image.Image,
    palette: Palette,
    size: tuple[int, int],
    *,
    dither: DitherMode = "floyd-steinberg",
    aspect: float | None = None,
    grain: float = 0.0,
) -> Image.Image:
    """crop_to_aspect -> preprocess -> downscale -> sharpen -> quantize. Just composition.

    `aspect` is the PHYSICAL shape to crop to. It differs from size[0] / size[1]
    when the pixels aren't square (quadrant encoding), so the pipeline passes it.
    """
    img = crop_to_aspect(img, aspect if aspect is not None else size[0] / size[1])
    img = preprocess(img)
    img = downscale(img, size)
    img = sharpen(img)
    return quantize(img, palette, dither=dither, grain=grain, remove_bg=True)
