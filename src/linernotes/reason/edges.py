"""Facts -> graph. Each rule reads facts and emits typed, weighted edges that keep their sources.

Albums and people are hub nodes: song -> album, song -> producer. Song <-> song edges are only
for direct relationships (samples now, shared themes in phase 5). That keeps an album from
becoming a hairball of every-track-to-every-track lines.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from math import log2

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
    place = {(s, a): i for a in albums                       # (song, album) -> its track number there
             for i, s in enumerate(json.loads(entities[a][3] or "{}").get("tracks", []), 1)}
    number = lambda s, a: place.get((s, a)) or json.loads(entities[s][3] or "{}").get("position")  # noqa: E731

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
        Edge(s, o, relation, WEIGHTS[relation], _reason(relation, s, o, name, number),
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
            node["position"] = number(node_id, album_of[node_id])
        if extra.get("deezer"):
            node["preview"] = True                         # Deezer has a 30 s clip for it
        if kind == "album" and extra.get("year"):
            node["year"] = extra["year"]
        if kind == "album" and extra.get("ep"):
            node["ep"] = True
        if external:
            node["external"] = True
        nodes.append(node)

    return {
        "artist": {"id": person_id, "name": name(person_id)},
        "nodes": nodes,
        "edges": [e.__dict__ | {"fact_ids": list(e.fact_ids), "sources": list(e.sources)}
                  | ({"position": number(e.source, e.target)} if e.type == "on_album" else {}) for e in edges],
        "album_links": album_links(entities, facts, person_id, albums),
    }


def album_links(entities: dict, facts: list, person_id: str, albums: set[str], *, keep: int = 3) -> list[dict]:
    """What ties two of an artist's releases together, strongest first, as sentences the credits back up.

    From deep to plain: one samples the other; both sample the same record or the same artist; the same
    musician plays the same part; the same producer or guest. The rarer it is across the artist's releases, the
    more it says: a string player on two albums beats a producer on all of them. Each release keeps its `keep`
    strongest links. Albums and EPs are two separate maps, so nothing links one to the other.
    """
    name = lambda id: entities[id][1]  # noqa: E731
    is_ep = lambda a: bool(json.loads(entities[a][3] or "{}").get("ep"))  # noqa: E731
    on = defaultdict(set)                                    # song -> the releases it is on
    makers = defaultdict(list)                               # song -> who it is by
    for _, s, r, o, _ in facts:
        if r == "on_album" and o in albums:
            on[s].add(o)
        elif r == "by" and o not in makers[s]:
            makers[s].append(o)

    found = defaultdict(dict)                                # (release, release) -> {sentence: (score, kind)}

    def say(a: str, b: str, score: float, kind: str, sentence: str) -> None:
        if a != b and is_ep(a) == is_ep(b):
            pair = found[min(a, b), max(a, b)]
            if score > pair.get(sentence, (0,))[0]:
                pair[sentence] = (score, kind)

    rare = lambda releases: 1 / log2(max(len(releases), 2))  # noqa: E731

    titles = defaultdict(set)                                # release -> its song titles
    for song, where in on.items():
        for a in where:
            titles[a].add(name(song))

    def two(where: dict[str, set[str]], a: str, b: str) -> tuple[str, str] | None:
        """One title from each release, leaving out songs they share: a hits disc has its own copy of the old
        songs, and that alone doesn't mean the two were made alike."""
        x, y = where[a] - titles[b], where[b] - titles[a]
        return (min(x), min(y)) if x and y else None

    sampled_on = defaultdict(lambda: defaultdict(set))       # outside record -> release -> titles that sample it
    sampler_of = defaultdict(lambda: defaultdict(set))       # outside song -> release -> titles it samples
    parts = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))      # person -> what they do -> release -> titles
    for _, s, r, o, _ in facts:
        if r == "samples":
            if s in on and o in on:
                for a in on[s] - on[o]:
                    for b in on[o] - on[s]:
                        say(a, b, 10, "sample", f"“{name(s)}” samples “{name(o)}”")
            elif s in on:
                for a in on[s]:
                    sampled_on[o][a].add(name(s))
            elif o in on and person_id not in makers[s]:
                for a in on[o]:
                    sampler_of[s][a].add(name(o))
        elif s in on and o != person_id and o.startswith("person:"):
            if r in ("produced_by", "featuring") or r.startswith(("plays ", "sings ", "arranges ")):
                for a in on[s]:
                    parts[o][{"produced_by": "produces", "featuring": "guests"}.get(r, r)][a].add(name(s))

    by_source = defaultdict(lambda: defaultdict(set))        # sampled artist -> release -> their records
    for record, where in sampled_on.items():
        credit = " & ".join(name(p) for p in makers[record][:2])
        for a, b in combinations(sorted(where), 2):
            if two(where, a, b):
                say(a, b, 6 * rare(where), "sample", f"both sample “{name(record)}”" + (f" by {credit}" if credit else ""))
        for p in makers[record]:
            if p != person_id:
                for a in where:
                    by_source[p][a].add(name(record))
    for p, where in by_source.items():
        for a, b in combinations(sorted(where), 2):
            if not where[a] & where[b]:                      # the same record is already said above
                one, other = sorted((min(where[a]), min(where[b])))
                say(a, b, 4 * rare(where), "sample", f"both sample {name(p)}: “{one}” and “{other}”")
    for song, where in sampler_of.items():
        credit = " & ".join(name(p) for p in makers[song][:2])
        for a, b in combinations(sorted(where), 2):
            if pair := two(where, a, b):
                say(a, b, 2.5 * rare(where), "sample",
                    f"“{name(song)}”{f' by {credit}' if credit else ''} samples “{pair[0]}” and “{pair[1]}”")

    for a, b in combinations(sorted(titles), 2):
        if same := sorted(titles[a] & titles[b]):
            say(a, b, 1, "people", f"“{same[0]}” is on both" if len(same) == 1 else f"“{same[0]}” and {len(same) - 1} more songs are on both")

    crews = defaultdict(lambda: defaultdict(list))           # pair -> (what they do, only here?) -> [(score, name)]
    for p, does in parts.items():
        everywhere = set().union(*does.values())
        for a, b in combinations(sorted(everywhere), 2):
            both = sorted((d for d, where in does.items() if a in where and b in where and two(where, a, b)),
                          key=lambda d: (d in ("produces", "guests"), d == "guests", d))
            if both:
                base = 2 if both[0].startswith(("plays ", "arranges ")) else 1.5 if both[0] != "guests" else 1.2
                only = len(everywhere) == 2 and len(albums) > 3
                crews[a, b][tuple(both[:3]), only].append(((base + 0.3 * (len(both) - 1)) * rare(everywhere) + (0.5 if only else 0), name(p)))
    for (a, b), groups in crews.items():
        for (both, only), people in groups.items():          # sixteen violinists are one sentence
            people.sort(key=lambda x: (-x[0], x[1]))
            who = [n for _, n in people[:3 if len(people) == 3 else 2]]
            if len(people) > 3:
                who.append(f"{len(people) - 2} others")
            does = _listed(both, plural=len(people) > 1)
            say(a, b, people[0][0] + 0.3 * min(len(people) - 1, 5), "people",
                f"{_and(who)} {does} {'only on these two' if only else 'on both'}")

    strength = {}
    for pair, said in found.items():
        best = sorted(said.items(), key=lambda x: (-x[1][0], x[0]))
        strength[pair] = (sum(score for _, (score, _) in best[:5]), best)
    links, held = [], Counter()
    for (a, b), (total, best) in sorted(strength.items(), key=lambda x: (-x[1][0], x[0])):
        if held[a] >= keep and held[b] >= keep:
            continue
        held[a] += 1
        held[b] += 1
        links.append({"source": a, "target": b, "kind": best[0][1][1], "weight": round(total, 2),
                      "reasons": [sentence for sentence, _ in best[:4]], "more": max(0, len(best) - 4)})
    return links


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _listed(parts: tuple[str, ...], *, plural: bool = False) -> str:
    """("plays bass", "plays guitar", "produces") -> "plays bass and guitar and produces"; plural: "play ... produce"."""
    grouped: dict[str, list[str]] = {}
    for part in parts:
        verb, _, what = part.partition(" ")
        grouped.setdefault(verb.removesuffix("s") if plural else verb, []).append(re.sub(r" \(.*\)", "", what))
    return _and([f"{verb} {_and(what)}".strip() for verb, what in grouped.items()])


def _reason(relation: str, s: str, o: str, name, number) -> str:
    if relation == "on_album":
        position = number(s, o)
        return f"Track {position} on {name(o)}" if position else f"On {name(o)}"
    if relation == "produced_by":
        return f"{name(s)} was produced by {name(o)}"
    if relation == "featuring":
        return f"{name(s)} features {name(o)}"
    return f"{name(s)} samples {name(o)}"
