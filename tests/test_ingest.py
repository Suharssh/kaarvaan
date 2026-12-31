"""Ingest: MusicBrainz client (cache, rate limit, retries), the pure rules, and idempotent storage."""

from __future__ import annotations

import httpx
import pytest

from linernotes.ingest.musicbrainz import (MAX_TRIES, MusicBrainz, cache_key, ingest_artist, pick_artist, parts_played, pick_release,
                                         split_credits)
from linernotes.store.db import connect

A = lambda id, name: {"id": id, "name": name}  # noqa: E731

FAKE = {
    "/ws/2/artist": {"artists": [A("A1", "Kendrick Lamar")]},
    "/ws/2/release-group": {"release-group-count": 2, "release-groups": [
        {"id": "RG1", "title": "good kid, m.A.A.d city", "primary-type": "Album",
         "secondary-types": [], "first-release-date": "2012-10-22"},
        {"id": "RG2", "title": "Live at Somewhere", "primary-type": "Album", "secondary-types": ["Live"]},
    ]},
    "/ws/2/release": {"release-count": 2, "releases": [
        {"id": "R2", "status": "Official", "date": "2012-10-22"},
        {"id": "R1", "status": "Bootleg", "date": "2012-01-01"},
    ]},
    "/ws/2/release/R2": {"media": [{"tracks": [{"recording": {"id": "S1", "title": "Money Trees"}},
                                              # its music video: skipped, or the song shows twice
                                              {"recording": {"id": "V1", "title": "Money Trees", "video": True}}]}]},
    "/ws/2/recording/S1": {
        "artist-credit": [{"artist": A("A1", "Kendrick Lamar"), "joinphrase": " feat. "},
                          {"artist": A("A2", "Jay Rock"), "joinphrase": ""}],
        "relations": [
            {"type": "producer", "target-type": "artist", "direction": "backward", "artist": A("P1", "DJ Dahi")},
            {"type": "samples material", "target-type": "recording", "direction": "forward",
             "recording": {"id": "X1", "title": "Silver Soul", "artist-credit": [{"artist": A("B1", "Beach House"), "joinphrase": ""}]}},
            {"type": "mix", "target-type": "artist", "direction": "backward", "artist": A("P2", "Someone")},
        ],
    },
}


class FakeMB:
    """Serves FAKE through httpx.MockTransport; records requests and sleeps; time stands still."""

    def __init__(self, tmp_path, responses=None):
        self.hits: list[str] = []
        self.sleeps: list[float] = []
        self.responses = dict(FAKE)
        self.queue = responses or {}   # path -> list of status codes to return first

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.hits.append(path)
        if self.queue.get(path):
            return httpx.Response(self.queue[path].pop(0))
        if path not in self.responses:
            return httpx.Response(404)
        return httpx.Response(200, json=self.responses[path])

    def client(self, tmp_path) -> MusicBrainz:
        return MusicBrainz(tmp_path / "cache", transport=httpx.MockTransport(self.handler),
                           sleep=self.sleeps.append, clock=lambda: 0.0)


def test_cache_key_ignores_param_order_and_changes_with_params():
    assert cache_key("artist", {"a": 1, "b": 2}) == cache_key("artist", {"b": 2, "a": 1})
    assert cache_key("artist", {"a": 1}) != cache_key("artist", {"a": 2})
    assert cache_key("artist", {"a": 1}) != cache_key("release", {"a": 1})


def test_get_is_cached_on_disk(tmp_path):
    fake = FakeMB(tmp_path)
    fake.client(tmp_path).search_artist("Kendrick")
    # a brand-new client (= next run) reads the cache file, no request
    again = fake.client(tmp_path)
    assert again.search_artist("Kendrick") == FAKE["/ws/2/artist"]["artists"]
    assert len(fake.hits) == 1 and again.cache_hits == 1


def test_get_waits_between_requests(tmp_path):
    fake = FakeMB(tmp_path)
    mb = fake.client(tmp_path)
    mb.search_artist("a")
    mb.search_artist("b")
    assert fake.sleeps == [pytest.approx(1.1)]


def test_get_retries_on_503_then_succeeds(tmp_path):
    fake = FakeMB(tmp_path, {"/ws/2/artist": [503, 503]})
    assert fake.client(tmp_path).search_artist("a")[0]["id"] == "A1"
    assert len(fake.hits) == 3
    assert 2 in fake.sleeps and 4 in fake.sleeps


def test_get_gives_up_after_max_tries(tmp_path):
    fake = FakeMB(tmp_path, {"/ws/2/artist": [503] * MAX_TRIES})
    with pytest.raises(httpx.HTTPStatusError):
        fake.client(tmp_path).search_artist("a")
    assert len(fake.hits) == MAX_TRIES
    assert max(fake.sleeps) <= 30


def test_pick_release_earliest_official_then_mbid():
    releases = [
        {"id": "b", "status": "Official", "date": "2012-10-22"},
        {"id": "a", "status": "Official", "date": "2012-10-22"},
        {"id": "c", "status": "Official"},                          # no date: sorts last
        {"id": "d", "status": "Promotion", "date": "2012-01-01"},   # earlier, but not official
    ]
    assert pick_release(releases)["id"] == "a"
    assert pick_release([{"id": "x", "status": "Bootleg"}]) is None   # bootleg-only album: skipped
    assert pick_release([]) is None
    promo = [{"id": "p", "status": "Promotion"}, {"id": "b", "status": "Bootleg"}]
    assert pick_release(promo) is None and pick_release(promo, by_hand=True)["id"] == "p"
    assert pick_release(promo[1:], by_hand=True) is None


@pytest.mark.parametrize(("credit", "main", "featured"), [
    ([("Kendrick Lamar", " feat. "), ("Jay Rock", "")], ["Kendrick Lamar"], ["Jay Rock"]),
    ([("A", " ft. "), ("B", " & "), ("C", "")], ["A"], ["B", "C"]),
    ([("A", " Featuring "), ("B", "")], ["A"], ["B"]),
    ([("A", " & "), ("B", "")], ["A", "B"], []),
    ([("Feather", "")], ["Feather"], []),          # "feat" inside a name is not a join phrase
])
def test_split_credits(credit, main, featured):
    ac = [{"artist": A(n, n), "joinphrase": j} for n, j in credit]
    got_main, got_feat = split_credits(ac)
    assert [a["name"] for a in got_main] == main
    assert [a["name"] for a in got_feat] == featured


def _dump(conn):
    return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ("sources", "entities", "facts")}


def test_ingest_stores_sourced_facts_and_is_idempotent(tmp_path):
    fake = FakeMB(tmp_path)
    conn = connect(tmp_path / "db.sqlite")

    summary = ingest_artist(fake.client(tmp_path), conn, A("A1", "Kendrick Lamar"))
    assert summary["albums"] == ["good kid, m.A.A.d city"]        # live album skipped
    assert summary["unmapped"] == {"artist:mix": 1}                # reported, not silently dropped
    facts = set(conn.execute("SELECT subject, relation, object FROM facts"))
    assert facts == {
        ("album:RG1", "by", "person:A1"),
        ("song:S1", "on_album", "album:RG1"),
        ("song:S1", "by", "person:A1"),
        ("song:S1", "featuring", "person:A2"),
        ("song:S1", "produced_by", "person:P1"),
        ("song:S1", "samples", "song:X1"),
        ("song:X1", "by", "person:B1"),                            # so its cover and preview can be found
    }
    assert conn.execute("SELECT is_external FROM entities WHERE id = 'song:X1'").fetchone() == (1,)
    assert conn.execute("SELECT is_external FROM entities WHERE id = 'song:S1'").fetchone() == (0,)

    before = _dump(conn)
    again = ingest_artist(fake.client(tmp_path), conn, A("A1", "Kendrick Lamar"))
    assert _dump(conn) == before
    assert again["requests"] == 0


def test_external_song_becomes_internal_when_its_artist_is_ingested(tmp_path):
    from linernotes.store.db import upsert_entity
    conn = connect(":memory:")
    upsert_entity(conn, "song:X", "song", "Silver Soul", is_external=False, extra={"position": 3})
    upsert_entity(conn, "song:X", "song", "Silver Soul", is_external=True)      # later seen as a sample
    assert conn.execute("SELECT is_external, extra FROM entities").fetchone() == (0, '{"position":3}')


def test_pick_artist_prefers_a_name_or_alias_match_over_the_top_score():
    results = [
        {"id": "x", "name": "Drake Bell", "score": 100},
        {"id": "t", "name": "Tyler, The Creator", "score": 98},
        {"id": "p", "name": "2Pac", "aliases": [{"name": "Tupac Shakur"}], "score": 90},
    ]
    assert pick_artist(results, ["Tyler, the Creator"])["id"] == "t"     # case/punctuation differ
    assert pick_artist(results, ["Tupac", "Tupac Shakur"])["id"] == "p"   # via an alias
    assert pick_artist(results, ["Nobody"])["id"] == "x"                  # no match: top result
    assert pick_artist([], ["Anyone"]) is None


def test_a_broken_recording_does_not_lose_the_artist(tmp_path):
    fake = FakeMB(tmp_path, {"/ws/2/recording/S1": [500] * MAX_TRIES})
    conn = connect(":memory:")
    summary = ingest_artist(fake.client(tmp_path), conn, A("A1", "Kendrick Lamar"))
    assert summary["incomplete"] == ["Money Trees"]
    facts = set(conn.execute("SELECT subject, relation, object FROM facts"))
    assert ("song:S1", "on_album", "album:RG1") in facts          # album link kept
    assert not any(r == "produced_by" for _, r, _ in facts)       # credits come on the next run
    # next run: MusicBrainz is fine again and the gap fills in
    again = ingest_artist(fake.client(tmp_path), conn, A("A1", "Kendrick Lamar"))
    assert again["incomplete"] == []
    assert ("song:S1", "produced_by", "person:P1") in set(conn.execute("SELECT subject, relation, object FROM facts"))


def test_excluded_album_is_skipped(tmp_path):
    conn = connect(":memory:")
    summary = ingest_artist(FakeMB(tmp_path).client(tmp_path), conn, A("A1", "Kendrick Lamar"), exclude=("RG1",))
    assert summary["albums"] == [] and summary["songs"] == 0
    assert conn.execute("SELECT COUNT(*) FROM entities WHERE kind = 'album'").fetchone() == (0,)


def test_included_album_is_taken_whatever_its_type(tmp_path):
    fake = FakeMB(tmp_path)
    groups = [{"id": "RG9", "title": "Loose Songs", "primary-type": "Album", "secondary-types": ["Compilation"]}]
    fake.responses["/ws/2/release-group"] = {"release-group-count": 1, "release-groups": groups}
    mb = fake.client(tmp_path)
    assert ingest_artist(mb, connect(":memory:"), A("A1", "Kendrick Lamar"))["albums"] == []
    assert ingest_artist(mb, connect(":memory:"), A("A1", "Kendrick Lamar"), include=("RG9",))["albums"] == ["Loose Songs"]


def test_parts_played():
    assert parts_played("instrument", ["additional", "bass guitar", "piano"]) == ["plays bass guitar", "plays piano"]
    assert parts_played("vocal", ["background vocals", "additional"]) == ["sings backing vocals"]
    assert parts_played("vocal", ["lead vocals"]) == [] and parts_played("mix", ["assistant"]) == []
    assert parts_played("instrument arranger", ["strings"]) == ["arranges strings"]
