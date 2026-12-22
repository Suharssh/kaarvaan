"""`python -m linernotes.reason --artist kendrick-lamar`: write data/graph-<id>.json from the fact store."""

from __future__ import annotations

import argparse
import json
from collections import Counter

from linernotes.catalog.json_catalog import JsonCatalog
from linernotes.config import load_settings
from linernotes.reason.edges import build_graph, find_person
from linernotes.store.db import connect


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linernotes.reason", description=__doc__)
    parser.add_argument("--artist", required=True, help="catalog id, e.g. kendrick-lamar")
    args = parser.parse_args(argv)

    settings = load_settings()
    artist = JsonCatalog(settings.catalog_path).artist(args.artist)
    conn = connect(settings.db_path)
    person = find_person(conn, artist.name)
    if person is None:
        parser.error(f'{artist.name} is not in the database yet: python -m linernotes.ingest --artist "{artist.name}"')

    graph = build_graph(conn, person)
    out = settings.project_root / "data" / f"graph-{artist.id}.json"
    out.write_text(json.dumps(graph, indent=1, ensure_ascii=False), encoding="utf-8")

    print(f"{out.relative_to(settings.project_root)}: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges")
    print("  nodes:", dict(Counter(n["kind"] + ("(external)" if n.get("external") else "") for n in graph["nodes"])))
    print("  edges:", dict(Counter(e["type"] for e in graph["edges"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
