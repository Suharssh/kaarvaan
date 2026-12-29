"""The web API, plus the web page itself (web/), from one server.

    python -m uvicorn linernotes.api.main:app --reload       then open http://127.0.0.1:8000

Everything the page shows comes through here: search, the 1-bit portrait, the graph, a song's
sourced credits, its Deezer preview and its Genius notes. The database is only read, never written.
"""

from __future__ import annotations

import io
import json
import os
from contextlib import closing
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from linernotes.art.palette import load_palette
from linernotes.art.pixelate import crop_to_aspect, downscale, load_image, pixelate, preprocess, quantize, sharpen
from linernotes.catalog.base import CatalogError
from linernotes.catalog.json_catalog import JsonCatalog
from linernotes.config import Settings, load_settings
from linernotes.ingest import deezer, genius
from linernotes.ingest.webcache import cached_bytes
from linernotes.reason.edges import build_graph
from linernotes.search.index import SearchIndex
from linernotes.store.db import connect

INK, PAPER = (20, 18, 16), (243, 238, 227)       # the page's two colours; web/style.css uses the same
USER_AGENT = "LinerNotes/0.1"
CREDIT_ORDER = ("by", "featuring", "produced_by", "samples", "sampled_by")


def load_env(path: Path) -> None:
    """KEY=VALUE lines from .env into os.environ (real environment variables win)."""
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip('"'))


def two_tone(img: Image.Image) -> bytes:
    """A black/white render -> PNG in ink and paper. 2-colour palette PNGs are tiny."""
    mask = img.convert("L").point(lambda v: 255 if v > 127 else 0, mode="1")
    out = Image.new("P", img.size, 0)
    out.putpalette([*INK, *PAPER])
    out.paste(1, mask=mask)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def create_app(settings: Settings | None = None, http: httpx.Client | None = None) -> FastAPI:
    settings = settings or load_settings()
    load_env(settings.project_root / ".env")
    catalog = JsonCatalog(settings.catalog_path)
    index = SearchIndex(lambda a: (a.name, *a.aliases))
    index.extend(catalog.artists())
    palette = load_palette(settings.palettes_dir / f"{settings.palette_name}.toml")
    http = http or httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    raw = settings.raw_dir
    app = FastAPI(title="Liner Notes")

    def db():
        return closing(connect(settings.db_path))

    def artist_or_404(artist_id: str):
        try:
            return catalog.artist(artist_id)
        except CatalogError:
            raise HTTPException(404, f"unknown artist {artist_id!r}") from None

    def song_or_404(conn, song_id: str) -> tuple[str, bool, dict]:
        row = conn.execute("SELECT name, is_external, json(extra) FROM entities WHERE id = ? AND kind = 'song'",
                           (song_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"unknown song {song_id!r}")
        return row[0], bool(row[1]), json.loads(row[2] or "{}")

    def main_artists(conn, song_id: str) -> list[str]:
        return [r[0] for r in conn.execute(
            "SELECT e.name FROM facts f JOIN entities e ON e.id = f.object"
            " WHERE f.subject = ? AND f.relation = 'by' ORDER BY f.id", (song_id,))]

    @app.get("/api/search")
    def search(q: str, limit: int = Query(8, ge=1, le=20)):
        return [{"id": m.item.id, "name": m.item.name, "matched": m.matched_text, "score": round(m.score, 3),
                 "ready": m.item.mbid is not None} for m in index.search(q, limit=limit)]

    @app.get("/api/artists")
    def artists():
        return [{"id": a.id, "name": a.name, "ready": a.mbid is not None} for a in catalog.artists()]

    @app.get("/api/artists/{artist_id}")
    def artist(artist_id: str):
        a = artist_or_404(artist_id)
        return {"id": a.id, "name": a.name, "aliases": list(a.aliases), "mbid": a.mbid,
                "musicbrainz_url": f"https://musicbrainz.org/artist/{a.mbid}" if a.mbid else None}

    @lru_cache(maxsize=128)
    def portrait_png(artist_id: str, w: int, h: int) -> bytes:
        a = artist_or_404(artist_id)
        if not a.image or not (settings.assets_dir / a.image).is_file():
            raise HTTPException(404, f"no portrait for {artist_id!r}")
        img = pixelate(load_image(settings.assets_dir / a.image), palette, (w, h), dither=settings.dither,
                       aspect=w / h, grain=settings.grain)
        return two_tone(img)

    @app.get("/api/artists/{artist_id}/portrait.png")
    def portrait(artist_id: str, w: int = Query(150, ge=32, le=800), h: int = Query(180, ge=32, le=800)):
        return Response(portrait_png(artist_id, w, h), media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})

    @lru_cache(maxsize=32)
    def graph_for(artist_id: str) -> dict:
        a = artist_or_404(artist_id)
        with db() as conn:
            person = f"person:{a.mbid}" if a.mbid else None
            if not person or not conn.execute("SELECT 1 FROM entities WHERE id = ?", (person,)).fetchone():
                raise HTTPException(404, f"{a.name} isn't ingested yet")
            graph = build_graph(conn, person)
        graph["artist"] = {"id": a.id, "name": a.name, "node": person}
        return graph

    @app.get("/api/artists/{artist_id}/graph")
    def graph(artist_id: str):
        return graph_for(artist_id)

    @app.get("/api/songs/{song_id}")
    def song(song_id: str):
        """The liner notes for one song: every credit with the sources that say so."""
        with db() as conn:
            title, external, extra = song_or_404(conn, song_id)
            rows = conn.execute(
                "SELECT f.relation, f.subject, f.object, e.id, e.kind, e.name, json(e.extra), s.id, s.provider,"
                "       s.url, s.license, s.fetched_at"
                " FROM facts f JOIN sources s ON s.id = f.source_id"
                " JOIN entities e ON e.id = CASE WHEN f.subject = ? THEN f.object ELSE f.subject END"
                " WHERE f.subject = ? OR (f.object = ? AND f.relation = 'samples') ORDER BY f.id",
                (song_id, song_id, song_id)).fetchall()
        sources, credits, albums = {}, {k: {} for k in CREDIT_ORDER}, {}
        for relation, subject, _, oid, kind, name, oextra, sid, provider, url, lic, fetched in rows:
            sources[sid] = {"provider": provider, "url": url, "license": lic, "fetched": fetched}
            if relation == "on_album":
                album = albums.setdefault(oid, {"id": oid, "title": name, "year": json.loads(oextra or "{}").get("year"),
                                                "sources": []})
                album["sources"].append(sid)
                continue
            key = "sampled_by" if relation == "samples" and subject != song_id else relation
            if key in credits:
                item = credits[key].setdefault(oid, {"id": oid, "kind": kind, "name": name, "sources": []})
                if sid not in item["sources"]:
                    item["sources"].append(sid)
        return {"id": song_id, "title": title, "external": external, "position": extra.get("position"),
                "length_ms": extra.get("length"), "has_deezer_id": bool(extra.get("deezer")),
                "albums": list(albums.values()), "credits": {k: list(v.values()) for k, v in credits.items()},
                "sources": sources}

    def preview_for(song_id: str) -> dict | None:
        with db() as conn:
            title, _, extra = song_or_404(conn, song_id)
            artists = main_artists(conn, song_id)
        return deezer.preview(http, raw / "deezer", deezer_id=extra.get("deezer"), title=title, artists=artists)

    @app.get("/api/songs/{song_id}/preview")
    def preview(song_id: str):
        try:
            found = preview_for(song_id)
        except httpx.HTTPError:
            raise HTTPException(502, "Deezer didn't answer, try again") from None
        return found or {"preview_url": None}

    @lru_cache(maxsize=256)
    def art_png(song_id: str, w: int) -> bytes:
        found = preview_for(song_id)
        if not found or not found.get("artwork_url"):
            raise HTTPException(404, "no cover art")
        with Image.open(io.BytesIO(cached_bytes(http, raw / "art", found["artwork_url"]))) as img:
            img = img.convert("RGB")
        # covers are art, not portraits: no background removal
        img = sharpen(downscale(preprocess(crop_to_aspect(img, 1.0, focus=(0.5, 0.5))), (w, w)))
        return two_tone(quantize(img, palette, dither=settings.dither))

    @app.get("/api/songs/{song_id}/art.png")
    def art(song_id: str, w: int = Query(160, ge=32, le=600)):
        try:
            return Response(art_png(song_id, w), media_type="image/png",
                            headers={"Cache-Control": "public, max-age=86400"})
        except httpx.HTTPError:
            raise HTTPException(502, "couldn't fetch the cover") from None

    @app.get("/api/songs/{song_id}/about")
    def about(song_id: str):
        with db() as conn:
            title, _, _ = song_or_404(conn, song_id)
            artists = main_artists(conn, song_id)
        try:
            return genius.about(http, raw / "genius", title=title, artists=artists)
        except httpx.HTTPStatusError as e:
            status = "bad_token" if e.response.status_code == 401 else "error"
            return {"status": status}
        except httpx.HTTPError:
            return {"status": "error"}

    web = settings.project_root / "web"
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True), name="web")
    return app


app = create_app()
