"""Reasoning: facts -> graph. Every edge is sourced, albums are hubs, output is deterministic."""

from __future__ import annotations

import json

import pytest

from linernotes.reason.edges import build_graph, find_person
from linernotes.store.db import add_fact, connect, upsert_entity, upsert_source


@pytest.fixture
def conn():
    c = connect(":memory:")
    src = upsert_source(c, "musicbrainz", "https://musicbrainz.org/release/R1", "CC0")
    rec = upsert_source(c, "musicbrainz", "https://musicbrainz.org/recording/S1", "CC0")
    upsert_entity(c, "person:K", "person", "Kendrick Lamar")
    upsert_entity(c, "person:J", "person", "Jay Rock")
    upsert_entity(c, "person:D", "person", "DJ Dahi")
    upsert_entity(c, "album:G", "album", "good kid, m.A.A.d city")
    for i, (sid, title) in enumerate([("S1", "Money Trees"), ("S2", "Poetic Justice"), ("S3", "m.A.A.d city")], 1):
        upsert_entity(c, f"song:{sid}", "song", title, extra={"position": i})
        add_fact(c, f"song:{sid}", "on_album", "album:G", src)
        add_fact(c, f"song:{sid}", "by", "person:K", rec)
    upsert_entity(c, "song:X", "song", "Silver Soul", is_external=True)
    upsert_entity(c, "song:Y", "song", "Black Friday", is_external=True)
    add_fact(c, "album:G", "by", "person:K", src)
    add_fact(c, "song:S1", "featuring", "person:J", rec)
    add_fact(c, "song:S1", "produced_by", "person:D", rec)
    add_fact(c, "song:S1", "produced_by", "person:K", rec)      # the artist: no self-hub
    add_fact(c, "song:S1", "samples", "song:X", rec)
    add_fact(c, "song:Y", "samples", "song:S1", rec)           # sampled BY someone else
    return c


def test_find_person(conn):
    assert find_person(conn, "Kendrick Lamar") == "person:K"
    assert find_person(conn, "Jay Rock") is None               # no albums of his own ingested


def test_every_edge_has_a_reason_and_facts(conn):
    graph = build_graph(conn, "person:K")
    assert graph["edges"]
    for e in graph["edges"]:
        assert e["reason"] and e["fact_ids"] and e["sources"], e


def test_albums_are_hubs_not_song_to_song_links(conn):
    edges = build_graph(conn, "person:K")["edges"]
    album_edges = [e for e in edges if e["type"] == "on_album"]
    assert len(album_edges) == 3
    assert all(e["source"].startswith("song:") and e["target"] == "album:G" for e in album_edges)
    song_to_song = {e["type"] for e in edges if e["source"].startswith("song:") and e["target"].startswith("song:")}
    assert song_to_song == {"samples"}


def test_graph_content(conn):
    graph = build_graph(conn, "person:K")
    kinds = {(e["source"], e["type"], e["target"]) for e in graph["edges"]}
    assert ("song:S1", "featuring", "person:J") in kinds
    assert ("song:S1", "produced_by", "person:D") in kinds
    assert ("song:S1", "samples", "song:X") in kinds
    assert ("song:Y", "samples", "song:S1") in kinds
    assert not any(e["target"] == "person:K" for e in graph["edges"])     # artist is the portrait
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes["song:S1"]["degree"] == 5 and nodes["song:S1"]["album"] == "good kid, m.A.A.d city"
    assert nodes["song:X"]["external"] is True
    reasons = {e["reason"] for e in graph["edges"]}
    assert "Track 1 on good kid, m.A.A.d city" in reasons
    assert "Money Trees samples Silver Soul" in reasons


def test_deterministic(conn):
    first = json.dumps(build_graph(conn, "person:K"))
    assert json.dumps(build_graph(conn, "person:K")) == first
    ids = [n["id"] for n in build_graph(conn, "person:K")["nodes"]]
    assert ids == sorted(ids)


def test_album_links_go_from_samples_to_musicians_and_keep_eps_apart():
    c = connect(":memory:")
    src = upsert_source(c, "musicbrainz", "https://musicbrainz.org/recording/S1", "CC0")
    for pid, name in {"K": "The Artist", "G": "Gail", "R": "Rick", "J": "James Brown"}.items():
        upsert_entity(c, f"person:{pid}", "person", name)
    for a in "ABCDE":
        upsert_entity(c, f"album:{a}", "album", a, extra={"tracks": [f"song:{a}1"], "ep": a in "DE"})
        upsert_entity(c, f"song:{a}1", "song", f"{a}-song")
        add_fact(c, f"album:{a}", "by", "person:K", src)
        add_fact(c, f"song:{a}1", "on_album", f"album:{a}", src)
        add_fact(c, f"song:{a}1", "produced_by", "person:R", src)          # on everything, EPs too
        add_fact(c, f"song:{a}1", "plays piano", "person:K", src)          # the artist ties nothing together
    for x in ("X", "Y"):
        upsert_entity(c, f"song:{x}", "song", f"{x}-break", is_external=True)
        add_fact(c, f"song:{x}", "by", "person:J", src)
    add_fact(c, "song:A1", "samples", "song:X", src)
    add_fact(c, "song:B1", "samples", "song:Y", src)                       # another record, the same artist
    add_fact(c, "song:C1", "samples", "song:A1", src)
    for a in "BC":
        add_fact(c, f"song:{a}1", "plays bass", "person:G", src)
    links = {(e["source"][-1] + e["target"][-1]): e for e in build_graph(c, "person:K")["album_links"]}
    assert set(links) == {"AB", "AC", "BC", "DE"}                          # nothing between an album and an EP
    assert links["AC"]["kind"] == "sample" and links["AC"]["reasons"][0] == "“C-song” samples “A-song”"
    assert links["AB"]["reasons"][0] == "both sample James Brown: “X-break” and “Y-break”"
    assert links["BC"]["kind"] == "people" and links["BC"]["reasons"] == ["Gail plays bass only on these two", "Rick produces on both"]


def test_a_song_on_two_releases_is_numbered_on_each(conn):
    src = 1
    upsert_entity(conn, "album:G", "album", "good kid, m.A.A.d city", extra={"tracks": ["song:S1", "song:S2", "song:S3"]})
    upsert_entity(conn, "album:E", "album", "An EP", extra={"tracks": ["song:S3"], "ep": True})
    add_fact(conn, "album:E", "by", "person:K", src)
    add_fact(conn, "song:S3", "on_album", "album:E", src)
    graph = build_graph(conn, "person:K")
    assert {e["target"]: e["position"] for e in graph["edges"] if e["source"] == "song:S3" and e["type"] == "on_album"} == {"album:G": 3, "album:E": 1}
    assert next(n for n in graph["nodes"] if n["id"] == "song:S3")["position"] == 3
