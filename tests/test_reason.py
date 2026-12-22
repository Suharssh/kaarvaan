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
