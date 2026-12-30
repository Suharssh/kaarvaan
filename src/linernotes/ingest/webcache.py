"""Disk cache for the on-demand sources (Deezer, Genius): fetch once, then read the file."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import httpx

from linernotes.ingest.musicbrainz import cache_key


def cached_json(http: httpx.Client, cache_dir: Path, url: str, params: dict | None = None,
                headers: dict | None = None, *, max_age: float | None = None) -> dict:
    """GET url as JSON, cached by (url, params); max_age (seconds) for answers that go stale.

    Errors raise and are never cached.
    """
    params = params or {}
    file = cache_dir / f"{cache_key(url, params)}.json"
    if file.exists() and (max_age is None or time.time() - file.stat().st_mtime < max_age):
        return json.loads(file.read_text(encoding="utf-8"))
    response = http.get(url, params=params, headers=headers)
    response.raise_for_status()
    data = response.json()
    _write(file, json.dumps(data).encode())
    return data


def cached_bytes(http: httpx.Client, cache_dir: Path, url: str) -> bytes:
    file = cache_dir / f"{cache_key(url, {})}.bin"
    if file.exists():
        return file.read_bytes()
    response = http.get(url)
    response.raise_for_status()
    _write(file, response.content)
    return response.content


def _write(file: Path, data: bytes) -> None:
    # write-then-rename: an interrupted request never leaves half a file behind
    file.parent.mkdir(parents=True, exist_ok=True)
    # a name of its own per write: two requests for one song (cover + preview) must not share a temp file
    with tempfile.NamedTemporaryFile(dir=file.parent, suffix=".tmp", delete=False) as f:
        f.write(data)
    tmp = Path(f.name)
    try:
        tmp.replace(file)
    except PermissionError:             # Windows: someone is reading or replacing it right now
        tmp.unlink(missing_ok=True)     # the cache is only a shortcut; the caller already has the data
