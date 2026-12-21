# 0006: The search bar's move

* **Status:** accepted
* **Date:** 2026-11-10
* **Decision ID:** D11

## Decision
* **Instant**: the `-showing` class toggle docks the bar to the top. No animation yet
  (`styles.animate("offset", ...)` is the stretch goal).
* **The portrait sits top-right, at 70% size** (changed 2026-11-11; it was centred at full size).
  The box is still sized by `compute_art_box` with margin = max(`art_margin_cells`, bar
  height + 1), then both sides are scaled by `Settings.art_scale` (0.7). CSS `align: right top`
  plus `margin: 1 2 0 0` places it. At 120×40 the bar takes columns 2–41 and the
  48×22 portrait starts at column 70, so they sit side by side without overlapping.
* **The input clears after choosing**, so the next search starts empty. Keeping the
  name would mean deleting it before every new search.
* The dropdown draws on the `search` layer, above the `art` layer, with an opaque black
  background, so results cover the portrait cleanly.

## Consequences
Artists without a photo (Beyoncé today) still switch to state 2, with an empty middle
and a "no portrait yet" notification.

## What I learned
(Fill in.)
