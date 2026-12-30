"""Write web/data/: everything the page asks the server for, as plain files, so GitHub Pages can host it.

    python -m linernotes.publish        then commit and push web/data

Preview it at http://127.0.0.1:8000/?static. Left out on purpose: Genius text (its terms aren't checked
yet) and Deezer's covers (no copies allowed; only track ids are kept, and the page asks Deezer for each clip).
Songs already looked up on Deezer are read back from web/data, so only new ones are asked for.
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from linernotes.api.main import USER_AGENT, create_app, dither_cover
from linernotes.art.palette import load_palette
from linernotes.catalog.json_catalog import JsonCatalog
from linernotes.config import Settings, load_settings
from linernotes.ingest import covers, deezer
from linernotes.store.db import connect


def _write(file: Path, data) -> None:
    file.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _deezer_id(http: httpx.Client, song: dict, linked: str | None, names: list[str]) -> str | None:
    """The Deezer track to play for a song, matched as strictly as the app does it. Keeps no answer."""
    for wait in (5, 20, None):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                found = deezer.preview(http, Path(tmp), deezer_id=linked, title=song["title"], artists=names)
            return found["deezer_url"].rsplit("/", 1)[-1] if found and found["deezer_url"] else None
        except httpx.HTTPError:
            if wait is None:
                raise
            time.sleep(wait)


def publish(settings: Settings, http: httpx.Client, out: Path) -> None:
    (out / "covers").mkdir(parents=True, exist_ok=True)
    app = TestClient(create_app(settings, http=http))
    palette = load_palette(settings.palettes_dir / f"{settings.palette_name}.toml")
    catalog = [a for a in JsonCatalog(settings.catalog_path).artists() if a.mbid]
    also_known = {f"person:{a.mbid}": [a.name, *a.aliases] for a in catalog}
    with closing(connect(settings.db_path)) as conn:
        linked = dict(conn.execute("SELECT id, json_extract(json(extra), '$.deezer') FROM entities WHERE kind = 'song'"))
    known = {n["id"]: n["deezer"] for f in out.glob("*.json") if f.name != "artists.json"
             for n in json.loads(f.read_text(encoding="utf-8"))["graph"]["nodes"] if "deezer" in n}
    listed = []
    for a in catalog:
        answer = app.get(f"/api/artists/{a.id}/graph")
        if answer.status_code != 200:                       # in the catalog, not ingested yet
            continue
        graph = answer.json()
        for e in graph["edges"]:
            del e["fact_ids"], e["sources"]                 # the page doesn't read them
        nodes = [n for n in graph["nodes"] if n["kind"] == "song"]
        songs = {n["id"]: app.get(f"/api/songs/{n['id']}").json() for n in nodes}

        def look_up(n):
            if n["id"] not in known:
                song = songs[n["id"]]
                names = [x for c in song["credits"]["by"] for x in (*also_known.get(c["id"], ()), c["name"])]
                known[n["id"]] = _deezer_id(http, song, linked.get(n["id"]), names)
            n["deezer"] = known[n["id"]]
            n["preview"] = bool(n["deezer"])

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(look_up, nodes))
        for song in songs.values():
            del song["sources"]
        for n in graph["nodes"]:
            if n["kind"] == "album":
                rg = n["id"].split(":", 1)[1]
                if image := covers.album_cover(http, settings.raw_dir / "covers", rg):
                    (out / "covers" / f"{rg}.png").write_bytes(dither_cover(image, palette, settings.dither, 128))
        portrait = app.get(f"/api/artists/{a.id}/portrait.png", params={"w": 160, "h": 192})
        if portrait.status_code == 200:
            (out / f"{a.id}.png").write_bytes(portrait.content)
        _write(out / f"{a.id}.json", {"graph": graph, "songs": songs})
        listed.append({"id": a.id, "name": a.name, "aliases": list(a.aliases), "ready": True})
        print(f"{a.name}: {len(songs)} songs, {sum(bool(n['deezer']) for n in nodes)} playable", flush=True)
    _write(out / "artists.json", listed)


def polite_client() -> httpx.Client:
    """Deezer allows 50 requests in 5 seconds; this asks for 40, and turns its "quota" answer into an error."""
    lock = threading.Lock()

    def pace(request):
        with lock:
            time.sleep(0.125)

    def quota(response):
        if response.url.host == "api.deezer.com" and (response.read(), response.json())[1].get("error", {}).get("code") == 4:
            raise httpx.HTTPError("Deezer's request quota is used up")

    return httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}, follow_redirects=True,
                        event_hooks={"request": [pace], "response": [quota]})


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    here = load_settings()
    with polite_client() as client:
        publish(here, client, here.project_root / "web" / "data")
