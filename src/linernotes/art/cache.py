"""Cache rendered pixel grids so a resize or revisit doesn't redo the whole pipeline.

DECISION D4: in-memory only (functools.lru_cache / dict) vs on-disk (.art-cache/)?
Start in memory. Go to disk only if you can MEASURE a slow startup.
The hard part of caching is the key: anything that changes the output must be
in it, or you will show stale art.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from pathlib import Path

from PIL import Image

from linernotes.art.palette import Palette

# bump this whenever the pipeline's output changes for the same inputs, so old cached art is ignored
PIPELINE_VERSION = 3


def cache_key(image_path: Path, palette: Palette, size: tuple[int, int], dither: str, encoding: str,
              grain: float = 0.0) -> str:
    """Stable string identifying one render.

    Must change when: the image file changes (mtime or content hash?), the
    palette's colours change (not just its name!), the size, dither mode or
    encoding changes, or your pipeline code changes (add a PIPELINE_VERSION constant).
    hashlib.sha256 over a joined string is fine.
    """
    stat = image_path.stat()
    # path + mtime + byte size: cheap, and changes whenever the file is replaced or edited
    parts = [PIPELINE_VERSION, image_path.resolve(), stat.st_mtime_ns, stat.st_size,
             palette.colors, size, dither, encoding, grain]
    return hashlib.sha256(repr(parts).encode()).hexdigest()


class ArtCache:
    def __init__(self, directory: Path | None = None, *, max_items: int = 64) -> None:
        """directory=None means memory-only."""
        # D4: memory first; the directory is optional and only used if passed in
        self._directory = directory
        self._max_items = max_items
        self._memory: OrderedDict[str, Image.Image] = OrderedDict()
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)

    def get(self, key: str) -> Image.Image | None:
        if key in self._memory:
            self._memory.move_to_end(key)          # just used -> most recent
            return self._memory[key]
        if self._directory is not None:
            path = self._directory / f"{key}.png"
            if path.is_file():
                with Image.open(path) as img:
                    found = img.convert("RGB")
                self._remember(key, found)
                return found
        return None

    def put(self, key: str, img: Image.Image) -> None:
        """Evict the least-recently-used entry past max_items (collections.OrderedDict)."""
        self._remember(key, img)
        if self._directory is not None:
            img.save(self._directory / f"{key}.png")

    def _remember(self, key: str, img: Image.Image) -> None:
        self._memory[key] = img
        self._memory.move_to_end(key)
        while len(self._memory) > self._max_items:
            self._memory.popitem(last=False)       # drop the least recently used
