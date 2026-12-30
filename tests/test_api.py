"""The web API end to end, on a tiny database and a fake network (no Deezer or Genius calls)."""

from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from linernotes.config import Settings
from linernotes.ingest import deezer, genius
from linernotes.ingest.musicbrainz import deezer_track_id
from linernotes.store.db import add_fact, connect, upsert_entity, upsert_source

ROOT = Path(__file__).resolve().parents[1]


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (200, 120, 40)).save(buf, "PNG")
    return buf.getvalue()


CALLS: list[str] = []      # every URL the fake network was asked for
ARCHIVE_UP: list[bool] = [True]      # emptied by a test: the Cover Art Archive has nothing


def fake_network(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    CALLS.append(url)
    if url.startswith("https://api.deezer.com/track/D1"):
        return httpx.Response(200, json={"title": "Money Trees", "preview": "https://cdn/p.mp3", "link": "https://deezer/t/D1",
                                         "artist": {"name": "Kendrick Lamar"}, "album": {"cover_big": "https://cdn/cover.jpg"}})
    if url.startswith("https://api.deezer.com/search"):
        if "artist:" in request.url.params["q"]:     # like real Deezer for some albums: the fielded query finds nothing
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [   # wrong artist first: must be skipped
            {"title": "Silver Soul", "artist": {"name": "Someone Else"}, "preview": "https://cdn/wrong.mp3"},
            {"title": "Silver Soul (Remastered)", "artist": {"name": "Beach House"}, "preview": "https://cdn/right.mp3",
             "link": "https://deezer/t/2", "album": {}}]})
    if url == "https://coverartarchive.org/release-group/RG1/front-250" and ARCHIVE_UP:
        return httpx.Response(200, content=_png())
    if url == "https://cdn/cover.jpg":
        return httpx.Response(200, content=_png())
    if url.startswith("https://api.genius.com/search"):
        return httpx.Response(200, json={"response": {"hits": [
            {"type": "song", "result": {"id": 9, "title": "Money Trees", "primary_artist": {"name": "Kendrick Lamar"}}}]}})
    if url.startswith("https://api.genius.com/songs/9"):
        return httpx.Response(200, json={"response": {"song": {
            "url": "https://genius.com/money-trees", "description": {"plain": "A song about dreams."},
            "description_annotation": {"annotations": [{"verified": False}]}}}})
    if url.startswith("https://api.genius.com/referents"):
        return httpx.Response(200, json={"response": {"referents": [
            {"fragment": "A LYRIC LINE", "classification": "accepted", "annotations": [
                {"body": {"plain": "Popular note"}, "votes_total": 40, "state": "accepted", "verified": False, "url": "u1"},
                {"body": {"plain": "Too few votes"}, "votes_total": 1, "state": "accepted", "verified": False, "url": "u2"}]},
            {"fragment": "ANOTHER LINE", "classification": "verified", "annotations": [
                {"body": {"plain": "The artist explains"}, "votes_total": 2, "state": "accepted", "verified": True, "url": "u3"}]}]}})
    return httpx.Response(404, json={"error": url})


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.delenv("GENIUS_ACCESS_TOKEN", raising=False)
    (tmp_path / "catalog.json").write_text(json.dumps({"artists": [
        {"id": "kendrick-lamar", "name": "Kendrick Lamar", "aliases": ["K.Dot"], "mbid": "A1"},
        {"id": "nobody", "name": "Not Ingested"}]}), encoding="utf-8")
    settings = Settings(project_root=tmp_path, catalog_path=tmp_path / "catalog.json", assets_dir=tmp_path / "assets",
                        palettes_dir=ROOT / "palettes", cache_dir=tmp_path / "art-cache")
    conn = connect(settings.db_path)
    rel = upsert_source(conn, "musicbrainz", "https://musicbrainz.org/release/R1", "CC0")
    rec = upsert_source(conn, "musicbrainz", "https://musicbrainz.org/recording/S1", "CC0")
    upsert_entity(conn, "person:A1", "person", "Kendrick Lamar", mbid="A1")
    upsert_entity(conn, "person:P1", "person", "Sounwave", mbid="P1")
    upsert_entity(conn, "album:RG1", "album", "good kid, m.A.A.d city", extra={"year": "2012"})
    upsert_entity(conn, "song:S1", "song", "Money Trees", extra={"position": 5, "deezer": "D1"})
    upsert_entity(conn, "song:X1", "song", "Silver Soul", is_external=True)
    upsert_entity(conn, "person:B1", "person", "Beach House")
    add_fact(conn, "album:RG1", "by", "person:A1", rel)
    add_fact(conn, "song:S1", "on_album", "album:RG1", rel)
    add_fact(conn, "song:S1", "by", "person:A1", rec)
    add_fact(conn, "song:S1", "produced_by", "person:P1", rec)
    add_fact(conn, "song:S1", "samples", "song:X1", rec)
    add_fact(conn, "song:X1", "by", "person:B1", rec)
    conn.commit()
    conn.close()
    from linernotes.api.main import create_app
    client = TestClient(create_app(settings, http=httpx.Client(transport=httpx.MockTransport(fake_network))))
    client.settings = settings
    return client


def test_search_finds_typos_and_aliases(client):
    assert client.get("/api/search", params={"q": "kendrik"}).json()[0]["id"] == "kendrick-lamar"
    assert client.get("/api/search", params={"q": "kdot"}).json()[0]["matched"] == "K.Dot"


def test_graph_and_unknowns(client):
    g = client.get("/api/artists/kendrick-lamar/graph").json()
    assert {n["id"] for n in g["nodes"]} == {"album:RG1", "song:S1", "person:P1", "song:X1"}
    assert next(n for n in g["nodes"] if n["id"] == "song:S1")["preview"] is True
    assert client.get("/api/artists/nobody/graph").status_code == 404        # in catalog, not ingested
    assert client.get("/api/artists/ghost/graph").status_code == 404
    assert client.get("/api/songs/song:ghost").status_code == 404


def test_song_card_cites_every_credit(client):
    s = client.get("/api/songs/song:S1").json()
    assert s["albums"][0]["title"] == "good kid, m.A.A.d city" and s["position"] == 5
    assert [c["name"] for c in s["credits"]["produced_by"]] == ["Sounwave"]
    assert [c["name"] for c in s["credits"]["samples"]] == ["Silver Soul"]
    for items in s["credits"].values():
        for c in items:
            assert c["sources"] and all(str(sid) in {str(k) for k in s["sources"]} for sid in c["sources"])
    # the sampled record sees it from the other side
    assert [c["name"] for c in client.get("/api/songs/song:X1").json()["credits"]["sampled_by"]] == ["Money Trees"]


def test_preview_exact_then_strict_search(client):
    assert client.get("/api/songs/song:S1/preview").json()["match"] == "exact"
    found = client.get("/api/songs/song:X1/preview").json()
    assert found["preview_url"] == "https://cdn/right.mp3" and found["match"] == "search"


def test_art_is_a_two_colour_png(client):
    r = client.get("/api/songs/song:S1/art.png", params={"w": 32})
    img = Image.open(io.BytesIO(r.content))
    assert r.status_code == 200 and img.size == (32, 32) and len(img.getcolors()) <= 2


def test_album_covers_come_from_the_archive_once(client, tmp_path):
    CALLS.clear()
    assert client.get("/api/songs/song:S1/art.png", params={"w": 40}).status_code == 200
    assert client.get("/api/songs/song:S1/art.png", params={"w": 41}).status_code == 200
    assert CALLS == ["https://coverartarchive.org/release-group/RG1/front-250"]      # then from disk; Deezer never asked


def test_deezer_covers_are_a_fallback_and_never_kept(client, tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "ARCHIVE_UP", [])
    assert client.get("/api/songs/song:S1/art.png", params={"w": 40}).status_code == 200
    assert "https://cdn/cover.jpg" in CALLS and not list(tmp_path.rglob("*.bin"))


def test_publish_writes_the_site_without_genius_or_deezer_content(client, tmp_path, monkeypatch):
    from linernotes.publish import publish
    monkeypatch.setenv("GENIUS_ACCESS_TOKEN", "t")
    out, http = tmp_path / "site", httpx.Client(transport=httpx.MockTransport(fake_network))
    CALLS.clear()
    publish(client.settings, http, out)
    data = json.loads((out / "kendrick-lamar.json").read_text(encoding="utf-8"))
    assert {n["id"]: n["deezer"] for n in data["graph"]["nodes"] if n["kind"] == "song"} == {"song:S1": "D1", "song:X1": "2"}
    assert data["songs"]["song:S1"]["credits"]["produced_by"][0]["name"] == "Sounwave"
    assert [a["id"] for a in json.loads((out / "artists.json").read_text(encoding="utf-8"))] == ["kendrick-lamar"]
    assert (out / "covers" / "RG1.png").is_file() and "https://cdn/cover.jpg" not in CALLS
    assert not any("genius" in u for u in CALLS) and "https://cdn/" not in json.dumps(data)
    CALLS.clear()
    publish(client.settings, http, out)
    assert CALLS == []                                            # a second run asks nobody anything


def test_about_without_token_says_so(client):
    assert client.get("/api/songs/song:S1/about").json() == {"status": "no_token"}


def test_about_is_verbatim_verified_first_and_never_shows_lyrics(client, monkeypatch):
    monkeypatch.setenv("GENIUS_ACCESS_TOKEN", "t")
    a = client.get("/api/songs/song:S1/about").json()
    assert a["status"] == "ok" and a["about"]["text"] == "A song about dreams."
    assert [x["text"] for x in a["annotations"]] == ["The artist explains", "Popular note"]   # 1-vote note dropped
    assert "LYRIC" not in json.dumps(a) and "LINE" not in json.dumps(a)


@pytest.mark.parametrize("url, expected", [
    ("https://www.deezer.com/track/723393412", "723393412"),
    ("https://www.deezer.com/en/track/42", "42"),
    ("https://www.deezer.com/album/42", None),
])
def test_deezer_track_id(url, expected):
    assert deezer_track_id([{"target-type": "url", "url": {"resource": url}}]) == expected


def test_title_matching_ignores_brackets_only():
    assert deezer.same_title("Money Trees (feat. Jay Rock)", "Money Trees")
    assert not deezer.same_title("Money Trees Remix", "Money Trees")
    assert genius.pick([{"type": "song", "result": {"title": "Alright", "primary_artist": {"name": "Someone"}}}],
                       "Alright", ["Kendrick Lamar"]) is None


def _deezer_calls() -> list[str]:
    return [u for u in CALLS if "api.deezer.com" in u]


def test_previews_go_stale_but_covers_dont(client, tmp_path):
    client.get("/api/songs/song:S1/preview")
    old = time.time() - deezer.PREVIEW_TTL - 60                  # Deezer's signed links are dead by now
    for f in tmp_path.rglob("deezer/*.json"):
        os.utime(f, (old, old))
    CALLS.clear()
    assert client.get("/api/songs/song:S1/art.png", params={"w": 48}).status_code == 200
    assert _deezer_calls() == []                                  # a cover: any cached answer will do
    client.get("/api/songs/song:S1/preview")
    assert _deezer_calls()                                        # a link to play: asked for again
    CALLS.clear()
    client.get("/api/songs/song:S1/preview", params={"fresh": 1})
    assert _deezer_calls()                                        # the page's retry skips the cache


def test_a_missing_cover_is_asked_for_once(client):
    CALLS.clear()
    assert client.get("/api/songs/song:X1/art.png").status_code == 404   # Deezer has the song, no cover
    asked = len(CALLS)
    assert client.get("/api/songs/song:X1/art.png").status_code == 404
    assert len(CALLS) == asked


def test_deezer_match_needs_the_whole_artist_name():
    hit = lambda name: [{"title": "Runaway", "artist": {"name": name}, "preview": "p"}]  # noqa: E731
    assert deezer.pick(hit("Yeah Yeah Yeahs"), "Runaway", ["Ye"]) is None
    assert deezer.pick(hit("Drake Bell"), "Runaway", ["Drake"]) is None
    assert deezer.pick(hit("Kanye West"), "Runaway", ["Kanye West", "Ye"])


def test_genius_finds_an_artist_by_our_catalog_name(client, tmp_path, monkeypatch):
    monkeypatch.setenv("GENIUS_ACCESS_TOKEN", "t")
    conn = connect(next(tmp_path.rglob("linernotes.db")))         # MusicBrainz calls them something else
    conn.execute("UPDATE entities SET name = 'K-Dot Now' WHERE id = 'person:A1'")
    conn.commit()
    conn.close()
    assert client.get("/api/songs/song:S1/about").json()["status"] == "ok"


@pytest.mark.parametrize("text, strict, quoted", [
    ("He opens with one two three four five and goes on.", False, True),       # a run of a known line, no quote marks
    ("The phrase “two three four” comes back.", False, True),                   # a short quote of a known line
    ("The hook, “words nobody ever annotated here”, repeats.", False, True),    # unknown line, but talking about lyrics
    ("“first unknown / second unknown”", False, True),                          # laid out as verse
    ("In 2017 they told Vibe: “we made this in a single night”.", False, False),  # an interview: fine in a description
    ("In 2017 they told Vibe: “we made this in a single night”.", True, True),  # too risky in an annotation
    ("It samples “Silver Soul” by Beach House.", True, False),                  # a title is not a lyric
])
def test_lyric_quotes_are_recognised(text, strict, quoted):
    assert genius.quotes_lyrics(text, ["One two three four five six"], strict=strict) is quoted


def test_description_drops_only_the_sentence_that_quotes():
    known = ["One two three four five six"]
    text = "Made in 2017.\n\nIt goes one two three four five.\n\nA hit."
    assert genius.without_lyrics(text, known) == "Made in 2017.\n\nA hit."
    text = "Made in 2017. It goes one two three four five. He also says “two three four.” It was a hit."
    assert genius.without_lyrics(text, known) == "Made in 2017. […] It was a hit."
    # a quote holding two sentences goes whole, and so does one whose “hook” is in the sentence before
    text = "The hook repeats. It is “Words nobody annotated. Not even here.” It was a hit."
    assert genius.without_lyrics(text, known) == "The hook repeats. […] It was a hit."
    assert genius.without_lyrics("The hook:\n“two three four”\nSome other sung words", known) == ""       # verse
    assert genius.without_lyrics("It goes one two three. Four five six it ends.", known) == ""              # a line across two sentences
    assert genius.without_lyrics("It says red blue green gold twice.", ["Red blue green gold\nsomething else here"]) == ""


def test_parallel_cache_writes_dont_collide(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from linernotes.ingest.webcache import _write
    file = tmp_path / "x.bin"
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(lambda i: _write(file, bytes([i % 256]) * 5000), range(300)))
    assert len(set(file.read_bytes())) == 1 and file.stat().st_size == 5000    # one whole write, not a mix
    assert not list(tmp_path.glob("*.tmp"))
