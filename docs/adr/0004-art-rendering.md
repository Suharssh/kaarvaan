# 0004: Where and when art is rendered

* **Status:** accepted
* **Date:** 2026-11-10
* **Decision ID:** D4

## Context
`render_art` (load, crop, scale, dither, encode) runs whenever an artist is chosen
and whenever the terminal is resized.

## Evidence
`timeit`, 68×32-cell box:

| Image | Encoding | none | ordered | atkinson | floyd-steinberg |
|---|---|---|---|---|---|
| kendrick-lamar.png (small) | half | 10 ms | 8 ms | 12 ms | 10 ms |
| kendrick-lamar.png (small) | braille | 13 ms | 16 ms | 30 ms | 25 ms |
| frank-ocean.png (1.9 MB source) | half | 304 ms | 301 ms | 325 ms | 429 ms |
| frank-ocean.png (1.9 MB source) | braille | 431 ms | 437 ms | 467 ms | 475 ms |

The large photo costs ~300 ms just to decode and downscale: a visible freeze if done
on the event loop.

## Decision
* A **thread worker** (`@work(thread=True, exclusive=True)`): the UI never blocks, and a
  newer request (another artist, another size) cancels the older one. A cancelled
  worker's result is dropped instead of being shown.
* **Debounced resize**: each resize event restarts a 0.15 s timer, and only the last one renders.
* An **in-memory LRU cache** (64 entries) keyed by image path + mtime + file size +
  palette colours + pixel size + dither + encoding + `PIPELINE_VERSION`. It stores the
  dithered pixel image; turning that into cells is cheap. No disk cache until startup is
  measurably slow (`ArtCache(directory)` already supports one).

## Consequences
Coming back to an artist at the same size is instant. Shrinking the source photos would
make first renders fast too.

## What I learned
(Fill in.)
