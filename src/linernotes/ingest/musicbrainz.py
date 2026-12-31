"""Adapter: MusicBrainz web service -> facts in the store.

MusicBrainz rules: at most ~1 request/second, a meaningful User-Agent, fmt=json.
Every response is cached on disk (data/raw/musicbrainz/), so only the first run is slow.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

import httpx

from linernotes.store.db import add_fact, upsert_entity, upsert_source

BASE = "https://musicbrainz.org/ws/2"
WEB = "https://musicbrainz.org"
LICENSE = "CC0"
MIN_INTERVAL = 1.1          # seconds between requests (MusicBrainz asks for <= 1/s)
RETRY_STATUS = {429, 500, 502, 503, 504}   # 503 = going too fast; 5xx also when MusicBrainz is struggling
MAX_TRIES = 6
MAX_BACKOFF = 30           # seconds; waits go 2, 4, 8, 16, 30

# Set LINERNOTES_CONTACT to your repo URL; MusicBrainz uses it to reach you if your client misbehaves.
_contact = os.environ.get("LINERNOTES_CONTACT")
USER_AGENT = f"LinerNotes/0.1 ( {_contact} )" if _contact else "LinerNotes/0.1"

FEAT = re.compile(r"\b(?:feat|ft|featuring)\b", re.IGNORECASE)
RECORDING_INC = "artist-credits+artist-rels+recording-rels+work-rels+url-rels"


def cache_key(path: str, params: dict) -> str:
    """Same path + same params (in any order) -> same key."""
    blob = json.dumps([path, sorted(params.items())], separators=(",", ":"))
    return hashlib.sha1(blob.encode()).hexdigest()


class MusicBrainz:
    def __init__(self, cache_dir: Path, *, transport: httpx.BaseTransport | None = None,
                 sleep=time.sleep, clock=time.monotonic) -> None:
        self._cache = cache_dir
        self._http = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30, transport=transport)
        self._sleep, self._clock = sleep, clock
        self._last = float("-inf")
        self.requests = 0
        self.cache_hits = 0

    def get(self, path: str, **params) -> dict:
        """GET /ws/2/<path> as JSON. Cached on disk, rate-limited, retried on 429/503 and network errors."""
        params = {**params, "fmt": "json"}
        file = self._cache / f"{cache_key(path, params)}.json"
        if file.exists():
            self.cache_hits += 1
            return json.loads(file.read_text(encoding="utf-8"))

        for attempt in range(MAX_TRIES):
            wait = self._last + MIN_INTERVAL - self._clock()
            if wait > 0:
                self._sleep(wait)
            self._last = self._clock()
            self.requests += 1
            last_try = attempt == MAX_TRIES - 1
            try:
                response = self._http.get(f"{BASE}/{path}", params=params)
            except httpx.TransportError:
                if last_try:
                    raise
                self._sleep(_backoff(attempt))
                continue
            if response.status_code in RETRY_STATUS and not last_try:
                self._sleep(_backoff(attempt, response.headers.get("Retry-After")))
                continue
            response.raise_for_status()
            break

        data = response.json()
        # write-then-rename: an interrupted run never leaves a half-written cache file behind
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(file)
        return data

    def _browse(self, path: str, key: str, **params) -> list[dict]:
        """Collect every page of a browse request (100 per page)."""
        items: list[dict] = []
        while True:
            page = self.get(path, limit=100, offset=len(items), **params)
            items += page[key]
            if not page[key] or len(items) >= page[f"{key[:-1]}-count"]:
                return items

    def search_artist(self, name: str) -> list[dict]:
        return self.get("artist", query=name)["artists"]

    def album_groups(self, artist_mbid: str) -> list[dict]:
        return self._browse("release-group", "release-groups", artist=artist_mbid, type="album")

    def ep_groups(self, artist_mbid: str) -> list[dict]:
        return self._browse("release-group", "release-groups", artist=artist_mbid, type="ep")

    def releases_in_group(self, rg_mbid: str) -> list[dict]:
        return self._browse("release", "releases", **{"release-group": rg_mbid})

    def release(self, release_mbid: str) -> dict:
        return self.get(f"release/{release_mbid}", inc="recordings")

    def recording(self, rec_mbid: str) -> dict:
        return self.get(f"recording/{rec_mbid}", inc=RECORDING_INC)


def _backoff(attempt: int, retry_after: str | None = None) -> float:
    """Seconds to wait before retry number attempt+1: the server's Retry-After if it gave one, else doubling."""
    if retry_after and retry_after.isdigit():
        return min(int(retry_after), MAX_BACKOFF)
    return min(2 ** (attempt + 1), MAX_BACKOFF)


# --- pure rules (tested directly) ---------------------------------------------------------

def is_studio_album(group: dict) -> bool:
    """Album with no secondary types: skips compilations, live albums, mixtapes, soundtracks."""
    return group.get("primary-type") == "Album" and not group.get("secondary-types")


def pick_release(releases: list[dict], *, by_hand: bool = False) -> dict | None:
    """One release per album (ADR 0008): the earliest official one, ties broken by MBID.

    Releases without a date sort last. An album with no Official release (bootleg-only
    fan uploads) returns None and is skipped. One picked by hand may also be a promo, which is how free
    mixtapes and EPs are filed; still never a bootleg.
    """
    official = [r for r in releases if r.get("status") == "Official"]
    if by_hand and not official:
        official = [r for r in releases if r.get("status") != "Bootleg"]
    return min(official, key=lambda r: (r.get("date") or "9999", r["id"]), default=None)


def split_credits(artist_credit: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split an artist-credit into (main, featured) artists.

    Everyone after a join phrase like " feat. " / " ft. " / " featuring " is featured:
    "Kendrick Lamar feat. Jay Rock" -> ([Kendrick Lamar], [Jay Rock]).
    """
    main: list[dict] = []
    featured: list[dict] = []
    after_feat = False
    for credit in artist_credit:
        (featured if after_feat else main).append(credit["artist"])
        if FEAT.search(credit.get("joinphrase", "")):
            after_feat = True
    return main, featured


# --- ingest ---------------------------------------------------------------------------------

def _person(conn: sqlite3.Connection, artist: dict) -> str:
    return upsert_entity(conn, f"person:{artist['id']}", "person", artist["name"], mbid=artist["id"])


def pick_artist(results: list[dict], names: list[str]) -> dict | None:
    """The best-scored search result whose name or one of its aliases matches one of `names`.

    Falls back to the top result. Matching uses the search normalizer, so "Tyler, the Creator"
    matches "Tyler, The Creator".
    """
    from linernotes.search.normalize import normalize
    wanted = {normalize(n) for n in names}
    for r in results:
        if {normalize(r["name"]), *(normalize(a["name"]) for a in r.get("aliases", []))} & wanted:
            return r
    return results[0] if results else None


def ingest_artist(mb: MusicBrainz, conn: sqlite3.Connection, artist: dict,
                  exclude: tuple[str, ...] = (), include: tuple[str, ...] = ()) -> dict:
    """Store one MusicBrainz artist ({"id", "name"}): studio albums, tracks, credits and samples.

    `exclude` = album (release-group) IDs to skip, for albums MusicBrainz credits wrongly.
    `include` = ones to take whatever type they are filed under: a mixtape, or an EP. EPs only come in this way,
    because most of what is filed as one is a bootleg or a slice of an album.
    """
    artist_id = _person(conn, artist)

    everything = {g["id"]: g for g in [*mb.album_groups(artist["id"]), *(mb.ep_groups(artist["id"]) if include else [])]}
    # EPs last: a song on both an EP and an album belongs to whichever is stored first
    groups = sorted((g for g in everything.values() if (is_studio_album(g) or g["id"] in include) and g["id"] not in exclude),
                    key=lambda g: (g.get("primary-type") == "EP", g.get("first-release-date") or "9999", g["id"]))
    unmapped: Counter[str] = Counter()
    seen: set[str] = set()
    albums: list[str] = []
    incomplete: list[str] = []

    for group in groups:
        release = pick_release(mb.releases_in_group(group["id"]), by_hand=group["id"] in include)
        if release is None:
            continue
        year = (group.get("first-release-date") or "")[:4] or None
        album_id = upsert_entity(conn, f"album:{group['id']}", "album", group["title"], mbid=group["id"],
                                 extra={"year": year, "release": release["id"], "ep": group.get("primary-type") == "EP"})
        source = upsert_source(conn, "musicbrainz", f"{WEB}/release/{release['id']}", LICENSE)
        add_fact(conn, album_id, "by", artist_id, source)
        albums.append(group["title"])

        position, tracks = 0, []
        for medium in mb.release(release["id"]).get("media", []):
            for track in medium.get("tracks", []):
                rec = track["recording"]
                if rec.get("video"):        # a visual album's music videos repeat its songs (BEYONCÉ)
                    continue
                position += 1
                song_id = upsert_entity(conn, f"song:{rec['id']}", "song", rec["title"], mbid=rec["id"],
                                        extra={"position": position, "length": rec.get("length")})
                tracks.append(song_id)          # a song can be track 3 here and track 7 elsewhere
                add_fact(conn, song_id, "on_album", album_id, source)
                if rec["id"] not in seen:
                    seen.add(rec["id"])
                    try:
                        _ingest_recording(mb, conn, rec["id"], unmapped)
                    except httpx.HTTPError:
                        # one broken recording keeps its album link but no credits yet;
                        # it isn't cached, so the next run fetches it again
                        incomplete.append(rec["title"])
        upsert_entity(conn, album_id, "album", group["title"], extra={"tracks": tracks})

    conn.commit()
    by_relation = dict(conn.execute("SELECT relation, COUNT(*) FROM facts GROUP BY relation ORDER BY relation"))
    return {"artist": artist["name"], "albums": albums, "songs": len(seen), "facts": by_relation,
            "unmapped": dict(unmapped.most_common()), "incomplete": incomplete,
            "requests": mb.requests, "cache_hits": mb.cache_hits}


def _ingest_recording(mb: MusicBrainz, conn: sqlite3.Connection, mbid: str, unmapped: Counter[str]) -> None:
    data = mb.recording(mbid)
    song_id = f"song:{mbid}"
    source = upsert_source(conn, "musicbrainz", f"{WEB}/recording/{mbid}", LICENSE)

    deezer = deezer_track_id(data.get("relations", []))
    if deezer:
        upsert_entity(conn, song_id, "song", data["title"], mbid=mbid, extra={"deezer": deezer})

    main, featured = split_credits(data.get("artist-credit", []))
    for artist in main:
        add_fact(conn, song_id, "by", _person(conn, artist), source)
    for artist in featured:
        add_fact(conn, song_id, "featuring", _person(conn, artist), source)

    for rel in data.get("relations", []):
        kind, target = rel["type"], rel["target-type"]
        if target == "artist" and kind == "producer":
            add_fact(conn, song_id, "produced_by", _person(conn, rel["artist"]), source)
        elif target == "artist" and (parts := parts_played(kind, rel.get("attributes", []))):
            for part in parts:
                add_fact(conn, song_id, part, _person(conn, rel["artist"]), source)
        elif target == "recording" and kind == "samples material":
            other = rel["recording"]
            other_id = upsert_entity(conn, f"song:{other['id']}", "song", other["title"],
                                     mbid=other["id"], is_external=True)
            # who made the other record (same relation, same source): lets previews and covers match it
            for artist in split_credits(other.get("artist-credit", []))[0]:
                add_fact(conn, other_id, "by", _person(conn, artist), source)
            # forward: this recording samples the other one; backward: the other one samples this
            sampler, sampled = (song_id, other_id) if rel["direction"] == "forward" else (other_id, song_id)
            add_fact(conn, sampler, "samples", sampled, source)
        elif target == "url":
            pass                    # streaming links: the Deezer one is read above, the rest unused
        else:
            # not used yet; reported in the summary so nothing disappears silently
            unmapped[f"{target}:{kind}"] += 1


def parts_played(kind: str, attributes: list[str]) -> list[str]:
    """What a credit says somebody did, as relations: ["plays guitar"], ["sings backing vocals"], ["arranges strings"].

    Lead vocals are left out (that is the artist, or a feature), and so are engineers and mixers: they work on
    whole albums at a time, so sharing one says little about the music.
    """
    names = [a for a in attributes if a not in {"additional", "guest", "solo", "co", "assistant", "minor", "executive"}]
    if kind == "instrument":
        return [f"plays {a}" for a in names]
    if kind == "vocal":
        return ["sings backing vocals"] if {"background vocals", "choir vocals"} & set(names) else []
    if kind == "instrument arranger":
        return [f"arranges {a}" for a in names]
    return []


DEEZER_TRACK = re.compile(r"deezer\.com/(?:[a-z]{2}/)?track/(\d+)")


def deezer_track_id(relations: list[dict]) -> str | None:
    """The Deezer track id from a recording's url relations: exact, no fuzzy title matching."""
    for rel in relations:
        if rel.get("target-type") == "url" and (m := DEEZER_TRACK.search(rel["url"]["resource"])):
            return m.group(1)
    return None
