"""`python -m linernotes.ingest --artist "Kendrick Lamar"`: pull a discography into the fact store."""

from __future__ import annotations

import argparse

from linernotes.config import load_settings
from linernotes.ingest.musicbrainz import MusicBrainz, ingest_artist
from linernotes.store.db import connect


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linernotes.ingest", description=__doc__)
    parser.add_argument("--artist", required=True, help="artist name to search on MusicBrainz")
    args = parser.parse_args(argv)

    settings = load_settings()
    conn = connect(settings.db_path)
    summary = ingest_artist(MusicBrainz(settings.raw_dir / "musicbrainz"), conn, args.artist)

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
    print(f"requests: {summary['requests']}, cache hits: {summary['cache_hits']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
