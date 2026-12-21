# 0005: How the art looks: encoding, brightness, dithering, 1-bit

* **Status:** accepted
* **Date:** 2026-11-10
* **Decision IDs:** D2, D7, D8, D9

## D7: Brightness
**Rec. 709 weights.** `to_grayscale` applies them on linear light (then re-encodes to
sRGB); `quantize` applies them directly to the sRGB values. For a grey input the two agree.
Plain RGB averaging rates blue as bright as green; the weights fix that.
Compare with `--compare-luma`.

## D8: Resampling, tone, dithering
* (a) **LANCZOS** downscale: dithering softens edges, so feed it crisp input.
* (b) `preprocess`: **autocontrast** (3% cutoff at each end) so every face uses the full
  black-to-white range, then gamma 1.1 to darken mid-tones slightly (fewer stray dots in
  flat areas). After downscaling, an **unsharp mask** keeps eyes, nose and mouth crisp.
* (c) **Floyd-Steinberg** (the `Settings.dither` default) for the finest grain, plus
  **seeded film grain** (`Settings.grain = 0.03`): Gaussian noise added before dithering.
  A fixed seed means the same grain on every redraw, so the portrait doesn't shimmer
  on resize. Atkinson (crisper) and ordered (regular texture) stay available.
* (d) **Background removal**: a flood fill from the border through pixels within 0.10 of
  the border's median brightness turns a plain background black. On busy backgrounds the
  fill stops almost at once, so it fails safe. Lower `tol` to ~0.06 if it eats into hair
  or clothing.

Order inside `pixelate`: crop → preprocess → downscale → sharpen → quantize (background
removal and grain happen inside quantize).

## D2: Encoding
**Braille** (the `Settings.art_encoding` default): 4× the pixels of half blocks, and it
beat them on real photos. Half blocks stay available for a chunkier "pixel art" look.
**Decide by eye:**
`python scripts/preview_art.py assets/artists/<id>.png --compare-encoding` on 3 portraits.

## D9: Strict 1-bit
**Strict.** `app.tcss` hard-codes black and white; the palette TOML drives only the
art. The placeholder is italic, not grey, and the highlighted result is an inverted bar.

## Evidence to add
Screenshots of `--compare-dither` / `--compare-encoding` on 3 portraits (Win+Shift+S).

## What I learned
(Fill in.)
