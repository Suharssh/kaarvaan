"""Adapter: Genius API -> "About this song" + the best annotations, verbatim, each with its Genius link.

Nothing here is generated: the text is what Genius editors, contributors and verified artists wrote.
We never show the lyric lines the annotations are attached to (lyrics are copyrighted).
Genius terms: free for personal / non-commercial use; a commercial app needs a licence from Genius.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx

from linernotes.ingest.deezer import same_title
from linernotes.ingest.webcache import cached_json
from linernotes.search.normalize import normalize

API = "https://api.genius.com"
LICENSE = "Genius content, non-commercial use"
MAX_ANNOTATIONS = 6
MIN_VOTES = 3            # unverified annotations need some community agreement to show


def token() -> str | None:
    return os.environ.get("GENIUS_ACCESS_TOKEN") or None


def pick(hits: list[dict], title: str, artists: list[str]) -> dict | None:
    """The search hit whose title and primary artist match ours (normalized), else None."""
    wanted = {normalize(a) for a in artists}
    for hit in hits:
        song = hit.get("result", {})
        if (hit.get("type") == "song" and same_title(song.get("title", ""), title)
                and normalize(song.get("primary_artist", {}).get("name", "")) in wanted):
            return song
    return None


def best_annotations(referents: list[dict]) -> list[dict]:
    """Verified-by-artist first, then the most upvoted accepted ones. Text only, no lyric fragment."""
    found = []
    for ref in referents:
        for a in ref.get("annotations", []):
            text = (a.get("body") or {}).get("plain", "").strip()
            votes = a.get("votes_total") or 0
            if text and (a.get("verified") or (a.get("state") == "accepted" and votes >= MIN_VOTES)):
                found.append({"text": text, "verified": bool(a.get("verified")), "votes": votes,
                              "url": a.get("share_url") or a.get("url") or ref.get("url")})
    found.sort(key=lambda a: (not a["verified"], -a["votes"]))
    return found[:MAX_ANNOTATIONS]


def about(http: httpx.Client, cache_dir: Path, *, title: str, artists: list[str]) -> dict:
    """{"status": "ok"|"no_token"|"not_found", "url", "about": {text, verified}|None, "annotations": [...]}."""
    tok = token()
    if not tok:
        return {"status": "no_token"}
    headers = {"Authorization": f"Bearer {tok}"}
    get = lambda path, params: cached_json(http, cache_dir, f"{API}/{path}", params, headers)["response"]  # noqa: E731

    q = f"{title} {artists[0]}" if artists else title
    song = pick(get("search", {"q": q}).get("hits", []), title, artists)
    if song is None:
        return {"status": "not_found"}

    full = get(f"songs/{song['id']}", {"text_format": "plain"})["song"]
    text = ((full.get("description") or {}).get("plain") or "").strip()
    desc_annotations = (full.get("description_annotation") or {}).get("annotations") or [{}]
    referents = get("referents", {"song_id": song["id"], "text_format": "plain", "per_page": 50}).get("referents", [])
    return {
        "status": "ok",
        "url": full.get("url"),
        "license": LICENSE,
        # Genius puts "?" in description when nobody has written one yet
        "about": {"text": text, "verified": bool(desc_annotations[0].get("verified"))} if text and text != "?" else None,
        "annotations": best_annotations([r for r in referents if r.get("classification") != "unreviewed"]),
    }
