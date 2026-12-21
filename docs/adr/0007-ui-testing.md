# 0007: Testing the UI

* **Status:** accepted
* **Date:** 2026-11-10
* **Decision ID:** D12

## Decision
One Pilot test (`tests/test_ui.py`) via `App.run_test()`: type "kend" → Enter → assert
`-showing` is set, `PixelArt` is displayed and the art rendered → Esc → assert both are gone.
It asserts **state, not pixels**, so style tweaks don't break it. It runs under
`asyncio.run`, so no pytest-asyncio dependency is needed. It uses a generated image in a temp
folder, because the real photos are git-ignored.

No snapshot tests yet (`pytest-textual-snapshot`). Add them once the look stops changing.

## What I learned
The Pilot test caught a real bug on its first run: the worker was named `_render`, which
silently overrode Textual's own `Widget._render` and crashed the first repaint.
