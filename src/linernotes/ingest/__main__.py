"""Pull discographies from MusicBrainz into the fact store.

    python -m linernotes.ingest --artist "Kendrick Lamar"   one artist, by name
    python -m linernotes.ingest --all                       every artist in data/catalog.json

--all first finds each catalog artist's MusicBrainz ID (once) and saves it to catalog.json as
"mbid", so you can check the matches and fix a wrong one by hand.
"""

from __future__ import annotations

import argparse
import sys
import json
from pathlib import Path

import httpx

from linernotes.catalog.json_catalog import JsonCatalog
from linernotes.config import load_settings
from linernotes.ingest.musicbrainz import MusicBrainz, ingest_artist, pick_artist
from linernotes.store.db import connect


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linernotes.ingest", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--artist", help="artist name to search on MusicBrainz")
    which.add_argument("--all", action="store_true", help="every artist in the catalog")
    which.add_argument("--only", metavar="ID", help='one catalog artist by id, e.g. dr-dre (uses its saved "mbid")')
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")  # cp1252 consoles choke on non-ASCII titles

    settings = load_settings()
    mb = MusicBrainz(settings.raw_dir / "musicbrainz")
    conn = connect(settings.db_path)

    if args.artist:
        artist = pick_artist(mb.search_artist(args.artist), [args.artist])
        if artist is None:
            parser.error(f"no MusicBrainz artist matches {args.artist!r}")
        print_summary(ingest_artist(mb, conn, artist))
        return 0

    if args.only:
        artist = JsonCatalog(settings.catalog_path).artist(args.only)
        if not artist.mbid:
            parser.error(f'{artist.name} has no "mbid" in the catalog yet: run --all once, or add it by hand')
        summary = ingest_artist(mb, conn, {"id": artist.mbid, "name": artist.name}, artist.exclude, artist.include)
        print_summary(summary)
        return 1 if summary["incomplete"] else 0

    targets = resolve_catalog(mb, settings.catalog_path)
    failed = []
    for n, artist in enumerate(targets, 1):
        print(f"\n[{n}/{len(targets)}] {artist['name']}")
        try:
            print_summary(ingest_artist(mb, conn, artist, artist.get("exclude", ()), artist.get("include", ())))
        except Exception as e:  # one bad artist (e.g. MusicBrainz down) must not lose the others
            conn.rollback()
            failed.append(artist["name"])
            print(f"  FAILED: {type(e).__name__}: {e}")
    if failed:
        print(f"\nfailed: {', '.join(failed)}. Run again: everything already fetched is cached.")
        return 1
    return 0


def resolve_catalog(mb: MusicBrainz, catalog_path: Path) -> list[dict]:
    """[{"id": mbid, "name": ...}] for every catalog artist; saves newly found mbids to the catalog."""
    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    by_id = {entry["id"]: entry for entry in raw["artists"]}
    targets = []
    for artist in JsonCatalog(catalog_path).artists():
        if artist.mbid:
            targets.append({"id": artist.mbid, "name": artist.name, "exclude": artist.exclude, "include": artist.include})
            continue
        try:
            match = pick_artist(mb.search_artist(artist.name), [artist.name, *artist.aliases])
        except httpx.HTTPError as e:
            print(f"  ? {artist.name}: search failed ({type(e).__name__}), skipped this run")
            continue
        if match is None:
            print(f"  ? {artist.name}: no MusicBrainz match, skipped")
            continue
        note = f" ({match['disambiguation']})" if match.get("disambiguation") else ""
        print(f"  {artist.name} -> {match['name']}{note}  {match['id']}")
        by_id[artist.id]["mbid"] = match["id"]
        targets.append({"id": match["id"], "name": match["name"]})
        # saved after every match, so a crash later never loses one
        catalog_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f'  MusicBrainz IDs are saved in {catalog_path.name} as "mbid": fix a wrong one by hand')
    return targets


def print_summary(summary: dict) -> None:
    print(f"{summary['artist']}: {len(summary['albums'])} albums, {summary['songs']} songs")
    for title in summary["albums"]:
        print(f"  - {title}")
    print("facts in db by relation:")
    for relation, n in summary["facts"].items():
        print(f"  {relation:<12} {n}")
    if summary["unmapped"]:
        print("relationship types not used yet:")
        for kind, n in summary["unmapped"].items():
            print(f"  {kind:<32} {n}")
    if summary["incomplete"]:
        print(f"INCOMPLETE (MusicBrainz error, run again to fill in): {', '.join(summary['incomplete'])}")
    print(f"requests: {summary['requests']}, cache hits: {summary['cache_hits']}")


if __name__ == "__main__":
    raise SystemExit(main())
