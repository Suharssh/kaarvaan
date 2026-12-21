# 0003: One screen, two states

* **Status:** accepted
* **Date:** 2026-11-10
* **Decision ID:** D3

## Context
The search bar starts centred and moves to the top-left once an artist is showing.
It is the same bar: same typed text, same focus.

## Options considered
1. **One `MainScreen`, CSS class `-showing`** toggles the layout.
2. **Two screens** (search screen, artist screen), push/pop between them.

## Decision
One screen. The bar never gets rebuilt, so its text and focus survive the switch,
and the whole state change is `set_class(artist is not None, "-showing")`; CSS does the moving.
Two screens would need a second copy of the bar plus code to carry its state across.

Services: the catalog, palette and art cache live on the `App` (`self.app.palette`);
the `SearchIndex` is passed into `MainScreen(index)`. The index is the thing a test
most wants to fake, and a constructor argument is the easiest place to swap one in.

`Settings` is frozen: nothing can change a path or the dither mid-session behind
another widget's back. Changing one at runtime means building a new one with
`dataclasses.replace`.

## Consequences
Every state-2 rule in `app.tcss` starts with `MainScreen.-showing`. Both widgets
always exist; `PixelArt` is just `display: none` in state 1.

## What I learned
(Fill in.)
