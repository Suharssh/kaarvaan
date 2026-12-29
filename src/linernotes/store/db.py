"""The fact store: a SQLite file. Every write is an upsert, so re-running ingest never duplicates."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (and create if needed) the database, with foreign keys on and the schema applied."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    return conn


def upsert_source(conn: sqlite3.Connection, provider: str, url: str, license: str) -> int:
    """Return the id of the source with this URL, creating it on first sight.

    An existing row is left alone, so its fetched_at stays the date it was first read
    (and a second ingest run writes nothing new).
    """
    conn.execute(
        "INSERT INTO sources (provider, url, license, fetched_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(url) DO NOTHING",
        (provider, url, license, date.today().isoformat()),
    )
    return conn.execute("SELECT id FROM sources WHERE url = ?", (url,)).fetchone()[0]


def upsert_entity(conn: sqlite3.Connection, id: str, kind: str, name: str, *,
                  mbid: str | None = None, is_external: bool = False, extra: dict | None = None) -> str:
    """Insert or update an entity.

    is_external only ever goes 1 -> 0: a song first seen as a sample becomes internal
    once its own artist is ingested, never the other way round. extra is merged key by key
    (json_patch), so {"position"} from the tracklist and {"deezer"} from the recording both stay.
    """
    conn.execute(
        # json_patch('{}', ?) on insert too, so the stored text is always SQLite's format (idempotent)
        "INSERT INTO entities (id, kind, name, mbid, is_external, extra)"
        " VALUES (?, ?, ?, ?, ?, json_patch('{}', ?))"
        " ON CONFLICT(id) DO UPDATE SET"
        "   name = excluded.name,"
        "   mbid = COALESCE(excluded.mbid, entities.mbid),"
        "   is_external = MIN(entities.is_external, excluded.is_external),"
        "   extra = CASE WHEN entities.extra IS NULL THEN excluded.extra WHEN excluded.extra IS NULL"
        "     THEN entities.extra ELSE json_patch(entities.extra, excluded.extra) END",
        (id, kind, name, mbid, int(is_external), json.dumps(extra, sort_keys=True) if extra else None),
    )
    return id


def add_fact(conn: sqlite3.Connection, subject: str, relation: str, obj: str, source_id: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO facts (subject, relation, object, source_id) VALUES (?, ?, ?, ?)",
        (subject, relation, obj, source_id),
    )
