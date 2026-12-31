/* Kaarvaan web app. No build step: ES modules from a CDN, 3d-force-graph (three.js + d3-force-3d).
 *
 * Three levels, so type never piles up:
 *   the album map   one cover per album, linked when albums share a producer or featured artist
 *   an album        click a cover: its songs ring it, every one labelled with its track number
 *   a song          click a song: its producers, features and samples around it, and its liner
 *                   notes (credits, About this song) in a card beside it
 * Nodes are flat cut-outs that face you; labels keep one size on screen and never overlap (the
 * nearer, more important one wins). Depth fog fades far things into the page.
 *
 * Interaction model (borrowed from wave.fm, adapted to sourced credits):
 *   drag         orbit · right-drag pan · scroll fly in/out · idle: the map turns slowly
 *   hover        peek: the node's connections light up
 *   click        go down a level (album -> song); on a song, a credit lights up what it touches
 *   double-click listen: the 30 s preview plays; an arrow fills toward the next song
 *   while playing, clicking a connected song makes it the next one (your pick beats autoplay)
 *   Esc back (unfocus, then up a level) · Space pause · N next · / search
 */
// ponytail: esm.sh ?deps pins one three.js for the whole tree; vendor the files if the CDN ever bites
import ForceGraph3D from "https://esm.sh/3d-force-graph@1.80.3?deps=three@0.187.0";
import * as THREE from "https://esm.sh/three@0.187.0";
import SpriteText from "https://esm.sh/three-spritetext@1.10.0?deps=three@0.187.0";

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path) => {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
};
// Two homes, one page. On this computer the Python server answers; on GitHub Pages there is no server, so the
// same answers sit in data/, written by `python -m linernotes.publish`. (localhost/?static previews that copy.)
// ponytail: any other hostname counts as the static copy; change this line if the server itself goes online
const STATIC = !/^(localhost|127\.0\.0\.1)$/.test(location.hostname) || location.search === "?static";
document.documentElement.classList.toggle("static", STATIC);
const enc = encodeURIComponent;
let asked = 0;
const jsonp = (url) => new Promise((ok, no) => {     // Deezer's API lets other sites read it only this way
  const name = `deezer${++asked}`, tag = document.createElement("script");
  const done = (then) => (x) => { delete window[name]; tag.remove(); then(x); };
  window[name] = done(ok); tag.onerror = done(no);
  tag.src = `${url}?output=jsonp&callback=${name}`; document.head.append(tag);
});
const file = (artist) => once(`f:${artist}`, () => api(`data/${artist}.json`));
const DATA = STATIC ? {
  artists: () => once("artists", () => api("data/artists.json")),
  search: async (text) => find(text, await DATA.artists()),
  graph: async (id) => (await file(id)).graph,
  song: async (id) => (await file(S.artist.id)).songs[id],
  about: async () => ({ status: "ok" }),                       // no Genius text here: the credits describe the song
  preview: async (id) => {                                     // clip links expire, so each visitor's browser asks Deezer for its own
    const track = S.byId.get(id)?.deezer, answer = track ? await jsonp(`https://api.deezer.com/track/${track}`) : {};
    if (answer.error?.code === 4) throw new Error("Deezer is busy");      // too many requests: ask again next time
    return { preview_url: answer.preview || null };
  },
  portrait: (id) => `data/${id}.png`,
  cover: (song, album = song.album_id) => (album ? `data/covers/${album.split(":")[1]}.png` : null),
} : {
  artists: () => api("/api/artists"),
  search: (text) => api(`/api/search?q=${enc(text)}`),
  graph: (id) => api(`/api/artists/${id}/graph`),
  song: (id) => api(`/api/songs/${enc(id)}`),
  about: (id) => api(`/api/songs/${enc(id)}/about`),
  preview: (id, fresh) => api(`/api/songs/${enc(id)}/preview${fresh ? "?fresh=1" : ""}`),
  portrait: (id) => `/api/artists/${id}/portrait.png?w=160&h=192`,
  cover: (song) => `/api/songs/${enc(song.id)}/art.png?w=128`,
};
const idOf = (x) => (typeof x === "object" ? x.id : x);
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
const MOVE = reduced ? 0 : 1100;         // camera flight, ms

const K = 2.6;           // world units per "print point": marks and dashes scale with it
const TYPES = {          // dist/strength: the springs; alpha: resting ink (WebGL lines are 1px)
  on_album:    { dist: 130, strength: 0.8,  alpha: 0.32, dash: K, gap: 0 },          // songs ring the album
  produced_by: { dist: 60, strength: 0.12, alpha: 0.26, dash: 3 * K, gap: 2.2 * K },   // credits sit outside
  featuring:   { dist: 60, strength: 0.12, alpha: 0.26, dash: 4 * K, gap: 1.4 * K },
  samples:     { dist: 50, strength: 0.3,  alpha: 0.7,  dash: 0.8 * K, gap: 1.6 * K },
  sampling:    { dist: 200, strength: 0.03, alpha: 0.75, dash: 0.8 * K, gap: 1.6 * K },  // the album map: records in common
  people:      { dist: 230, strength: 0.03, alpha: 0.32, dash: 3 * K, gap: 2.2 * K },   // ...musicians, producers, guests in common
  thread:      { dist: 200, strength: 0.15, alpha: 0.13, dash: K, gap: 0 },             // ...release order
};
const ROLE = { produced_by: "produced by", featuring: "featuring" };
const TYPE = { album: 0.026, song: 0.021, person: 0.016 };  // label height in view units (~17/14/11 px): constant on screen

const S = {
  artist: null, graph: null, byId: new Map(), adj: new Map(),
  album: undefined, song: null, view: new Set(), viewNodes: [], mapAdj: new Map(), mapPos: new Map(),
  focus: null, hover: null, hoverAt: 0, lit: null,
  playing: null, next: null, mine: false, history: [], progress: 0,
  cache: new Map(), touched: 0, covers: new Map(), retried: null,
};
const onMap = () => !S.album && !S.song;
const mobile = () => matchMedia("(max-width: 760px)").matches;
const DECK = 100;        // px kept free at the bottom for the player, playing or not, so starting a song moves nothing
const CARD = 400;        // px the song card takes on the left at song level (matches .songcard)
// Deezer's signed preview links die ~15 min after issue: the server keeps one 5 min, the page 5 more
const PREVIEW_MS = 5 * 60e3;
const preview = (id, fresh = false) => {
  const key = `p:${id}:${Math.floor(Date.now() / PREVIEW_MS)}`;
  if (fresh) S.cache.delete(key);
  return once(key, () => DATA.preview(id, fresh));
};
const once = (key, fn) => (S.cache.has(key) ? S.cache.get(key) : S.cache.set(key, fn().catch((e) => { S.cache.delete(key); throw e; })).get(key));

// ---------- colours come from CSS, so a theme is one stylesheet change ----------
let C = {};
function readColors() {
  const cs = getComputedStyle(document.documentElement);
  C = { paper: cs.getPropertyValue("--paper").trim(), ink: cs.getPropertyValue("--ink").trim(), spot: cs.getPropertyValue("--spot").trim() };
}
readColors();

// ---------- the print vocabulary as textures: white, tinted per state by the material colour ----------
function texture(draw) {
  const c = document.createElement("canvas"); c.width = c.height = 128;
  const g = c.getContext("2d"); g.fillStyle = g.strokeStyle = "#fff"; draw(g, 128);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}
const TEX = {
  square: texture((g, s) => g.fillRect(8, 8, s - 16, s - 16)),
  hollow: texture((g, s) => { g.lineWidth = 12; g.strokeRect(14, 14, s - 28, s - 28); }),
  ring:   texture((g, s) => { g.lineWidth = 12; g.beginPath(); g.arc(s / 2, s / 2, s / 2 - 12, 0, 2 * Math.PI); g.stroke(); }),
  sleeve: texture((g, s) => {                                    // a record sleeve: ink square, cut inner rule
    g.fillRect(4, 4, s - 8, s - 8);
    g.globalCompositeOperation = "destination-out"; g.lineWidth = 5; g.strokeRect(20, 20, s - 40, s - 40);
  }),
  marks:  texture((g, s) => {                                    // printer's crop marks: our target brackets
    g.lineWidth = 7; const m = 34, e = 6;
    for (const [x, y, dx, dy] of [[e, e, 1, 1], [s - e, e, -1, 1], [s - e, s - e, -1, -1], [e, s - e, 1, -1]]) {
      g.beginPath(); g.moveTo(x, y + dy * m); g.lineTo(x, y); g.lineTo(x + dx * m, y); g.stroke();
    }
  }),
};
const sprite = (map, color) => new THREE.Sprite(new THREE.SpriteMaterial({ map, color, transparent: true, depthWrite: false }));

function size(n) {
  if (n.kind === "album") return 17 * K;
  if (n.id === S.song) return 14 * K;        // the song you opened is the centrepiece
  if (n.kind === "person") return (2 + Math.sqrt(n.degree) * 0.5) * K;
  return (n.external ? 4.5 : 5.5) * K;     // songs wear their cover, so they need room to show it
}

// an album's dithered cover, via its best-matched track (a Deezer id beats a search)
// an album's cover via its best-matched track (a Deezer id beats a search); one texture per album,
// shared by the album and all its songs. A sampled record from outside the catalogue gets its own.
function cover(id) {
  if (S.covers.has(id)) return S.covers.get(id);
  const n = S.byId.get(id);
  if (n?.kind === "song" && !n.external && n.album_id) return cover(n.album_id);
  const song = n?.kind === "song" ? n : (S.adj.get(id) ?? []).map(({ other }) => S.byId.get(other)).filter((s) => s?.kind === "song" && !s.external)
    .sort((a, b) => (b.preview ? 1 : 0) - (a.preview ? 1 : 0) || (a.position ?? 99) - (b.position ?? 99))[0];
  const url = song && DATA.cover(song, n.kind === "album" ? n.id : undefined);
  const p = !url ? Promise.resolve(null) : new Promise((ok) => new THREE.TextureLoader().load(
    url, (t) => { t.colorSpace = THREE.SRGBColorSpace; ok(t); }, undefined, () => ok(null)));
  S.covers.set(id, p);
  return p;
}

function nodeObject(n) {
  const g = new THREE.Group();
  const kind = n.kind === "album" ? "sleeve" : n.kind === "person" ? "ring" : n.external ? "hollow" : "square";
  const shape = sprite(TEX[kind], C.ink);
  shape.scale.setScalar(size(n));
  g.add(shape);
  if (n.kind !== "person") cover(n.id).then((t) => {     // albums and songs wear the cover; no match keeps the print mark
    if (!t) return;
    shape.material.map = t; shape.material.color.set("#fff"); shape.material.needsUpdate = true; n.__covered = true;
  });
  Object.assign(n, { __g: g, __shape: shape, __label: null, __marks: null, __pulse: null });
  return g;
}

function linkObject(l) {
  const t = TYPES[l.type];
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array(6), 3));
  const mat = new THREE.LineDashedMaterial({ color: C.ink, transparent: true, opacity: t.alpha, depthWrite: false,
                                            dashSize: t.dash, gapSize: t.gap });
  return (l.__line = new THREE.Line(geo, mat));
}
function linkPosition(line, { start, end }) {
  const p = line.geometry.attributes.position;
  p.setXYZ(0, start.x, start.y, start.z); p.setXYZ(1, end.x, end.y, end.z); p.needsUpdate = true;
  line.computeLineDistances(); line.geometry.computeBoundingSphere();
  line.visible = true;          // the library unhides links itself only when it positions them
  return true;
}

// ---------- the graph ----------
const fg = new ForceGraph3D($("#graph"), { controlType: "orbit" })
  .backgroundColor(C.paper)
  .showNavInfo(false)
  .warmupTicks(20).cooldownTime(4000).d3VelocityDecay(0.3)
  .nodeThreeObject(nodeObject)
  .linkThreeObject(linkObject).linkPositionUpdate(linkPosition)
  .linkLabel((l) => (l.reasons ? [`${S.byId.get(idOf(l.source)).label} + ${S.byId.get(idOf(l.target)).label}`, ...l.reasons.slice(0, 3)] : [l.reason]).map(esc).join("<br>"))
  .onNodeHover((n) => { S.hover = n?.id ?? null; S.hoverAt = performance.now(); relight(); })
  .onEngineStop(() => { if (S.firstFit) fit(); });     // the layout settled: fit the level for good

fg.d3Force("link").distance((l) => TYPES[l.type].dist).strength((l) => TYPES[l.type].strength * (l.pull ?? 1));
fg.d3Force("charge").strength((n) => (n.kind === "album" ? (S.album ? -300 : -1100) : n.kind === "person" ? -50 : -70)).distanceMax(600);
// the album map in two parts: albums on one side, EPs on the other (above and below on a phone). Each part moves
// as one piece, so it keeps its own 3D shape
fg.d3Force("split", (alpha) => {
  const parts = onMap() ? [false, true].map((ep) => S.viewNodes.filter((n) => !!n.ep === ep)) : [[], []];
  if (!parts[0].length || !parts[1].length) return;
  const across = mobile() ? "y" : "x", all = S.viewNodes.length;
  const mid = (ns, k) => ns.reduce((t, n) => t + n[k], 0) / ns.length;
  const reach = parts.map((ns) => { const m = mid(ns, across); return Math.max(...ns.map((n) => Math.abs(n[across] - m))); });
  const apart = (reach[0] + reach[1] + 170) * (mobile() ? -1 : 1);
  parts.forEach((ns, i) => {
    for (const k of ["x", "y", "z"]) {
      const to = k === across ? (i ? 1 : -1) * apart * parts[1 - i].length / all : 0, push = (to - mid(ns, k)) * 0.12 * alpha;
      for (const n of ns) n["v" + k] += push;
    }
  });
});
fg.renderer().setPixelRatio(Math.min(devicePixelRatio, 2));
const scene = fg.scene(), camera = fg.camera(), controls = fg.controls();
scene.fog = new THREE.Fog(C.paper, 100, 1000);
Object.assign(controls, { enableDamping: true, dampingFactor: 0.08, autoRotateSpeed: 0.35, rotateSpeed: 0.7 });
for (const ev of ["pointerdown", "pointermove"]) $("#graph").addEventListener(ev, () => { S.touched = performance.now(); }, { passive: true });
$("#graph").addEventListener("wheel", () => { S.touched = performance.now(); }, { passive: true });

// the canvas runs full-bleed under the notes column; shift the lens so "centre" is the open part
// Everything around the graph grows with the window, like the graph itself: on a big or zoomed-out one, fixed
// sizes would be specks. 1440x800 is the design size; it never shrinks below that, and phones have their own layout.
let ui = 1;
const scaleUi = () => { ui = mobile() ? 1 : Math.max(1, Math.min(innerWidth / 1440, innerHeight / 800)); document.documentElement.style.setProperty("--ui", ui.toFixed(3)); };
addEventListener("resize", scaleUi); scaleUi();
// the lens frames the open area between the song card (left) and the column (right)
function lens() {
  const [w, h] = S.size ?? [0, 0], col = ui * parseFloat(getComputedStyle(document.body).getPropertyValue("--col")) || 0;   // body: .at-song overrides it
  const left = S.song && !mobile() ? CARD * ui : 0;
  S.lens = (col || left) && w > col + left + 100 ? [w - col - left, h - Math.min(DECK * ui, h * 0.25), w, left, h] : null;
  if (!S.lens) camera.clearViewOffset();
}
new ResizeObserver(([e]) => {
  const { width: w, height: h } = e.contentRect;
  fg.width(w).height(h); S.size = [w, h]; lens();
  clearTimeout(S.resized); S.resized = setTimeout(() => { if (S.graph) fit(S.firstFit === false); }, 250);
}).observe($("#graph"));
// ponytail: the library resets camera.aspect and clears view offsets on its own updates, so the lens is
// re-applied right before each render; drop this if 3d-force-graph ever exposes viewOffset
const render = fg.renderer().render.bind(fg.renderer());
fg.renderer().render = (sc, cam) => {
  const L = S.lens;
  if (L && (cam.aspect !== L[0] / L[1] || !cam.view?.enabled || cam.view.fullWidth !== L[0] || cam.view.fullHeight !== L[1] || cam.view.width !== L[2] || cam.view.height !== L[4] || cam.view.offsetX !== -L[3])) {
    cam.aspect = L[0] / L[1]; cam.setViewOffset(L[0], L[1], -L[3], 0, L[2], L[4]);
  }
  render(sc, cam);
};

// The camera only moves when the level (or the window) changes: playing a song never zooms, so every
// other song stays where you can see and click it.
function fit(final = true) {
  if (final) S.firstFit = false;
  if (S.lens) camera.aspect = S.lens[0] / S.lens[1];       // the library resets it; fit to the open area
  fg.zoomToFit(MOVE, Math.min((onMap() ? 90 : 60) * ui, fg.height() * 0.12));   // room for labels; less when it's short
}

// what a node lights up: inside an album its graph neighbours; on the map, the albums it touches
function neighbours(id) {
  const n = S.byId.get(id);
  if (!n) return [];
  if (!onMap()) return (S.adj.get(id) ?? []).map((a) => a.other);
  if (n.kind === "album") return (S.mapAdj.get(id) ?? []).map((a) => a.other);
  if (n.kind === "song") return [n.album_id];
  return (S.adj.get(id) ?? []).map(({ other }) => S.byId.get(other)?.album_id);
}

function relight() {
  const centre = [S.hover, S.focus].filter(Boolean);
  S.lit = null;
  if (centre.length) {
    S.lit = new Set(centre);
    for (const id of centre) for (const o of neighbours(id)) if (o) S.lit.add(o);
  }
}

// on the album map the playing/next song shows on its album's cover
const here = (id) => (!id || !onMap() || !S.byId.has(id) ? id : S.byId.get(id).album_id ?? id);

// state -> materials. The frame loop calls it when the state signature changes.
function restyle() {
  const playing = here(S.playing), next = here(S.next);
  for (const n of S.viewNodes) {
    if (!n.__shape) continue;
    const dim = S.lit && !S.lit.has(n.id);
    n.__shape.material.opacity = dim ? 0.12 : 1;
    if (!n.__covered) n.__shape.material.color.set(n.id === S.playing ? C.spot : C.ink);   // a cover stays a cover; the ring marks playing
    const big = n.id === S.focus || n.id === S.hover ? 1.3 : 1;
    n.__shape.scale.setScalar(size(n) * big);
    if (n.id === next && !n.__marks) { n.__marks = sprite(TEX.marks, C.ink); n.__g.add(n.__marks); }
    if (n.__marks) { n.__marks.visible = n.id === next && next !== playing; n.__marks.scale.setScalar(size(n) * 2.2); }
    if (n.id === playing && !n.__pulse) { n.__pulse = sprite(TEX.ring, C.spot); n.__g.add(n.__pulse); }
    if (n.__pulse) n.__pulse.visible = n.id === playing;
  }
  for (const l of fg.graphData().links) {
    if (!l.__line) continue;
    const a = idOf(l.source), b = idOf(l.target);
    const on = [S.hover, S.focus].some((c) => c && (c === a || c === b));
    l.__line.material.opacity = S.lit ? (on ? 0.95 : TYPES[l.type].alpha * 0.25) : TYPES[l.type].alpha;
  }
}

// ---------- labels: flat type facing you, one size on screen, hung just below the node ----------
function labelText(n) {
  const special = n.id === S.hover || n.id === S.focus || n.id === S.playing || n.id === S.next;
  if (S.lit && !S.lit.has(n.id) && !special) return "";
  if (n.kind === "album") return `${n.label}${n.year ? ` · ${n.year}` : ""}`;
  if (n.kind === "song" && S.album && !n.external && n.position) return `${n.position}  ${n.label}`;
  return n.label;
}

function setLabel(n, text) {
  if (!n.__label) {
    const person = n.kind === "person";
    const t = new SpriteText(text, TYPE[n.kind] * 1.25, C.ink);
    t.fontFace = person ? '"IBM Plex Mono", monospace' : "Newsreader, Georgia, serif";
    t.fontWeight = person ? "500" : "400";
    t.fontSize = 64; t.padding = 0;   // SpriteText padding is in world units, not px
    t.strokeWidth = 0; t.backgroundColor = false;
    t.material.sizeAttenuation = false; t.material.depthWrite = false; t.renderOrder = 10;
    n.__label = t; n.__g.add(t);
  }
  const t = n.__label, shown = n.kind === "person" ? text.toUpperCase() : text;
  if (t.text !== shown) t.text = shown;
  const color = n.id === S.playing ? C.spot : C.ink;
  if (t.color !== color) t.color = color;
  return t;
}

// greedy placement in screen space: special > albums > songs > people, nearer first
const _v = new THREE.Vector3();
function placeLabels() {
  const w = fg.width(), h = fg.height(), f = (S.lens?.[1] ?? h) / 2 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
  const now = performance.now(), want = [], covers = [];
  for (const n of S.viewNodes) {
    if (!n.__g || n.x == null) continue;
    _v.copy(n.__g.position).project(camera);
    n.__d = camera.position.distanceTo(n.__g.position);
    const R = (size(n) / 2 / n.__d) * f, X = ((_v.x + 1) / 2) * w, Y = ((1 - _v.y) / 2) * h;
    const grab = Math.max(R, 12 * ui);             // small marks still get a finger-sized target
    n.__box = _v.z > 1 ? null : [X - grab, Y - grab, X + grab, Y + grab];
    if (n.kind === "album" || n.id === S.song) covers.push([X - R, Y - R, X + R, Y + R]);   // covers are obstacles: type never runs across a sleeve
    let text = labelText(n);
    if (text && n.id === S.hover && !reduced) text = text.slice(0, Math.ceil(text.length * Math.min(1, (now - S.hoverAt) / 160)));
    if (!text) { if (n.__label) n.__label.visible = false; continue; }
    const t = setLabel(n, text);
    _v.copy(n.__g.position).project(camera);
    if (_v.z > 1 || Math.abs(_v.x) > 1.2 || Math.abs(_v.y) > 1.2) { t.visible = false; continue; }
    const d = camera.position.distanceTo(n.__g.position), r = (size(n) / 2 / d) * f + 2;
    const lh = t.scale.y * f, lw = t.scale.x * f, x = ((_v.x + 1) / 2) * w, y = ((1 - _v.y) / 2) * h + r;
    t.center.set(0.5, 1 + r / lh);
    const special = n.id === S.hover || n.id === S.focus || n.id === S.playing || n.id === S.next;
    n.__labelBox = [x - lw / 2, y, x + lw / 2, y + lh];
    want.push({ t, box: n.__labelBox, pri: special ? 0 : n.kind === "album" ? 1 : n.kind === "song" && !n.external ? 2 : 3, d });
  }
  want.sort((a, b) => a.pri - b.pri || a.d - b.d);
  // ponytail: O(labels^2) per frame; fine for the few dozen labels a view holds
  const placed = [...covers];
  for (const { t, box, pri } of want) {
    const hit = placed.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]);
    t.visible = pri === 0 || !hit;
    if (t.visible) placed.push(box);
  }
}

// ---------- the travel line: playing -> (via hub) -> next, filled by the preview's progress ----------
const travel = {
  path: new THREE.Line(new THREE.BufferGeometry(), new THREE.LineDashedMaterial({ color: C.ink, transparent: true, opacity: 0.55, dashSize: K, gapSize: 1.4 * K })),
  fill: new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: C.spot })),
  tip: new THREE.Mesh(new THREE.ConeGeometry(0.9 * K, 2.4 * K, 14), new THREE.MeshBasicMaterial({ color: C.spot })),
};
Object.values(travel).forEach((o) => { o.renderOrder = 20; o.visible = false; scene.add(o); });

function drawTravel() {
  const ids = [S.playing, S.nextVia, S.next].filter((id) => id && S.view.has(id));   // the hub may sit outside this level
  const pts = !onMap() && S.view.has(S.playing) && S.view.has(S.next)
    ? ids.map((id) => S.byId.get(id)).filter((n) => n.x != null).map((n) => new THREE.Vector3(n.x, n.y, n.z)) : [];
  const show = pts.length >= 2;
  Object.values(travel).forEach((o) => { o.visible = show; });
  if (!show) return;
  travel.path.geometry.setFromPoints(pts); travel.path.computeLineDistances();
  const lens = pts.slice(1).map((p, i) => p.distanceTo(pts[i])), total = lens.reduce((a, b) => a + b, 0);
  let left = total * S.progress; const fill = [pts[0]]; let dir = new THREE.Vector3(0, 1, 0);
  for (let i = 1; i < pts.length && left > 0; i++) {
    const f = Math.min(1, left / lens[i - 1]);
    dir = pts[i].clone().sub(pts[i - 1]).normalize();
    fill.push(pts[i - 1].clone().lerp(pts[i], f)); left -= lens[i - 1];
  }
  travel.fill.geometry.setFromPoints(fill.length > 1 ? fill : [pts[0], pts[0]]);
  travel.tip.visible = S.progress > 0 && S.progress < 1;
  travel.tip.position.copy(fill.at(-1));
  travel.tip.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir);
}

// ---------- per frame: restyle on change, fog that follows the camera, labels, pulse, arrow ----------
(function loop() {
  requestAnimationFrame(loop);
  if (!S.graph) return;
  const sig = [S.album, S.song, S.hover, S.focus, S.playing, S.next, !!S.viewNodes[0]?.__shape].join();
  if (sig !== S.sig) { S.sig = sig; relight(); restyle(); }
  const d0 = camera.position.distanceTo(controls.target);
  scene.fog.near = d0 * 0.8; scene.fog.far = d0 * 2.6;
  controls.autoRotate = !reduced && onMap() && performance.now() - S.touched > 7000 && !S.focus && !S.hover && !S.playing;
  const turned = controls.getAzimuthalAngle();               // it sways, never circles: albums would pass in front of the EPs
  if (Math.abs(turned) > 0.5) controls.autoRotateSpeed = 0.35 * Math.sign(turned);
  placeLabels();
  placeTitles();
  const now = performance.now();
  for (const n of S.viewNodes) if (n.__pulse?.visible) {            // a ring that breathes while the preview plays
    const t = reduced ? 0.5 : (now % 1600) / 1600;
    n.__pulse.scale.setScalar(size(n) * (1.4 + t * 1.6)); n.__pulse.material.opacity = 1 - t;
  }
  drawTravel();
})();

// "Albums" and "EPs" over their halves of the map; no titles when an artist has only one kind
const titles = [["Albums", false], ["EPs", true]].map(([text, ep]) => {
  const el = Object.assign(document.createElement("div"), { className: "label map-title", textContent: text, hidden: true });
  $("#graph").after(el); return { el, ep };
});
function placeTitles() {
  const show = onMap() && S.viewNodes.some((n) => n.ep), top = show && mobile() ? $("#crumb").getBoundingClientRect().bottom + 20 : 8;
  for (const { el, ep } of titles) {
    const boxes = show ? S.viewNodes.filter((n) => !!n.ep === ep && n.__box).map((n) => n.__box) : [];
    el.hidden = !boxes.length;
    if (el.hidden) continue;
    const left = Math.min(...boxes.map((b) => b[0])), right = Math.max(...boxes.map((b) => b[2]));
    el.style.transform = `translate(${(left + right) / 2}px, ${Math.max(top, Math.min(...boxes.map((b) => b[1])) - 14 * ui)}px) translate(-50%, -100%)`;
  }
}

// ---------- views ----------
// what ties two releases together comes from the server (reason/edges.py: album_links), deepest first.
// Albums and EPs are two maps side by side: no link crosses over
function albumLinks() {
  const links = S.graph.album_links.map((l) => ({ source: l.source, target: l.target, type: l.kind === "sample" ? "sampling" : "people", pull: Math.min(l.weight, 6), reasons: l.reasons }));
  // a faint thread in release order, so an album that shares nothing still has its place on the map
  for (const ep of [false, true]) {
    const order = S.graph.nodes.filter((n) => n.kind === "album" && !!n.ep === ep).sort((a, b) => (a.year ?? "9999").localeCompare(b.year ?? "9999"));
    for (let i = 1; i < order.length; i++) {
      const [a, b] = [order[i - 1], order[i]];
      if (!links.some((l) => (l.source === a.id && l.target === b.id) || (l.source === b.id && l.target === a.id)))
        links.push({ source: a.id, target: b.id, type: "thread", reason: "next release" });
    }
  }
  S.mapAdj = new Map();
  for (const l of links) for (const [a, b] of [[l.source, l.target], [l.target, l.source]]) (S.mapAdj.get(a) ?? S.mapAdj.set(a, []).get(a)).push({ other: b, link: l });
  return links;
}

const releases = () => [["album", false], ["EP", true]].map(([word, ep]) => [S.graph.nodes.filter((n) => n.kind === "album" && !!n.ep === ep).length, word])
  .filter(([n]) => n).map(([n, word]) => `${n} ${word}${n > 1 ? "s" : ""}`).join(" · ");
// the release to show a song on: the one you're looking at if it's on there, else its own
const homeOf = (n) => ((S.adj.get(n.id) ?? []).some((a) => a.other === S.album) ? S.album : n.album_id);

function showView(albumId, songId = null) {
  if (onMap() && S.album === null) for (const n of S.viewNodes) S.mapPos.set(n.id, { x: n.x, y: n.y, z: n.z });   // leaving the map
  S.album = albumId; S.song = songId;
  S.focus = null; S.hover = null; S.lit = null; S.firstFit = true; S.sig = null;
  let nodes, links;
  const seed = (centre) => {                // a level opens out of the node you clicked
    const o = { x: centre.x ?? 0, y: centre.y ?? 0, z: centre.z ?? 0 };
    for (const n of nodes) if (n !== centre) Object.assign(n, { x: o.x + (Math.random() - 0.5) * 40, y: o.y + (Math.random() - 0.5) * 40, z: o.z + (Math.random() - 0.5) * 40, vx: 0, vy: 0, vz: 0 });
  };
  if (songId) {                            // the song and everything credited on it
    const ids = new Set([songId, ...(S.adj.get(songId) ?? []).map((a) => a.other)]);
    nodes = [...ids].map((id) => S.byId.get(id));
    links = (S.adj.get(songId) ?? []).map((a) => a.link);
    seed(S.byId.get(songId));
  } else if (!albumId) {
    nodes = S.graph.nodes.filter((n) => n.kind === "album");
    links = S.mapLinks;
    for (const n of nodes) { const p = S.mapPos.get(n.id); if (p) Object.assign(n, p, { vx: 0, vy: 0, vz: 0 }); }
  } else {
    const ring = (S.adj.get(albumId) ?? []).filter((a) => a.link.type === "on_album");   // just its songs: credits wait a level down
    nodes = [S.byId.get(albumId), ...ring.map((a) => S.byId.get(a.other))];
    for (const a of ring) S.byId.get(a.other).position = a.link.position;      // its number on this release, not on another one
    links = ring.map((a) => a.link);
    seed(nodes[0]);
  }
  S.viewNodes = nodes; S.view = new Set(nodes.map((n) => n.id));
  fg.d3Force("charge").distanceMax(onMap() ? 1000 : 600);
  lens();
  fg.graphData({ nodes, links });
  if (!reduced) $("#graph").animate([{ opacity: 0 }, { opacity: 1 }], { duration: 600, easing: "ease-out" });   // views dissolve, not cut
  setTimeout(() => { if (S.firstFit) fit(false); }, onMap() ? 900 : 120);   // early fit; again when it settles

  const a = albumId && S.byId.get(albumId), song = songId && S.byId.get(songId);
  const up = (target, text) => `<button class="text-btn" data-up="${esc(target)}">← ${esc(text)}</button>`;
  $("#crumb").innerHTML = song
    ? `${up(a ? `#/${S.artist.id}/${encodeURIComponent(a.id)}` : `#/${S.artist.id}`, a ? a.label : "All albums")}<span>${song.position ? `${song.position} · ` : ""}${esc(song.label)}</span>`
    : a ? `${up(`#/${S.artist.id}`, "All albums")}<span>${esc(a.label)}${a.year ? ` · ${esc(a.year)}` : ""}</span>`
    : `<span>${mobile() ? "" : `${releases()} · `}dots: shared samples · dashes: shared people</span>`;
  $(".help").innerHTML = song ? "Double-click to listen · click a credit to light it · <kbd>Esc</kbd> back"
    : a ? "Click a song to open it · double-click to listen · <kbd>Esc</kbd> back" : "Drag to turn · click an album to open it";
  $(".legend").hidden = !song;
  card.hidden = !song || mobile();
  document.body.classList.toggle("at-song", !!song);   // the column slims to just the portrait
  lens();
  renderLevel();
}
$("#crumb").addEventListener("click", (e) => { const b = e.target.closest("[data-up]"); if (b) location.hash = b.dataset.up; });

// open anything by id: albums open their view, songs open their album, people light up where they are
function go(id) {
  const hash = `#/${S.artist.id}/${encodeURIComponent(id)}`;
  if (location.hash === hash) route(); else location.hash = hash;
}

// ---------- clicks ----------
// The browser counts clicks (e.detail), so a double-click needs no timers of ours: its first click opens
// the song, its second one plays that same song, whatever has appeared under the pointer since.
let down = null, clicked = null;
$("#graph").addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
$("#graph").addEventListener("click", (e) => {
  if (e.detail > 1) { if (e.detail === 2 && clicked?.kind === "song") listen(clicked.id); return; }
  if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6 * ui) { clicked = null; return; }   // that was a drag
  const box = $("#graph").getBoundingClientRect();
  clicked = hit(e.clientX - box.left, e.clientY - box.top);
  if (clicked) onNodeClick(clicked); else if (S.focus) back();   // empty space clears a highlight; Esc / the crumb go up
});

// the node whose cover, mark or label is under a point; the nearest one wins
function hit(x, y) {
  const inside = (b) => b && x >= b[0] && x <= b[2] && y >= b[1] && y <= b[3];
  return S.viewNodes.filter((n) => inside(n.__box) || (n.__label?.visible && inside(n.__labelBox))).sort((a, b) => a.__d - b.__d)[0] ?? null;
}

function onNodeClick(n) {
  if (onMap()) { go(n.id); return; }        // the map: a click opens the album
  if (S.playing && n.kind === "song" && n.id !== S.playing) {
    const c = candidates(S.playing).find((c) => c.id === n.id);
    if (c) setNext(c, true);               // wave.fm's manual override: a connected song becomes next
  }
  if (n.kind === "song" && n.id !== S.song) go(n.id);                    // down to the song
  else if (n.kind === "album" && S.song) go(n.id);                       // the album at song level: back up
  else if (n.kind === "person") focus(n.id);
}

function focus(id) {                      // light a node in place; the URL stays on the level
  S.focus = id; relight(); S.sig = null;
  renderNotes(id);
}

function back() {                         // unfocus first; then up a level: song -> album -> map
  if (!S.artist) return;
  if (S.focus) {
    S.focus = null; relight();
    renderLevel();
  } else if (S.song) location.hash = S.album ? `#/${S.artist.id}/${encodeURIComponent(S.album)}` : `#/${S.artist.id}`;
  else if (S.album) location.hash = `#/${S.artist.id}`;
}

// ---------- listening ----------
const audio = $("#audio");

// songs one hop away through a shared producer/feature/album hub, or a direct sample. Specific
// connections win: a producer on 3 songs says more than one on 30 (1/log of the hub's degree).
function candidates(id) {
  const cur = S.byId.get(id), out = new Map();
  const add = (sid, via, why, score) => {
    const s = S.byId.get(sid);
    if (!s || s.kind !== "song" || s.external || sid === id) return;
    score += s.preview ? 0.15 : 0;
    if (!out.has(sid) || out.get(sid).score < score) out.set(sid, { id: sid, via, why, score });
  };
  for (const { other, link } of S.adj.get(id) ?? []) {
    const hub = S.byId.get(other);
    if (link.type === "samples") { add(other, null, link.reason, 1.1); continue; }
    for (const { other: sid, link: l2 } of S.adj.get(other) ?? []) {
      const s = S.byId.get(sid);
      if (hub.kind === "album") add(sid, other, `next on ${hub.label}`, s?.position === (cur.position ?? 0) + 1 ? 0.55 : 0.2);
      else add(sid, other, `also ${ROLE[l2.type] ?? "with"} ${hub.label}`, 0.45 + 0.55 / Math.log2(2 + hub.degree));
    }
  }
  return [...out.values()].filter((c) => !S.history.includes(c.id)).sort((a, b) => b.score - a.score || (a.id < b.id ? -1 : 1));
}

function setNext(c, mine = false) {
  S.next = c?.id ?? null; S.nextVia = c?.via ?? null; S.nextWhy = c?.why ?? ""; S.mine = mine;
  if (c) preview(c.id).catch(() => {});  // warm it up
  deck();
}

async function listen(id, { auto = false } = {}) {
  const n = S.byId.get(id);
  if (!n) return;
  if (n.kind !== "song") {                 // album: track 1; person: their first song
    const songs = (S.adj.get(id) ?? []).map(({ other }) => S.byId.get(other)).filter((s) => s.kind === "song" && !s.external)
      .sort((a, b) => (a.position ?? 99) - (b.position ?? 99));
    if (songs[0]) listen(songs[0].id);
    return;
  }
  let p;
  try { p = await preview(id); } catch { p = null; }
  if (!p?.preview_url) {
    flash(`No preview for “${n.label}”`);
    if (auto) { S.history.push(id); advance(); }
    return;
  }
  S.playing = id; S.progress = 0; S.history.push(id); S.retried = null;
  audio.src = p.preview_url;
  audio.play().catch(() => flash("The browser blocked playback. Press play."));
  setNext(candidates(id)[0]);
  if (auto && S.song && S.song !== id) {    // reading a song when the next one starts: turn the page with it
    history.replaceState(null, "", `#/${S.artist.id}/${encodeURIComponent(id)}`);
    showView(homeOf(n) ?? S.album, id);
  } else if (auto && S.album && n.album_id && homeOf(n) !== S.album) {   // autoplay walked onto another album: follow it
    history.replaceState(null, "", `#/${S.artist.id}/${encodeURIComponent(n.album_id)}`);
    showView(n.album_id);
  }
  if (auto && S.focus) { S.focus = null; relight(); }
  deck();
}

function advance() {
  const next = S.next ?? candidates(S.playing ?? "")[0]?.id;
  if (next) listen(next, { auto: true }); else stop();
}

function stop() {
  audio.pause(); S.playing = null; S.next = null; S.nextVia = null; S.progress = 0; deck();
}

audio.addEventListener("timeupdate", () => { S.progress = audio.duration ? audio.currentTime / audio.duration : 0; $("#deck-play").style.setProperty("--p", S.progress); });
audio.addEventListener("play", deck);
audio.addEventListener("pause", deck);
audio.addEventListener("ended", advance);
audio.addEventListener("error", async () => {
  const id = S.playing;
  if (!id) return;
  if (S.retried !== id) {                  // the link likely expired: ask Deezer for a new one, once
    S.retried = id;
    const p = await preview(id, true).catch(() => null);
    if (S.playing === id && p?.preview_url) { audio.src = p.preview_url; audio.play().catch(() => {}); return; }
  }
  if (S.playing === id) { flash("That preview didn't load"); setTimeout(advance, 1200); }
});

function deck() {
  const d = $("#deck");
  d.hidden = !S.playing;
  if (!S.playing) return;
  const now = S.byId.get(S.playing), nxt = S.byId.get(S.next);
  $("#deck-now").textContent = now.label;
  $("#deck-next").innerHTML = nxt ? `${S.mine ? "next, your pick" : "next"}: <b>${esc(nxt.label)}</b> · ${esc(S.nextWhy)}` : "end of the line";
  const b = $("#deck-play");
  b.classList.toggle("playing", !audio.paused);
  b.setAttribute("aria-label", audio.paused ? "Play" : "Pause");
  document.querySelectorAll(`.listen .round`).forEach((r) => r.classList.toggle("playing", !audio.paused && r.dataset.id === S.playing));
}
// volume: remembered between visits; squared, because ears hear loudness on a curve
let vol = 1;
try { vol = Math.min(1, Math.max(0, +(localStorage.getItem("volume") ?? 1) || 0)); } catch {}
function setVolume(v, muted = false) {
  vol = Math.round(Math.min(1, Math.max(0, v)) * 10) / 10;
  audio.volume = vol * vol; audio.muted = muted;
  const off = muted || vol === 0;
  $("#vol").value = vol; $("#vol").style.setProperty("--v", off ? "0%" : `${vol * 100}%`);
  $("#volume").classList.toggle("muted", off); $("#mute").setAttribute("aria-label", off ? "Unmute" : "Mute");
  try { localStorage.setItem("volume", vol); } catch {}
}
const toggleMute = () => (vol === 0 ? setVolume(0.5) : setVolume(vol, !audio.muted));
$("#vol").oninput = (e) => setVolume(+e.target.value);
$("#mute").onclick = toggleMute;
setVolume(vol);
$("#deck-play").onclick = () => (audio.paused ? audio.play() : audio.pause());
$("#deck-skip").onclick = advance;

let flashTimer;
function flash(msg) {
  const d = $("#deck"); d.hidden = false;
  $("#deck-next").textContent = msg;
  clearTimeout(flashTimer); flashTimer = setTimeout(deck, 2600);
}

// ---------- notes: the column for the artist and albums, the card beside the graph for a song ----------
const notes = $("#notes"), card = $("#songcard");
const out = () => (S.song && !mobile() ? card : notes);

function renderLevel() {
  if (S.song) { if (!mobile()) notes.innerHTML = ""; renderNotes(S.focus ?? S.song); }   // nothing under the artist plate
  else if (S.focus) renderNotes(S.focus);
  else if (S.album) renderNotes(S.album);
  else renderArtist();
}

function renderArtist() {
  const g = S.graph, albums = g.nodes.filter((n) => n.kind === "album").sort((a, b) => (a.year ?? "").localeCompare(b.year ?? ""));
  const people = g.nodes.filter((n) => n.kind === "person").sort((a, b) => b.degree - a.degree).slice(0, 8);
  const list = (title, ep) => { const some = albums.filter((a) => !!a.ep === ep); return !some.length ? "" : `
    <section><h3 class="label">${title}</h3><ol class="tracklist">${some.map((a) =>
      `<li><span class="n">${esc((a.year ?? "").slice(2) || "—")}</span><button data-go="${esc(a.id)}">${esc(a.label)}</button><span class="c">${a.degree}</span></li>`).join("")}</ol></section>`; };
  notes.innerHTML = `${list("Albums", false)}${list("EPs", true)}
    <section><h3 class="label">Most credited</h3><ol class="tracklist">${people.map((p) =>
      `<li><span class="n">·</span><button data-go="${esc(p.id)}">${esc(p.label)}</button><span class="c">${p.degree} songs</span></li>`).join("")}</ol></section>
    <section><p class="empty-note">Click any song to read its notes. Double-click to hear it.</p></section>`;
}

async function renderNotes(id) {
  const n = S.byId.get(id);
  if (!n) return renderArtist();
  out().innerHTML = `<div class="skeleton w80"></div><div class="skeleton"></div><div class="skeleton w60"></div>`;
  if (n.kind === "song") return renderSong(id);
  renderHub(n);
}

function renderHub(n) {
  const rows = (S.adj.get(n.id) ?? []).map(({ other, link }) => ({ s: S.byId.get(other), link })).filter((r) => r.s.kind === "song");
  if (n.kind === "album") {
    rows.sort((a, b) => (a.link.position ?? 99) - (b.link.position ?? 99));
    const ties = (S.mapAdj.get(n.id) ?? []).filter(({ link }) => link.reasons).sort((a, b) => b.link.pull - a.link.pull).map(({ other, link }) => `
      <div class="tie"><button data-go="${esc(other)}">${esc(S.byId.get(other).label)}</button>${link.reasons.slice(0, 2).map((r) => `<p>${esc(r)}</p>`).join("")}</div>`).join("");
    out().innerHTML = `<section class="song-head" style="grid-template-columns:1fr"><div><p class="kicker">${n.ep ? "EP" : "Album"}${n.year ? ` · ${esc(n.year)}` : ""}</p><h3>${esc(n.label)}</h3>
      <div class="listen"><button class="round" data-listen="${esc(n.id)}" aria-label="Listen from track 1"></button>listen from track 1</div></div></section>
      ${ties ? `<section><h3 class="label">Tied to</h3>${ties}</section>` : ""}
      <section><h3 class="label">Songs</h3><ol class="tracklist">${rows.map(({ s, link }) => `<li><span class="n">${link.position ?? ""}</span><button data-go="${esc(s.id)}">${esc(s.label)}</button><span class="c">${s.preview ? "♪" : ""}</span></li>`).join("")}</ol></section>`;
    return;
  }
  const by = {};
  for (const r of rows) (by[r.link.type] ??= []).push(r.s);
  out().innerHTML = `${S.song ? `<button class="back" data-back>← back to the song</button>` : `<button class="back" data-back>← ${esc(S.artist.name)}</button>`}
    <section class="song-head" style="grid-template-columns:1fr"><div><p class="kicker">${Object.entries(by).map(([t, l]) => `${t === "produced_by" ? "Producer" : t === "featuring" ? "Featured" : esc(t)} · ${l.length} song${l.length > 1 ? "s" : ""}`).join(" · ")}</p><h3>${esc(n.label)}</h3>
    <p class="by">On ${rows.length} of ${esc(S.artist.name)}’s songs</p></div></section>
    ${Object.entries(by).map(([t, list]) => `<section><h3 class="label">${t === "produced_by" ? "Produced" : t === "featuring" ? "Featured on" : esc(t)}</h3><ol class="tracklist">${
      list.sort((a, b) => (a.album ?? "").localeCompare(b.album ?? "") || (a.position ?? 0) - (b.position ?? 0)).map((s) =>
        `<li><span class="n">${s.preview ? "♪" : ""}</span><button data-go="${esc(s.id)}">${esc(s.label)}</button><span class="c">${esc(s.album ?? "")}</span></li>`).join("")}</ol></section>`).join("")}`;
}

// When nobody has described a song: plain sentences from the credits we hold. Nothing is guessed.
function fromCredits(song) {
  const c = song.credits, album = song.albums[0];
  const list = (items, wrap = (n) => n) => {
    const names = items.slice(0, 3).map((x) => wrap(x.name)), more = items.length - names.length;
    if (more) names.push(`${more} other${more > 1 ? "s" : ""}`);
    return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0];
  };
  const quoted = (n) => `“${n}”`;
  return [
    album ? `${quoted(song.title)} is ${song.position ? `track ${song.position}` : "a song"} on ${album.title}${album.year ? `, released in ${album.year}` : ""}.`
      : c.by.length ? `${quoted(song.title)} is a song by ${list(c.by)}.` : "",
    c.produced_by.length && `It was produced by ${list(c.produced_by)}.`,
    c.featuring.length && `It features ${list(c.featuring)}.`,
    c.samples.length && `It samples ${list(c.samples, quoted)}.`,
    c.sampled_by.length && `It has been sampled in ${list(c.sampled_by, quoted)}.`,
  ].filter(Boolean).join(" ");
}

// One annotation per viewing, drawn like cards: every one is seen before any comes round again.
const decks = new Map();       // song id -> { left: indexes still to show, last }
function drawNote(id, pool) {
  if (!pool.length) return null;
  const d = decks.get(id) ?? { left: [], last: -1 }; decks.set(id, d);
  if (!d.left.length) d.left = pool.map((_, i) => i).filter((i) => pool.length === 1 || i !== d.last);
  d.last = d.left.splice(Math.floor(Math.random() * d.left.length), 1)[0];
  return pool[d.last];
}

async function renderSong(id) {
  let song;
  try { song = await once(`s:${id}`, () => DATA.song(id)); if (!song) throw 0; }
  catch { out().innerHTML = `<p class="empty-note">Couldn't load this song.</p>`; return; }
  if (S.song !== id && S.focus !== id) return;               // the user moved on while we waited

  // sources are credited once, on the landing page; the API still returns them for every claim
  const tidy = (t) => t.replace(/\s*\n\s*\n\s*/g, "\n\n").trim();      // Genius leaves runs of blank lines where images were
  const chip = (c) => `<span class="nw">${S.byId.has(c.id) ? `<button class="chip${S.byId.get(c.id).external ? " ext" : ""}" data-go="${esc(c.id)}">${esc(c.name)}</button>` : esc(c.name)}</span>`;

  const album = song.albums[0];
  const kicker = [song.position && `Track ${song.position}`, album && `<button class="chip" data-go="${esc(album.id)}">${esc(album.title)}</button>`, album?.year].filter(Boolean).join(" · ");
  const byline = song.credits.by.map((c) => esc(c.name)).join(" & ") + (song.credits.featuring.length ? ` feat. ${song.credits.featuring.map((c) => esc(c.name)).join(", ")}` : "");
  const rows = [["Produced by", "produced_by"], ["Featuring", "featuring"], ["Samples", "samples"], ["Sampled by", "sampled_by"]]
    .filter(([, k]) => song.credits[k].length)
    .map(([label, k]) => `<dt>${label}</dt><dd>${song.credits[k].map(chip).join(", ")}</dd>`).join("");
  const mins = song.length_ms ? `${Math.floor(song.length_ms / 60000)}:${String(Math.round(song.length_ms / 1000) % 60).padStart(2, "0")}` : "";

  out().innerHTML = `
    <section class="song-head">
      <img class="cover" alt="" width="104" height="104" src="${DATA.cover(S.byId.get(id)) ?? "data:,"}" onerror="this.style.visibility='hidden'">
      <div><p class="kicker">${kicker}</p><h3>${esc(song.title)}</h3><p class="by">${byline}${mins ? ` · ${mins}` : ""}</p></div>
    </section>
    <div class="listen" id="listen"><button class="round" data-listen="${esc(id)}" data-id="${esc(id)}" aria-label="Play preview"></button><span id="listen-text">looking for a preview…</span></div>
    <section style="margin-top:14px"><h3 class="label">Credits</h3>${rows ? `<dl class="credits">${rows}</dl>` : `<p class="empty-note">No producers, features or samples listed for this song.</p>`}</section>
    <section id="about"><h3 class="label">About this song</h3><div class="skeleton w80"></div><div class="skeleton"></div><div class="skeleton w60"></div></section>`;

  deck();

  preview(id).then((p) => {
    const t = $("#listen-text"); if (!t) return;
    t.textContent = p.preview_url ? "30-second preview" : "No preview for this song";
    if (!p.preview_url) $("#listen .round").disabled = true;
  }).catch(() => { const t = $("#listen-text"); if (t) t.textContent = "Couldn't load the preview"; });

  let a;
  try { a = await once(`a:${id}`, () => DATA.about(id)); } catch { a = { status: "error" }; }
  if (a.status === "error") S.cache.delete(`a:${id}`);       // a hiccup, not an answer: ask again next time
  const box = $("#about"); if (!box || (S.song !== id && S.focus !== id)) return;
  const setup = {
    no_token: `Song notes need a free Genius API token. Make one at <a href="https://genius.com/api-clients" target="_blank" rel="noopener">genius.com/api-clients</a>, put <code>GENIUS_ACCESS_TOKEN=…</code> in a <code>.env</code> file next to <code>pyproject.toml</code>, and restart the server.`,
    bad_token: "Genius rejected the token in .env.",
    error: "Couldn't load the notes. Try again in a moment.",
  }[a.status];
  const about = a.about?.text ? `<p class="prose clamp" id="about-text">${esc(tidy(a.about.text))}</p>
      <button class="more" data-more="about-text">Read more</button>
      <div class="byline">${a.about.verified ? `<span class="badge verified">Verified by artist</span>` : ""}${a.about.trimmed ? `<span>Passages quoting lyrics left out</span>` : ""}</div>`
    : `<p class="prose">${esc(fromCredits(song))}</p><div class="byline"><span>Written from the song's credits</span></div>`;
  const x = drawNote(id, a.annotations ?? []);
  const note = x ? `<h3 class="label" style="margin-top:18px">Random note</h3>
      <div class="annotation"><p class="prose clamp" id="ann">${esc(tidy(x.text))}</p><button class="more" data-more="ann">Read more</button>${x.verified ? `
      <div class="byline"><span class="badge verified">Verified</span></div>` : ""}</div>` : "";
  box.innerHTML = `<h3 class="label">About this song</h3>${about}${setup ? `<p class="empty-note" style="margin-top:12px">${setup}</p>` : ""}${note}`;
  box.querySelectorAll(".clamp").forEach((p) => { const m = p.nextElementSibling; if (m?.dataset.more && p.scrollHeight <= p.clientHeight + 2) m.remove(); });
}

function onNotesClick(e) {
  const t = e.target.closest("[data-go],[data-listen],[data-more],[data-back]");
  if (!t) return;
  e.preventDefault();
  if (t.dataset.go) go(t.dataset.go);
  else if (t.dataset.listen) (S.playing === t.dataset.listen ? (audio.paused ? audio.play() : audio.pause()) : listen(t.dataset.listen));
  else if (t.dataset.more) { $(`#${t.dataset.more}`).classList.toggle("open"); t.textContent = t.textContent === "Read more" ? "Less" : "Read more"; }
  else if ("back" in t.dataset) back();
}
notes.addEventListener("click", onNotesClick);
card.addEventListener("click", onNotesClick);

// ---------- opening an artist ----------
async function openArtist(id) {
  if (S.artist?.id === id) return true;
  stop();
  let graph;
  try { graph = await DATA.graph(id); } catch { location.hash = "#/"; return false; }
  const artist = graph.artist;
  Object.assign(S, { artist, graph, focus: null, hover: null, lit: null, history: [], byId: new Map(), adj: new Map(), sig: null,
                     album: undefined, mapLinks: null, mapPos: new Map(), covers: new Map() });
  for (const n of graph.nodes) { S.byId.set(n.id, n); S.adj.set(n.id, []); }
  for (const e of graph.edges) {
    S.adj.get(e.source).push({ other: e.target, link: e });
    S.adj.get(e.target).push({ other: e.source, link: e });
  }
  S.mapLinks = albumLinks();
  document.body.classList.add("showing");
  const img = $("#portrait");
  img.src = DATA.portrait(id); img.alt = `1-bit portrait of ${artist.name}`;
  $("#artist-name").textContent = artist.name;
  const count = (k) => graph.nodes.filter((n) => n.kind === k && !n.external).length;
  $("#artist-meta").textContent = `${releases()} · ${count("song")} songs · ${count("person")} collaborators`;
  document.title = `${artist.name} · Kaarvaan`;
  return true;
}

async function route() {
  const [, artistId, nodeId] = location.hash.match(/^#\/([^/]*)\/?(.*)$/) ?? [];
  if (!artistId) {
    stop(); S.artist = null; document.body.classList.remove("showing"); document.title = "Kaarvaan";
    $("#q").value = ""; if (!mobile()) $("#q").focus(); return;
  }
  if (!(await openArtist(artistId))) return;
  const n = S.byId.get(decodeURIComponent(nodeId || ""));
  // which view: an album opens itself, a song opens its album, a person stays where you are
  const [album, song] = !n ? [null, null] : n.kind === "album" ? [n.id, null]
    : n.kind === "song" ? [homeOf(n) ?? S.album ?? null, n.id] : [S.album ?? null, S.song];
  if (album !== S.album || song !== S.song) showView(album, song);
  if (n?.kind === "person") focus(n.id);
}
addEventListener("hashchange", route);

// ---------- search ----------
DATA.artists().then((list) => {      // no index on the landing page: just one name to try
  const a = list.filter((a) => a.ready)[Math.floor(Math.random() * list.filter((a) => a.ready).length)];
  if (a) $("#try").innerHTML = `try <a href="#/${esc(a.id)}">${esc(a.name.toLowerCase())}</a>`;
}).catch(() => {});

// the static copy's search: src/linernotes/search (normalize, fuzzy, index) line for line, so both find the same
const plain = (s) => s.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").replace(/\./g, "").replace(/[^\p{L}\p{N}_\s]/gu, " ").trim().split(/\s+/).join(" ");
function likeness(a, b) {                  // 1 = same, 0 = nothing in common (edit distance / longer length)
  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const cur = [i];
    for (let j = 1; j <= b.length; j++) cur.push(Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] !== b[j - 1])));
    prev = cur;
  }
  return 1 - prev[b.length] / Math.max(a.length, b.length, 1);
}
function score(query, name) {
  if (query === name) return 1;
  const words = name.split(" "), later = words.slice(1).find((w) => w.startsWith(query));
  const prefix = name.startsWith(query) ? 0.5 + 0.5 * query.length / name.length : later ? 0.4 + 0.4 * query.length / later.length : 0;
  return Math.max(prefix, 0.8 * Math.max(...words.map((w) => likeness(query, w))), 0.6 * likeness(query, name));
}
function find(text, artists) {
  const query = plain(text);
  if (!query) return [];
  return artists.map((a) => [a.name, ...a.aliases].filter(plain).map((matched) => ({ id: a.id, name: a.name, matched, score: score(query, plain(matched)) }))
    .reduce((best, m) => (m.score > best.score ? m : best))).filter((m) => m.score >= 0.35)
    .sort((a, b) => b.score - a.score || a.matched.length - b.matched.length || (a.matched.toLowerCase() < b.matched.toLowerCase() ? -1 : 1)).slice(0, 8);
}

const q = $("#q"), results = $("#results");
let sel = -1, items = [], timer;
q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(suggest, 120); });
async function suggest() {
  const text = q.value.trim();
  if (!text) return close();
  items = await DATA.search(text).catch(() => []);
  sel = items.length ? 0 : -1;
  results.innerHTML = items.length ? items.map((m, i) => `<li role="option" id="r${i}" aria-selected="${i === sel}" data-id="${esc(m.id)}">
      <span>${esc(m.name)}</span>${m.matched !== m.name ? `<span class="alias">${esc(m.matched)}</span>` : ""}</li>`).join("")
    : `<li class="empty">No artist matches “${esc(text)}”</li>`;
  results.hidden = false; results.scrollTop = 0;
  results.style.maxHeight = `${(innerHeight - results.getBoundingClientRect().top) / (results.currentCSSZoom ?? 1) - 8}px`;   // long lists scroll, not run off the page
  q.parentElement.setAttribute("aria-expanded", "true");
}
function close() { results.hidden = true; items = []; sel = -1; q.parentElement.setAttribute("aria-expanded", "false"); }
function pick(i) { const m = items[i]; if (!m) return; close(); q.value = ""; q.blur(); location.hash = `#/${m.id}`; }
q.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault(); if (!items.length) return;
    sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    results.querySelectorAll("li").forEach((li, i) => li.setAttribute("aria-selected", i === sel));
    results.children[sel].scrollIntoView({ block: "nearest" });
    q.setAttribute("aria-activedescendant", `r${sel}`);
  } else if (e.key === "Enter") { e.preventDefault(); pick(Math.max(sel, 0)); }
  else if (e.key === "Escape") { q.value = ""; close(); q.blur(); }
});
results.addEventListener("mousedown", (e) => { e.preventDefault(); const li = e.target.closest("li[data-id]"); if (li) { pick(items.findIndex((m) => m.id === li.dataset.id)); } });
q.addEventListener("blur", () => setTimeout(close, 100));

addEventListener("keydown", (e) => {
  const slider = e.target.id === "vol";      // the slider handles its own arrow keys
  if (!slider && e.target.matches("input, textarea")) return;
  if (e.key === "/") { e.preventDefault(); q.focus(); }
  else if (e.key === "Escape") back();
  else if (!S.artist) return;
  else if (e.key === " " && S.playing) { e.preventDefault(); audio.paused ? audio.play() : audio.pause(); }
  else if (e.key.toLowerCase() === "n" && S.playing) advance();
  else if (e.key.toLowerCase() === "m" && S.playing) toggleMute();
  else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && S.playing && !slider) { e.preventDefault(); setVolume(vol + (e.key === "ArrowUp" ? 0.1 : -0.1)); }
});

route();

window.LN = { S, fg };   // console handle: modules keep their names private
