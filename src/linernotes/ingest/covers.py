"""Adapter: Cover Art Archive (MusicBrainz + Internet Archive) -> album covers, by exact release-group id.

Kept on disk once fetched, so the archive's slow first answer (1-7 s) is paid once. Fetch them all up front:

    python -m linernotes.ingest.covers
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from linernotes.ingest.webcache import cached_bytes

URL = "https://coverartarchive.org/release-group/{}/front-250"


def album_cover(http: httpx.Client, cache_dir: Path, release_group: str) -> bytes | None:
    """The front cover, or None if the archive has none."""
    try:
        return cached_bytes(http, cache_dir, URL.format(release_group))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return None
        raise


def main() -> int:
    from linernotes.config import load_settings
    from linernotes.store.db import connect

    settings = load_settings()
    conn = connect(settings.db_path)
    albums = conn.execute("SELECT id, name FROM entities WHERE kind = 'album' ORDER BY name").fetchall()
    conn.close()

    def fetch(album) -> str | None:
        """What went wrong, or None."""
        for last in (False, True):
            try:
                found = album_cover(http, settings.raw_dir / "covers", album[0].split(":", 1)[1])
                return None if found else f"no cover: {album[1]}"
            except httpx.HTTPError as e:
                if last:
                    return f"failed ({type(e).__name__}), run again: {album[1]}"

    with httpx.Client(timeout=30, headers={"User-Agent": "LinerNotes/0.1"}, follow_redirects=True) as http, \
            ThreadPoolExecutor(4) as pool:
        problems = [p for p in pool.map(fetch, albums) if p]
    print(f"{len(albums) - len(problems)} of {len(albums)} covers on disk", *problems, sep="\n")
    return 1 if any(p.startswith("failed") for p in problems) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
