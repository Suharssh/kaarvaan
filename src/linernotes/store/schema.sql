-- Where every piece of information came from.
CREATE TABLE IF NOT EXISTS sources (
  id          INTEGER PRIMARY KEY,
  provider    TEXT NOT NULL,        -- 'musicbrainz' | 'wikipedia' | 'discogs' | 'wikidata'
  url         TEXT NOT NULL UNIQUE,
  license     TEXT NOT NULL,        -- 'CC0' | 'CC BY-SA 4.0' | ...
  fetched_at  TEXT NOT NULL         -- ISO date
);

-- Songs, albums, people. One row per real-world thing.
CREATE TABLE IF NOT EXISTS entities (
  id           TEXT PRIMARY KEY,    -- 'song:<recording-mbid>', 'album:<release-group-mbid>', 'person:<artist-mbid>'
  kind         TEXT NOT NULL,       -- 'song' | 'album' | 'person'
  name         TEXT NOT NULL,
  mbid         TEXT,
  wikidata_id  TEXT,
  is_external  INTEGER NOT NULL DEFAULT 0,   -- 1 = outside the ingested artists' catalogs
  extra        TEXT                 -- JSON: year, track position, duration, ...
);

-- The core: subject . relation . object . source.
CREATE TABLE IF NOT EXISTS facts (
  id         INTEGER PRIMARY KEY,
  subject    TEXT NOT NULL REFERENCES entities(id),
  relation   TEXT NOT NULL,         -- 'by' | 'on_album' | 'featuring' | 'produced_by' | 'samples'
  object     TEXT NOT NULL REFERENCES entities(id),
  source_id  INTEGER NOT NULL REFERENCES sources(id),
  UNIQUE (subject, relation, object, source_id)   -- makes re-ingestion idempotent
);

-- Raw text (Wikipedia articles), kept so every quote can be re-checked. Phase 5.
CREATE TABLE IF NOT EXISTS documents (
  id         INTEGER PRIMARY KEY,
  entity_id  TEXT NOT NULL REFERENCES entities(id),
  source_id  INTEGER NOT NULL REFERENCES sources(id),
  text       TEXT NOT NULL
);

-- Claims extracted by the LLM and verified against documents. Phase 5.
CREATE TABLE IF NOT EXISTS claims (
  id              INTEGER PRIMARY KEY,
  entity_id       TEXT NOT NULL REFERENCES entities(id),
  kind            TEXT NOT NULL,
  statement       TEXT NOT NULL,
  themes          TEXT NOT NULL DEFAULT '[]',
  quote           TEXT NOT NULL,
  document_id     INTEGER NOT NULL REFERENCES documents(id),
  model           TEXT NOT NULL,
  prompt_version  TEXT NOT NULL,
  status          TEXT NOT NULL DEFAULT 'auto'
);

CREATE INDEX IF NOT EXISTS facts_subject ON facts(subject);
CREATE INDEX IF NOT EXISTS facts_object  ON facts(object);
CREATE INDEX IF NOT EXISTS claims_entity ON claims(entity_id);
