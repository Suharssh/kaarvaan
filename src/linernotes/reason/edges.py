"""Facts -> graph. Each rule reads facts and emits typed, weighted edges that keep their sources.

Albums and people are hub nodes: song -> album, song -> producer. Song <-> song edges are only
for direct relationships (samples now, shared themes in phase 5). That keeps an album from
becoming a hairball of every-track-to-every-track lines.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass

# edge type -> weight (0..1). Start values from the plan; tune by looking at the layout.
WEIGHTS = {"on_album": 1.0, "samples": 0.9, "produced_by": 0.6, "featuring": 0.6}


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    type: str
    weight: float
    reason: str                 # human sentence shown on hover
    fact_ids: tuple[int, ...]   # the facts that justify this edge
    sources: tuple[int, ...]    # where those facts came from (sources table)


def find_person(conn: sqlite3.Connection, name: str) -> str | None:
    """The ingested artist with this exact name (someone with albums), or None."""
    row = conn.execute(
        "SELECT e.id FROM entities e JOIN facts f ON f.object = e.id AND f.relation = 'by'"
        " WHERE e.kind = 'person' AND e.name = ? AND f.subject LIKE 'album:%' LIMIT 1", (name,)
    ).fetchone()
    return row[0] if row else None


def build_graph(conn: sqlite3.Connection, person_id: str) -> dict:
    """All of one artist's album songs, their album/producer/featured hubs, and samples in or out.

    Same database -> same JSON: nodes sorted by id, edges by (source, target, type).
    """
    # ponytail: loads every fact into memory; fine for a few artists, use SQL filters past ~1M facts
    entities = {row[0]: row[1:] for row in conn.execute("SELECT id, kind, name, is_external, extra FROM entities")}
    facts = conn.execute("SELECT id, subject, relation, object, source_id FROM facts ORDER BY id").fetchall()

    albums = {s for _, s, r, o, _ in facts if r == "by" and o == person_id and s.startswith("album:")}
    album_of: dict[str, str] = {}                            # song -> album; a song on two albums keeps
    for _, s, r, o, _ in facts:                              # the first ingested (= earliest) one
        if r == "on_album" and o in albums:
            album_of.setdefault(s, o)
    songs = set(album_of)

    grouped: dict[tuple[str, str, str], tuple[list[int], set[int]]] = {}
    for fact_id, s, relation, o, source_id in facts:
        if relation == "on_album":
            keep = s in songs and o in albums
        elif relation == "samples":
            keep = s in songs or o in songs                    # what they sampled, and who sampled them
        elif relation in WEIGHTS:
            keep = s in songs and o != person_id               # the artist is the portrait, not a hub
        else:
            keep = False
        if keep:
            ids, srcs = grouped.setdefault((s, o, relation), ([], set()))
            ids.append(fact_id)
            srcs.add(source_id)

    name = lambda id: entities[id][1]  # noqa: E731
    edges = [
        Edge(s, o, relation, WEIGHTS[relation], _reason(relation, s, o, name, entities),
             tuple(ids), tuple(sorted(srcs)))
        for (s, o, relation), (ids, srcs) in sorted(grouped.items())
    ]

    degree = Counter()
    for e in edges:
        degree[e.source] += 1
        degree[e.target] += 1
    nodes = []
    for node_id in sorted(degree):
        kind, label, external, extra = entities[node_id]
        extra = json.loads(extra or "{}")
        node = {"id": node_id, "kind": kind, "label": label, "degree": degree[node_id]}
        if node_id in album_of:
            node["album"] = name(album_of[node_id])
            node["album_id"] = album_of[node_id]
            node["position"] = extra.get("position")
        if extra.get("deezer"):
            node["preview"] = True                         # Deezer has a 30 s clip for it
        if kind == "album" and extra.get("year"):
            node["year"] = extra["year"]
        if external:
            node["external"] = True
        nodes.append(node)

    return {
        "artist": {"id": person_id, "name": name(person_id)},
        "nodes": nodes,
        "edges": [e.__dict__ | {"fact_ids": list(e.fact_ids), "sources": list(e.sources)} for e in edges],
    }


def _reason(relation: str, s: str, o: str, name, entities) -> str:
    if relation == "on_album":
        position = json.loads(entities[s][3] or "{}").get("position")
        return f"Track {position} on {name(o)}" if position else f"On {name(o)}"
    if relation == "produced_by":
        return f"{name(s)} was produced by {name(o)}"
    if relation == "featuring":
        return f"{name(s)} features {name(o)}"
    return f"{name(s)} samples {name(o)}"
