"""Adapter: Deezer's public API -> 30 second preview + cover art for one song. No key needed.

Exact first: MusicBrainz often links the recording to its Deezer track id. Otherwise search, and
accept a result only when title AND artist match after normalizing: a silent song beats a wrong one.
Deezer's preview URLs are signed and die ~15 minutes after they're issued, so a lookup for playing
is cached for PREVIEW_TTL only. Cover art doesn't expire: a lookup for the cover reads any cached answer.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx

from linernotes.ingest.webcache import cached_json
from linernotes.search.normalize import normalize

API = "https://api.deezer.com"
PREVIEW_TTL = 5 * 60    # seconds. Links live ~15 min; the page keeps one up to 5 more, and a clip runs 30 s
_BRACKETS = re.compile(r"\s*[(\[].*?[)\]]")     # "(feat. Jay Rock)", "[Remastered]"


def same_title(a: str, b: str) -> bool:
    return normalize(_BRACKETS.sub("", a)) == normalize(_BRACKETS.sub("", b))


def pick(results: list[dict], title: str, artists: list[str]) -> dict | None:
    """The first track whose title and (one of the) artist names match ours."""
    wanted = {normalize(a) for a in artists} - {""}
    for r in results:
        artist = normalize((r.get("artist") or {}).get("name", ""))
        # the whole name: "Drake" is not "Drake Bell", and "Ye" is not "Yeah Yeah Yeahs"
        if r.get("preview") and same_title(r.get("title", ""), title) and artist in wanted:
            return r
    return None


def preview(http: httpx.Client, cache_dir: Path, *, deezer_id: str | None, title: str,
            artists: list[str], max_age: float | None = PREVIEW_TTL) -> dict | None:
    """{preview_url, artwork_url, deezer_url, match: "exact"|"search"} or None when nothing safe matches.

    max_age=None reuses any cached answer, however old: right for cover art, wrong for playing.
    """
    hit, match = None, "exact"
    if deezer_id:
        track = cached_json(http, cache_dir, f"{API}/track/{deezer_id}", max_age=max_age)
        hit = track if track.get("preview") else None   # deleted tracks answer {"error": ...}
    if hit is None and artists:
        match, bare = "search", _BRACKETS.sub("", title)
        # the fielded query misses whole albums (good kid, m.A.A.d city); plain text finds them, and
        # pick() still demands the same title and artist, so the fallback can't pick a wrong song
        for q in (f'artist:"{artists[0]}" track:"{bare}"', f"{artists[0]} {bare}"):
            hit = pick(cached_json(http, cache_dir, f"{API}/search", {"q": q}, max_age=max_age).get("data", []),
                       title, artists)
            if hit:
                break
    if hit is None:
        return None
    album = hit.get("album") or {}
    return {"preview_url": hit["preview"], "artwork_url": album.get("cover_big") or album.get("cover_xl"),
            "deezer_url": hit.get("link"), "match": match}
