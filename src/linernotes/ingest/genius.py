"""Adapter: Genius API -> "About this song" + the best annotations, verbatim, each with its Genius link.

Nothing here is generated: the text is what Genius editors, contributors and verified artists wrote.
We never show lyrics (copyrighted): not the lines annotations are attached to, and not annotations
or sentences that quote them. Whole sentences are left out and each gap is marked […]; the rest is verbatim.
Genius terms: free for personal / non-commercial use; a commercial app needs a licence from Genius.
"""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from linernotes.ingest.deezer import same_title
from linernotes.ingest.webcache import cached_json
from linernotes.search.normalize import normalize

API = "https://api.genius.com"
LICENSE = "Genius content, non-commercial use"
MAX_ANNOTATIONS = 40     # the pool the page draws one from, each time a song is opened
MIN_VOTES = 3            # unverified annotations need some community agreement to show
PER_PAGE, MAX_PAGES = 50, 4                      # annotated lines: Genius's page size, and how far we read
RUN = 5                                          # this many words in a row from a lyric line = quoting it
_QUOTED = re.compile(r'["“]([^"“”]+)["”]')
GAP = "[…]"
_SENTENCE = re.compile(r'(?<=[.!?])(["”’)\]]*)\s+(?=["“‘(\[]?[A-Z0-9])')     # where one sentence ends and the next begins
_LYRIC_TALK = re.compile(r"\b(lyrics?|raps?|rapped|rapping|sings?|sang|singing|lines?|verses?|chorus|hook|bars?|refrain|bridge|outro|intro)\b", re.I)


def token() -> str | None:
    return os.environ.get("GENIUS_ACCESS_TOKEN") or None


def pick(hits: list[dict], title: str, artists: list[str]) -> dict | None:
    """The search hit whose title and primary artist match ours (normalized), else None."""
    wanted = {normalize(a) for a in artists}
    for hit in hits:
        song = hit.get("result", {})
        if (hit.get("type") == "song" and same_title(song.get("title", ""), title)
                and normalize(song.get("primary_artist", {}).get("name", "")) in wanted):
            return song
    return None


def quotes_lyrics(text: str, fragments: list[str], *, strict: bool, about_lyrics: bool = False) -> bool:
    """Does this text repeat lyrics? fragments: the song's annotated lines, the only lyrics the API gives us.

    ponytail: a line nobody annotated can't be recognised, so other quotes are judged by shape. strict
    (annotations, which exist to discuss a line) refuses any long quote, interviews included; otherwise
    (the description) a long quote is refused only where the text is talking about lyrics; about_lyrics
    says that it is, when the words that show it are in a neighbouring sentence.
    """
    lines = [normalize(f).split() for f in fragments]
    runs = {tuple(w[i:i + RUN]) for w in lines for i in range(len(w) - RUN + 1)}
    words = normalize(text).split()
    short = {normalize(line) for f in fragments for line in f.splitlines()}     # whole lines just under RUN words
    if any(len(line.split()) == RUN - 1 and f" {line} " in f" {' '.join(words)} " for line in short):
        return True
    if any(tuple(words[i:i + RUN]) in runs for i in range(len(words) - RUN + 1)):
        return True
    sung = [f" {' '.join(w)} " for w in lines]
    for quote in _QUOTED.findall(text):
        said = normalize(quote).split()
        if " / " in quote or "\n" in quote.strip():                  # laid out as verse
            return True
        if len(said) >= 3 and any(f" {' '.join(said)} " in s for s in sung):
            return True
        if len(said) >= RUN and (strict or about_lyrics or _LYRIC_TALK.search(text)):
            return True
    return False


def without_lyrics(text: str, fragments: list[str]) -> str:
    """The description minus every sentence that quotes lyrics, each gap marked […]; the rest is untouched."""
    kept = (_spare(p.strip(), fragments) for p in re.split(r"\n\s*\n", text) if p.strip())
    return "\n\n".join(p for p in kept if p)


def _sentences(text: str) -> list[str]:
    """Split into sentences, but never inside a quotation: half a quote can't be recognised as one."""
    out, start = [], 0
    for m in _SENTENCE.finditer(text):
        said = text[start:m.end(1)]
        if said.count("“") <= said.count("”") and said.count('"') % 2 == 0:
            out.append(said)
            start = m.end()
    return [*out, text[start:]]


def _spare(paragraph: str, fragments: list[str]) -> str:
    """What can be shown of one paragraph ("" if nothing)."""
    if not quotes_lyrics(paragraph, fragments, strict=False):
        return paragraph
    if "\n" in paragraph:                    # lines of verse: the unquoted ones may be lyrics too
        return ""
    talk = bool(_LYRIC_TALK.search(paragraph))
    parts = []
    for s in _sentences(paragraph):
        ok = not quotes_lyrics(s, fragments, strict=False, about_lyrics=talk)
        if ok or not parts or parts[-1] != GAP:
            parts.append(s if ok else GAP)
    text = " ".join(parts)
    # a line can run across two sentences: look once more at what is left as a whole
    return "" if set(parts) == {GAP} or quotes_lyrics(text, fragments, strict=False) else text


def best_annotations(referents: list[dict]) -> list[dict]:
    """Verified-by-artist first, then the most upvoted accepted ones; none that quote lyrics."""
    fragments = [r.get("fragment") or "" for r in referents]
    found = []
    for ref in referents:
        for a in ref.get("annotations", []):
            text = (a.get("body") or {}).get("plain", "").strip()
            votes = a.get("votes_total") or 0
            if text and (a.get("verified") or (a.get("state") == "accepted" and votes >= MIN_VOTES)) \
                    and not quotes_lyrics(text, fragments, strict=True):
                found.append({"text": text, "verified": bool(a.get("verified")), "votes": votes,
                              "url": a.get("share_url") or a.get("url") or ref.get("url")})
    found.sort(key=lambda a: (not a["verified"], -a["votes"]))
    return found[:MAX_ANNOTATIONS]


def about(http: httpx.Client, cache_dir: Path, *, title: str, artists: list[str]) -> dict:
    """{"status": "ok"|"no_token"|"not_found", "url", "about": {text, verified, trimmed}|None, "annotations": [...]}."""
    tok = token()
    if not tok:
        return {"status": "no_token"}
    headers = {"Authorization": f"Bearer {tok}"}
    get = lambda path, params: cached_json(http, cache_dir, f"{API}/{path}", params, headers)["response"]  # noqa: E731

    q = f"{title} {artists[0]}" if artists else title
    song = pick(get("search", {"q": q}).get("hits", []), title, artists)
    if song is None:
        return {"status": "not_found"}

    page = lambda n: get("referents", {"song_id": song["id"], "text_format": "plain", "per_page": PER_PAGE,  # noqa: E731
                                       **({"page": n} if n > 1 else {})}).get("referents", [])
    with ThreadPoolExecutor(2) as pool:                         # both at once: Genius takes ~1 s an answer
        song_page, referents = pool.submit(get, f"songs/{song['id']}", {"text_format": "plain"}), page(1)
        full = song_page.result()["song"]
    n = 1
    while len(referents) == n * PER_PAGE and n < MAX_PAGES:     # a full page: there may be more
        n += 1
        referents = referents + page(n)
    whole = ((full.get("description") or {}).get("plain") or "").strip()
    text = without_lyrics(whole, [r.get("fragment") or "" for r in referents])
    desc_annotations = (full.get("description_annotation") or {}).get("annotations") or [{}]
    return {
        "status": "ok",
        "url": full.get("url"),
        "license": LICENSE,
        # Genius puts "?" in description when nobody has written one yet
        "about": {"text": text, "verified": bool(desc_annotations[0].get("verified")),
                  "trimmed": len(text.split()) < len(whole.split())} if whole and whole != "?" else None,
        "annotations": best_annotations([r for r in referents if r.get("classification") != "unreviewed"]),
    }
