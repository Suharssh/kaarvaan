"""Write data/graph-<id>.json from the fact store.

    python -m linernotes.reason --artist kendrick-lamar     one catalog artist
    python -m linernotes.reason --all                       every ingested catalog artist
"""

from __future__ import annotations

import argparse
import sys
import json
from collections import Counter

from linernotes.catalog.json_catalog import JsonCatalog
from linernotes.config import load_settings
from linernotes.reason.edges import build_graph, find_person
from linernotes.store.db import connect


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linernotes.reason", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--artist", help="catalog id, e.g. kendrick-lamar")
    which.add_argument("--all", action="store_true", help="every catalog artist")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")  # cp1252 consoles choke on non-ASCII titles

    settings = load_settings()
    catalog = JsonCatalog(settings.catalog_path)
    conn = connect(settings.db_path)
    artists = catalog.artists() if args.all else [catalog.artist(args.artist)]

    missing = []
    for artist in artists:
        # by MusicBrainz ID when the catalog has one (names differ: "Tyler, The Creator"), else by name
        person = find_person(conn, artist.name) if artist.mbid is None else f"person:{artist.mbid}"
        graph = build_graph(conn, person) if person and conn.execute(
            "SELECT 1 FROM entities WHERE id = ?", (person,)).fetchone() else None
        if not graph or not graph["nodes"]:
            missing.append(artist.name)
            continue
        out = settings.project_root / "data" / f"graph-{artist.id}.json"
        out.write_text(json.dumps(graph, indent=1, ensure_ascii=False), encoding="utf-8")
        kinds = Counter(n["kind"] + ("(ext)" if n.get("external") else "") for n in graph["nodes"])
        print(f"{out.name:<34} {len(graph['nodes']):>4} nodes {len(graph['edges']):>4} edges  {dict(kinds)}")

    if missing:
        print(f"not ingested yet: {', '.join(missing)}. Run: python -m linernotes.ingest --all")
    return 1 if missing and not args.all else 0


if __name__ == "__main__":
    raise SystemExit(main())
