/* Liner Notes web app. No build step: plain JS + force-graph (canvas, d3-force) from a CDN.
 *
 * Interaction model (borrowed from wave.fm, adapted to sourced credits):
 *   hover        peek: label types in, the node's connections light up
 *   click        read: the notes column shows it, the camera frames it (and what's playing)
 *   double-click listen: the 30 s preview plays; an arrow fills toward the next song
 *   while playing, clicking a connected song makes it the next one (your pick beats autoplay)
 *   Esc back · Space pause · N next · / search
 */
"use strict";

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path) => {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
};
const idOf = (x) => (typeof x === "object" ? x.id : x);
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
const MOVE = reduced ? 0 : 900;          // camera glide, ms

const TYPES = {
  on_album:    { dist: 16, strength: 0.9,  alpha: 0.24, dash: [] },
  produced_by: { dist: 46, strength: 0.12, alpha: 0.13, dash: [4, 3] },
  featuring:   { dist: 46, strength: 0.12, alpha: 0.13, dash: [5, 2, 1, 2] },
  samples:     { dist: 34, strength: 0.3,  alpha: 0.55, dash: [1, 2.5] },
};
const ROLE = { produced_by: "produced by", featuring: "featuring" };

const S = {
  artist: null, graph: null, byId: new Map(), adj: new Map(),
  focus: null, hover: null, hoverAt: 0, lit: null,
  playing: null, next: null, mine: false, history: [], progress: 0,
  cache: new Map(),
};
const once = (key, fn) => (S.cache.has(key) ? S.cache.get(key) : S.cache.set(key, fn().catch((e) => { S.cache.delete(key); throw e; })).get(key));

// ---------- colours come from CSS, so dark mode is one stylesheet change ----------
let C = {};
function readColors() {
  const cs = getComputedStyle(document.documentElement);
  C = { paper: cs.getPropertyValue("--paper").trim(), ink: cs.getPropertyValue("--ink").trim(), spot: cs.getPropertyValue("--spot").trim() };
}
readColors();
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", readColors);

// ---------- the graph ----------
const fg = new ForceGraph($("#graph"))
  .backgroundColor("rgba(0,0,0,0)")
  .autoPauseRedraw(false)               // the arrow, the pulse and the typing labels animate
  .minZoom(0.2).maxZoom(6)
  .cooldownTicks(400).warmupTicks(30).d3VelocityDecay(0.32)
  .nodeCanvasObjectMode(() => "replace").nodeCanvasObject(drawNode)
  .nodePointerAreaPaint(paintHit)
  .linkCanvasObjectMode(() => "replace").linkCanvasObject(drawLink)
  .linkHoverPrecision(5)
  .onNodeHover((n) => { if (n) $("#tip").hidden = true; S.hover = n?.id ?? null; S.hoverAt = performance.now(); relight(); $("#graph").style.cursor = n ? "pointer" : ""; })
  .onLinkHover(showTip)
  .onNodeClick(onNodeClick)
  .onBackgroundClick(() => back())
  .onRenderFramePre(() => { S.placed = []; })
  .onRenderFramePost(drawOverlay)
  .onEngineStop(() => { if (S.firstFit) { S.firstFit = false; fg.zoomToFit(MOVE, 64); } });

fg.d3Force("link").distance((l) => TYPES[l.type].dist).strength((l) => TYPES[l.type].strength);
fg.d3Force("charge").strength((n) => (n.kind === "album" ? -240 : n.kind === "person" ? -30 - 3 * Math.min(n.degree, 25) : -24)).distanceMax(420);

new ResizeObserver(([e]) => fg.width(e.contentRect.width).height(e.contentRect.height)).observe($("#graph"));

function radius(n) {
  if (n.kind === "album") return 6;
  if (n.kind === "person") return 1.6 + Math.sqrt(n.degree) * 0.75;
  return n.external ? 2 : 2.2 + Math.min(n.degree, 10) * 0.16;
}

function relight() {
  const centre = [S.hover, S.focus].filter(Boolean);
  if (!centre.length) { S.lit = null; return; }
  S.lit = new Set(centre);
  for (const id of centre) for (const { other } of S.adj.get(id) ?? []) S.lit.add(other);
}

function drawLink(l, ctx, k) {
  const a = l.source, b = l.target, t = TYPES[l.type];
  if (a.x == null || b.x == null) return;
  const on = [S.hover, S.focus].some((c) => c && (c === a.id || c === b.id));
  ctx.globalAlpha = S.lit ? (on ? 0.9 : t.alpha * 0.3) : t.alpha;
  ctx.strokeStyle = C.ink;
  ctx.lineWidth = (on ? 1.3 : 1) / k;
  ctx.setLineDash(t.dash.map((d) => d / k));
  ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
  ctx.setLineDash([]); ctx.globalAlpha = 1;
}

function drawNode(n, ctx, k) {
  const r = radius(n);
  const dim = S.lit && !S.lit.has(n.id);
  const playing = n.id === S.playing, next = n.id === S.next, focus = n.id === S.focus;
  ctx.globalAlpha = dim ? 0.16 : 1;
  ctx.lineWidth = (focus ? 2 : 1.1) / k;
  ctx.strokeStyle = C.ink; ctx.fillStyle = C.ink;

  if (n.kind === "person") {
    ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, 2 * Math.PI);
    ctx.fillStyle = C.paper; ctx.fill(); ctx.stroke();
  } else if (n.kind === "album") {
    ctx.fillRect(n.x - r, n.y - r, 2 * r, 2 * r);
    ctx.strokeStyle = C.paper; ctx.lineWidth = 1 / k;
    ctx.strokeRect(n.x - r + 1.6, n.y - r + 1.6, 2 * r - 3.2, 2 * r - 3.2);   // inner rule: a record sleeve
  } else if (n.external) {
    ctx.fillStyle = C.paper; ctx.fillRect(n.x - r, n.y - r, 2 * r, 2 * r); ctx.strokeRect(n.x - r, n.y - r, 2 * r, 2 * r);
  } else {
    ctx.fillStyle = playing ? C.spot : C.ink;
    ctx.fillRect(n.x - r, n.y - r, 2 * r, 2 * r);
  }
  if (focus && n.kind === "song") { ctx.strokeRect(n.x - r - 2 / k, n.y - r - 2 / k, 2 * r + 4 / k, 2 * r + 4 / k); }

  if (playing) {                         // a ring that breathes while the preview plays
    const t = reduced ? 0.5 : (performance.now() % 1600) / 1600;
    ctx.strokeStyle = C.spot; ctx.lineWidth = 1.2 / k; ctx.globalAlpha = 1 - t;
    ctx.beginPath(); ctx.arc(n.x, n.y, r + 2 + t * 8, 0, 2 * Math.PI); ctx.stroke(); ctx.globalAlpha = 1;
  }
  if (next) cropMarks(ctx, n.x, n.y, r + 3.5, k);

  const text = label(n, k);
  if (text) drawLabel(ctx, n, r, k, text);
  ctx.globalAlpha = 1;
}

function cropMarks(ctx, x, y, g, k) {      // printer's crop marks: our target brackets
  const m = 4 / k;
  ctx.strokeStyle = C.ink; ctx.lineWidth = 1.2 / k; ctx.globalAlpha = 1;
  ctx.beginPath();
  for (const [sx, sy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
    ctx.moveTo(x + sx * g, y + sy * (g - m)); ctx.lineTo(x + sx * g, y + sy * g); ctx.lineTo(x + sx * (g - m), y + sy * g);
  }
  ctx.stroke();
}

function label(n, k) {
  const special = n.id === S.hover || n.id === S.focus || n.id === S.playing || n.id === S.next;
  const near = S.lit && S.lit.has(n.id) && S.lit.size <= 60;
  if (n.kind === "album") return k > 0.28 || special ? `${n.label}${n.year ? ` · ${n.year}` : ""}` : "";
  if (special || near) return n.label;
  if (n.kind === "person" && n.degree >= 8 && k > 1.1) return n.label;
  if (n.kind === "song" && k > 3.2 && !S.lit) return n.label;
  return "";
}

function drawLabel(ctx, n, r, k, text) {
  if (n.id === S.hover && !reduced) {      // types in over ~160 ms
    const shown = Math.ceil(text.length * Math.min(1, (performance.now() - S.hoverAt) / 160));
    text = text.slice(0, shown);
  }
  const px = n.kind === "person" ? 9.5 : 12;
  ctx.font = n.kind === "person" ? `500 ${px / k}px "IBM Plex Mono", monospace`
    : `${n.kind === "album" ? "italic " : ""}${px / k}px Newsreader, Georgia, serif`;
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  const t = n.kind === "person" ? text.toUpperCase() : text;
  const y = n.y + r + 3 / k;
  const w = ctx.measureText(t).width, h = (px + 2) / k, box = [n.x - w / 2, y, n.x + w / 2, y + h];
  const special = n.id === S.hover || n.id === S.focus || n.id === S.playing || n.id === S.next;
  // ponytail: O(labels^2) per frame; fine for the few dozen labels shown at once
  if (!special && S.placed.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) return;
  S.placed.push(box);
  ctx.lineJoin = "round"; ctx.lineWidth = 3.5 / k; ctx.strokeStyle = C.paper; ctx.strokeText(t, n.x, y);
  ctx.fillStyle = n.id === S.playing ? C.spot : C.ink; ctx.fillText(t, n.x, y);
}

function paintHit(n, color, ctx, k) {
  ctx.fillStyle = color;
  ctx.beginPath(); ctx.arc(n.x, n.y, Math.max(radius(n), 7 / k), 0, 2 * Math.PI); ctx.fill();
}

// the travel line: playing -> (via hub) -> next, filled by the preview's progress
function drawOverlay(ctx, k) {
  if (!S.playing || !S.next) return;
  const pts = [S.playing, S.nextVia, S.next].filter(Boolean).map((id) => S.byId.get(id)).filter((n) => n?.x != null);
  if (pts.length < 2) return;
  const segs = []; let total = 0;
  for (let i = 1; i < pts.length; i++) { const d = Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y); segs.push(d); total += d; }
  ctx.globalAlpha = 0.5; ctx.strokeStyle = C.ink; ctx.lineWidth = 1 / k; ctx.setLineDash([2 / k, 3 / k]);
  ctx.beginPath(); ctx.moveTo(pts[0].x, pts[0].y); pts.slice(1).forEach((p) => ctx.lineTo(p.x, p.y)); ctx.stroke();
  ctx.setLineDash([]); ctx.globalAlpha = 1;

  let left = total * S.progress, x = pts[0].x, y = pts[0].y, ang = 0;
  ctx.strokeStyle = C.spot; ctx.lineWidth = 2 / k; ctx.beginPath(); ctx.moveTo(x, y);
  for (let i = 1; i < pts.length && left > 0; i++) {
    const f = Math.min(1, left / segs[i - 1]);
    ang = Math.atan2(pts[i].y - pts[i - 1].y, pts[i].x - pts[i - 1].x);
    x = pts[i - 1].x + (pts[i].x - pts[i - 1].x) * f; y = pts[i - 1].y + (pts[i].y - pts[i - 1].y) * f;
    ctx.lineTo(x, y); left -= segs[i - 1];
  }
  ctx.stroke();
  if (S.progress > 0 && S.progress < 1) {
    const a = 5 / k;
    ctx.fillStyle = C.spot; ctx.beginPath();
    ctx.moveTo(x + Math.cos(ang) * a, y + Math.sin(ang) * a);
    ctx.lineTo(x + Math.cos(ang + 2.5) * a, y + Math.sin(ang + 2.5) * a);
    ctx.lineTo(x + Math.cos(ang - 2.5) * a, y + Math.sin(ang - 2.5) * a);
    ctx.fill();
  }
}

// ---------- camera ----------
function frame(ids, pad = 90) {
  S.firstFit = false;
  const set = new Set(ids.filter(Boolean));
  if (set.size === 1) {                    // one node: centre it with its neighbours in view
    const [id] = set;
    for (const { other } of S.adj.get(id) ?? []) set.add(other);
  }
  fg.zoomToFit(MOVE, pad, (n) => set.has(n.id));
}

// ---------- edge tooltip ----------
let mouse = { x: 0, y: 0 };
$("#graph").addEventListener("pointermove", (e) => {
  const b = $("#graph").getBoundingClientRect(); mouse = { x: e.clientX - b.left, y: e.clientY - b.top };
  const tip = $("#tip"); if (!tip.hidden) { tip.style.left = `${mouse.x + 14}px`; tip.style.top = `${mouse.y + 14}px`; }
});
function showTip(l) {
  const tip = $("#tip");
  if (!l || S.hover) { tip.hidden = true; return; }
  tip.innerHTML = `${esc(l.reason)}<br><span class="src">source: MusicBrainz</span>`;
  tip.style.left = `${mouse.x + 14}px`; tip.style.top = `${mouse.y + 14}px`; tip.hidden = false;
}

// ---------- clicks ----------
let lastClick = { id: null, t: 0 };
function onNodeClick(n) {
  const now = performance.now(), dbl = lastClick.id === n.id && now - lastClick.t < 350;
  lastClick = { id: n.id, t: now };
  if (dbl) { listen(n.id); return; }
  if (S.playing && n.kind === "song" && n.id !== S.playing) {
    const c = candidates(S.playing).find((c) => c.id === n.id);
    if (c) setNext(c, true);               // wave.fm's manual override: a connected song becomes next
  }
  focus(n.id);
}

function focus(id, { move = true } = {}) {
  S.focus = id; relight();
  history.replaceState(null, "", `#/${S.artist.id}/${encodeURIComponent(id)}`);
  if (move) frame(S.playing && S.playing !== id ? [id, S.playing] : [id]);
  renderNotes(id);
}

function back() {
  if (!S.focus) return;
  S.focus = null; relight();
  history.replaceState(null, "", `#/${S.artist.id}`);
  if (S.playing) { frame([S.playing, S.next, S.nextVia]); renderNotes(S.playing); } else { fg.zoomToFit(MOVE, 48); renderArtist(); }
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
  if (c) once(`p:${c.id}`, () => api(`/api/songs/${encodeURIComponent(c.id)}/preview`)).catch(() => {});  // warm it up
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
  try { p = await once(`p:${id}`, () => api(`/api/songs/${encodeURIComponent(id)}/preview`)); } catch { p = null; }
  if (!p?.preview_url) {
    flash(`No Deezer preview for “${n.label}”`);
    if (auto) { S.history.push(id); advance(); }
    return;
  }
  S.playing = id; S.progress = 0; S.history.push(id);
  audio.src = p.preview_url;
  audio.play().catch(() => flash("The browser blocked playback. Press play."));
  setNext(candidates(id)[0]);
  if (!S.focus || auto) { if (auto && S.focus) { S.focus = null; relight(); } frame([id, S.next, S.nextVia]); renderNotes(id); }
  if (S.focus === id) renderNotes(id);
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
audio.addEventListener("error", () => { if (S.playing) { flash("That preview didn't load"); setTimeout(advance, 1200); } });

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
$("#deck-play").onclick = () => (audio.paused ? audio.play() : audio.pause());
$("#deck-skip").onclick = advance;

let flashTimer;
function flash(msg) {
  const d = $("#deck"); d.hidden = false;
  $("#deck-next").textContent = msg;
  clearTimeout(flashTimer); flashTimer = setTimeout(deck, 2600);
}

// ---------- notes column ----------
const notes = $("#notes");

function renderArtist() {
  const g = S.graph, albums = g.nodes.filter((n) => n.kind === "album").sort((a, b) => (a.year ?? "").localeCompare(b.year ?? ""));
  const people = g.nodes.filter((n) => n.kind === "person").sort((a, b) => b.degree - a.degree).slice(0, 8);
  notes.innerHTML = `
    <section><h3 class="label">Albums</h3><ol class="tracklist">${albums.map((a) =>
      `<li><span class="n">${esc((a.year ?? "").slice(2) || "—")}</span><button data-go="${esc(a.id)}">${esc(a.label)}</button><span class="c">${a.degree}</span></li>`).join("")}</ol></section>
    <section><h3 class="label">Most credited</h3><ol class="tracklist">${people.map((p) =>
      `<li><span class="n">·</span><button data-go="${esc(p.id)}">${esc(p.label)}</button><span class="c">${p.degree} songs</span></li>`).join("")}</ol></section>
    <section><p class="empty-note">Click any song to read its notes. Double-click to hear it.</p></section>`;
}

async function renderNotes(id) {
  const n = S.byId.get(id);
  if (!n) return renderArtist();
  notes.innerHTML = `<button class="back" data-back>← ${esc(S.artist.name)}</button><div class="skeleton w80"></div><div class="skeleton"></div><div class="skeleton w60"></div>`;
  if (n.kind === "song") return renderSong(id);
  renderHub(n);
}

function renderHub(n) {
  const rows = (S.adj.get(n.id) ?? []).map(({ other, link }) => ({ s: S.byId.get(other), link })).filter((r) => r.s.kind === "song");
  const mbid = n.id.split(":")[1];
  if (n.kind === "album") {
    rows.sort((a, b) => (a.s.position ?? 99) - (b.s.position ?? 99));
    notes.innerHTML = `<button class="back" data-back>← ${esc(S.artist.name)}</button>
      <section class="song-head" style="grid-template-columns:1fr"><div><p class="kicker">Album${n.year ? ` · ${esc(n.year)}` : ""}</p><h3>${esc(n.label)}</h3>
      <div class="listen"><button class="round" data-listen="${esc(n.id)}" aria-label="Listen from track 1"></button>listen from track 1</div></div></section>
      <section><ol class="tracklist">${rows.map(({ s }) => `<li><span class="n">${s.position ?? ""}</span><button data-go="${esc(s.id)}">${esc(s.label)}</button><span class="c">${s.preview ? "♪" : ""}</span></li>`).join("")}</ol></section>
      <section><h3 class="label">Source</h3><ol class="footnotes"><li><span>1</span><span>MusicBrainz release group · CC0 · <a href="https://musicbrainz.org/release-group/${esc(mbid)}" target="_blank" rel="noopener">view ↗</a></span></li></ol></section>`;
    return;
  }
  const by = {};
  for (const r of rows) (by[r.link.type] ??= []).push(r.s);
  notes.innerHTML = `<button class="back" data-back>← ${esc(S.artist.name)}</button>
    <section class="song-head" style="grid-template-columns:1fr"><div><p class="kicker">${Object.entries(by).map(([t, l]) => `${t === "produced_by" ? "Producer" : t === "featuring" ? "Featured" : esc(t)} · ${l.length} song${l.length > 1 ? "s" : ""}`).join(" · ")}</p><h3>${esc(n.label)}</h3>
    <p class="by">On ${rows.length} of ${esc(S.artist.name)}’s songs</p></div></section>
    ${Object.entries(by).map(([t, list]) => `<section><h3 class="label">${t === "produced_by" ? "Produced" : t === "featuring" ? "Featured on" : esc(t)}</h3><ol class="tracklist">${
      list.sort((a, b) => (a.album ?? "").localeCompare(b.album ?? "") || (a.position ?? 0) - (b.position ?? 0)).map((s) =>
        `<li><span class="n">${s.preview ? "♪" : ""}</span><button data-go="${esc(s.id)}">${esc(s.label)}</button><span class="c">${esc(s.album ?? "")}</span></li>`).join("")}</ol></section>`).join("")}
    <section><h3 class="label">Source</h3><ol class="footnotes"><li><span>1</span><span>MusicBrainz artist · CC0 · <a href="https://musicbrainz.org/artist/${esc(mbid)}" target="_blank" rel="noopener">view ↗</a></span></li></ol></section>`;
}

async function renderSong(id) {
  let song;
  try { song = await once(`s:${id}`, () => api(`/api/songs/${encodeURIComponent(id)}`)); }
  catch { notes.innerHTML = `<button class="back" data-back>← back</button><p class="empty-note">Couldn't load this song.</p>`; return; }
  if (S.focus !== id && S.playing !== id) return;            // the user moved on while we waited

  const fn = new Map();                                       // source id -> footnote number
  const cite = (sids) => `<sup class="fn">${sids.map((sid) => { if (!fn.has(sid)) fn.set(sid, fn.size + 1); return `<a href="" data-fn="${fn.get(sid)}">${fn.get(sid)}</a>`; }).join(",")}</sup>`;
  const chip = (c) => `<span class="nw">${S.byId.has(c.id) ? `<button class="chip${S.byId.get(c.id).external ? " ext" : ""}" data-go="${esc(c.id)}">${esc(c.name)}</button>` : esc(c.name)}${cite(c.sources)}</span>`;

  const album = song.albums[0];
  const kicker = [song.position && `Track ${song.position}`, album && `<button class="chip" data-go="${esc(album.id)}">${esc(album.title)}</button>${cite(album.sources)}`, album?.year].filter(Boolean).join(" · ");
  const byline = song.credits.by.map((c) => esc(c.name)).join(" & ") + (song.credits.featuring.length ? ` feat. ${song.credits.featuring.map((c) => esc(c.name)).join(", ")}` : "");
  const rows = [["Produced by", "produced_by"], ["Featuring", "featuring"], ["Samples", "samples"], ["Sampled by", "sampled_by"]]
    .filter(([, k]) => song.credits[k].length)
    .map(([label, k]) => `<dt>${label}</dt><dd>${song.credits[k].map(chip).join(", ")}</dd>`).join("");
  const mins = song.length_ms ? `${Math.floor(song.length_ms / 60000)}:${String(Math.round(song.length_ms / 1000) % 60).padStart(2, "0")}` : "";

  notes.innerHTML = `<button class="back" data-back>← ${esc(S.artist.name)}</button>
    <section class="song-head">
      <img class="cover" alt="" width="104" height="104" src="/api/songs/${encodeURIComponent(id)}/art.png?w=104" onerror="this.style.visibility='hidden'">
      <div><p class="kicker">${kicker}</p><h3>${esc(song.title)}</h3><p class="by">${byline}${mins ? ` · ${mins}` : ""}</p></div>
    </section>
    <div class="listen" id="listen"><button class="round" data-listen="${esc(id)}" data-id="${esc(id)}" aria-label="Play preview"></button><span id="listen-text">looking for a preview…</span></div>
    ${rows ? `<section style="margin-top:14px"><h3 class="label">Credits</h3><dl class="credits">${rows}</dl></section>` : ""}
    <section id="about"><h3 class="label">About this song</h3><div class="skeleton w80"></div><div class="skeleton"></div><div class="skeleton w60"></div></section>
    <section><h3 class="label">Notes</h3><ol class="footnotes" id="fns"></ol></section>`;

  const renderFootnotes = (extra = "") => {
    $("#fns").innerHTML = [...fn].map(([sid, num]) => {
      const s = song.sources[sid], kind = s.url.includes("/release/") ? "release" : "recording";
      return `<li id="fn-${num}"><span>${num}</span><span>MusicBrainz ${kind} · ${esc(s.license)} · ${esc(s.fetched)} · <a href="${esc(s.url)}" target="_blank" rel="noopener">view ↗</a></span></li>`;
    }).join("") + extra;
  };
  renderFootnotes();
  deck();

  once(`p:${id}`, () => api(`/api/songs/${encodeURIComponent(id)}/preview`)).then((p) => {
    const t = $("#listen-text"); if (!t) return;
    t.innerHTML = p.preview_url ? `30-second preview · <a href="${esc(p.deezer_url)}" target="_blank" rel="noopener">Deezer ↗</a>` : "No preview on Deezer";
    if (!p.preview_url) $("#listen .round").disabled = true;
  }).catch(() => { const t = $("#listen-text"); if (t) t.textContent = "Deezer didn't answer"; });

  let a;
  try { a = await once(`a:${id}`, () => api(`/api/songs/${encodeURIComponent(id)}/about`)); } catch { a = { status: "error" }; }
  const box = $("#about"); if (!box || (S.focus !== id && S.playing !== id)) return;
  const msg = {
    no_token: `Genius notes need a free Genius API token. Make one at <a href="https://genius.com/api-clients" target="_blank" rel="noopener">genius.com/api-clients</a>, put <code>GENIUS_ACCESS_TOKEN=…</code> in a <code>.env</code> file next to <code>pyproject.toml</code>, and restart the server.`,
    bad_token: "Genius rejected the token in .env.",
    not_found: "Genius has no page for this song yet.",
    error: "Couldn't reach Genius. Try again in a moment.",
  }[a.status];
  if (msg) { box.innerHTML = `<h3 class="label">About this song</h3><p class="empty-note">${msg}</p>`; return; }

  const gnum = fn.size + 1;
  const gcite = `<sup class="fn"><a href="" data-fn="${gnum}">${gnum}</a></sup>`;
  const about = a.about ? `<p class="prose clamp" id="about-text">${esc(a.about.text)}${gcite}</p>
      <button class="more" data-more="about-text">Read more</button>
      <div class="byline">${a.about.verified ? `<span class="badge verified">Verified by artist</span>` : `<span>Written by Genius contributors</span>`}</div>`
    : `<p class="empty-note">No one has written about this song on Genius yet.</p>`;
  const notesHtml = a.annotations.length ? `<h3 class="label" style="margin-top:18px">From the annotations</h3>${a.annotations.map((x, i) => `
      <div class="annotation"><p class="prose clamp" id="ann-${i}">${esc(x.text)}</p>
      <div class="byline">${x.verified ? `<span class="badge verified">Verified</span>` : `<span>▲ ${x.votes}</span>`}<a href="${esc(x.url)}" target="_blank" rel="noopener">on Genius ↗</a></div></div>`).join("")}` : "";
  box.innerHTML = `<h3 class="label">About this song</h3>${about}${notesHtml}`;
  renderFootnotes(`<li id="fn-${gnum}"><span>${gnum}</span><span>Genius · ${esc(a.license)} · <a href="${esc(a.url)}" target="_blank" rel="noopener">song page ↗</a></span></li>`);
  box.querySelectorAll(".clamp").forEach((p) => { const m = p.nextElementSibling; if (m?.dataset.more && p.scrollHeight <= p.clientHeight + 2) m.remove(); });
}

notes.addEventListener("click", (e) => {
  const t = e.target.closest("[data-go],[data-listen],[data-fn],[data-more],[data-back]");
  if (!t) return;
  e.preventDefault();
  if (t.dataset.go) focus(t.dataset.go);
  else if (t.dataset.listen) (S.playing === t.dataset.listen ? (audio.paused ? audio.play() : audio.pause()) : listen(t.dataset.listen));
  else if (t.dataset.fn) { const li = $(`#fn-${t.dataset.fn}`); li?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" }); li?.animate?.([{ color: C.spot }, { color: "" }], 1400); }
  else if (t.dataset.more) { $(`#${t.dataset.more}`).classList.toggle("open"); t.textContent = t.textContent === "Read more" ? "Less" : "Read more"; }
  else if ("back" in t.dataset) back();
});

// ---------- opening an artist ----------
async function openArtist(id) {
  if (S.artist?.id === id) return true;
  stop();
  let artist, graph;
  try { [artist, graph] = await Promise.all([api(`/api/artists/${id}`), api(`/api/artists/${id}/graph`)]); }
  catch { location.hash = "#/"; return false; }
  Object.assign(S, { artist, graph, focus: null, hover: null, lit: null, history: [], byId: new Map(), adj: new Map(), firstFit: true });
  for (const n of graph.nodes) { S.byId.set(n.id, n); S.adj.set(n.id, []); }
  for (const e of graph.edges) {
    S.adj.get(e.source).push({ other: e.target, link: e });
    S.adj.get(e.target).push({ other: e.source, link: e });
  }
  document.body.classList.add("showing");
  const img = $("#portrait");
  img.src = `/api/artists/${id}/portrait.png?w=160&h=192`; img.alt = `1-bit portrait of ${artist.name}`;
  $("#artist-name").textContent = artist.name;
  const count = (k) => graph.nodes.filter((n) => n.kind === k && !n.external).length;
  $("#artist-meta").textContent = `${count("album")} albums · ${count("song")} songs · ${count("person")} collaborators`;
  document.title = `${artist.name} · Liner Notes`;
  fg.graphData({ nodes: graph.nodes, links: graph.edges });
  setTimeout(() => { if (S.firstFit && !S.focus) fg.zoomToFit(MOVE, 64); }, 1200);   // early fit; again when it settles
  renderArtist();
  return true;
}

async function route() {
  const [, artistId, nodeId] = location.hash.match(/^#\/([^/]*)\/?(.*)$/) ?? [];
  if (!artistId) {
    stop(); S.artist = null; document.body.classList.remove("showing"); document.title = "Liner Notes";
    $("#q").value = ""; return;
  }
  if (!(await openArtist(artistId))) return;
  const node = decodeURIComponent(nodeId || "");
  if (node && S.byId.has(node)) setTimeout(() => focus(node), 300);   // let the layout breathe first
}
addEventListener("hashchange", route);

// ---------- contents + search ----------
api("/api/artists").then((list) => {
  $("#index").innerHTML = list.map((a) => `<li><a href="#/${esc(a.id)}"${a.ready ? "" : ' aria-disabled="true"'}>${esc(a.name)}</a></li>`).join("");
});

const q = $("#q"), results = $("#results");
let sel = -1, items = [], timer;
q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(suggest, 120); });
async function suggest() {
  const text = q.value.trim();
  if (!text) return close();
  items = await api(`/api/search?q=${encodeURIComponent(text)}`).catch(() => []);
  sel = items.length ? 0 : -1;
  results.innerHTML = items.length ? items.map((m, i) => `<li role="option" id="r${i}" aria-selected="${i === sel}" data-id="${esc(m.id)}">
      <span>${esc(m.name)}</span>${m.matched !== m.name ? `<span class="alias">${esc(m.matched)}</span>` : ""}</li>`).join("")
    : `<li class="empty">No artist matches “${esc(text)}”</li>`;
  results.hidden = false; q.parentElement.setAttribute("aria-expanded", "true");
}
function close() { results.hidden = true; items = []; sel = -1; q.parentElement.setAttribute("aria-expanded", "false"); }
function pick(i) { const m = items[i]; if (!m) return; close(); q.value = ""; q.blur(); location.hash = `#/${m.id}`; }
q.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault(); if (!items.length) return;
    sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    results.querySelectorAll("li").forEach((li, i) => li.setAttribute("aria-selected", i === sel));
    q.setAttribute("aria-activedescendant", `r${sel}`);
  } else if (e.key === "Enter") { e.preventDefault(); pick(Math.max(sel, 0)); }
  else if (e.key === "Escape") { q.value = ""; close(); q.blur(); }
});
results.addEventListener("mousedown", (e) => { const li = e.target.closest("li[data-id]"); if (li) { e.preventDefault(); pick(items.findIndex((m) => m.id === li.dataset.id)); } });
q.addEventListener("blur", () => setTimeout(close, 100));

addEventListener("keydown", (e) => {
  if (e.target.matches("input, textarea")) return;
  if (e.key === "/") { e.preventDefault(); q.focus(); }
  else if (e.key === "Escape") back();
  else if (!S.artist) return;
  else if (e.key === " " && S.playing) { e.preventDefault(); audio.paused ? audio.play() : audio.pause(); }
  else if (e.key.toLowerCase() === "n" && S.playing) advance();
});

route();
