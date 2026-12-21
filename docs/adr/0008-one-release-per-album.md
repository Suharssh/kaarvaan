# 0008: One release per album, recording MBID as the song key

* **Status:** accepted
* **Date:** 2026-12-21
* **Decision ID:** P3 (graph pivot)

## Context
In MusicBrainz an album (release group) has many releases: CD, vinyl, deluxe, regional.
Each one can point at different recordings of the "same" song. If we ingest all of them,
one song shows up as several graph nodes.

## Decision
* Song key = the MusicBrainz **recording** MBID (`song:<mbid>`).
* Only **studio albums** go in: release groups with primary type *Album* and no secondary
  types (so no live albums, compilations, mixtapes or soundtracks).
* From each album take **one release**: the earliest *Official* one, ties broken by
  MBID, with undated releases last (`pick_release`). An album with **no** official release
  is skipped.

## Evidence
First real run for Kendrick Lamar: 4 of 10 "studio albums" (*Dedicated*, *Reminiscing
(Bootleg)*, *Compton Cowboys*, *THE OVERGROUND HELL ROAD*) had only Bootleg releases, which
means fan uploads. Skipping them leaves the 6 real albums.

## Consequences
* No duplicate songs within one artist, without needing any merge logic yet.
* Deluxe-only bonus tracks are missing. Add them later with the CC0 canonical-recording
  mapping from MetaBrainz.
* A partial date like "2012" sorts before "2012-10-22". That's fine for picking the earliest.
