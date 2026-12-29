# 0009: Deezer previews and verbatim Genius notes

**Status:** accepted · 2026-12-28

## Context
The graph moves like wave.fm: the playing song's arrow fills toward the next one. That needs audio.
Songs also need an "About this song": background, why it was made, a fun detail. The project rule
is that every claim carries its source and nothing is invented.

## Decision
- **Previews: Deezer** (free, no key). Match by the Deezer track id MusicBrainz links to the recording
  (709 of 2,126 songs). Otherwise search Deezer and accept a result only if title (ignoring brackets)
  and artist both match after normalizing. A silent song beats a wrong one.
  Deezer preview URLs are signed and expire, so lookups are cached for 30 minutes, not forever.
- **Song notes: Genius, verbatim.** The song's "About" text and its annotations, as written, each linked
  to its Genius page. Order: verified-by-artist first, then accepted annotations with >= 3 votes, top 6.
  No AI summarising. **The lyric lines annotations attach to are never shown** (lyrics are copyrighted).
- Fetched on demand when a song is opened (not batch-ingested), cached on disk under `data/raw/`.

## Consequences
- Genius content is for **personal / non-commercial use**; a public commercial app needs a Genius licence.
- "About" needs a `GENIUS_ACCESS_TOKEN` in `.env`; without it the page says so instead of failing.
- Wikipedia was the alternative source; Wikimedia requires a contact in the User-Agent, which we
  don't send. Revisit if Genius coverage is thin for older songs.
- Search-matched previews can still be a different recording of the same song (e.g. a remaster).
