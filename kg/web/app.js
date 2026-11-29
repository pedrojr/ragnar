"use strict";
// kg in the browser: draws the universe the server sends, lays it out by hash (the same input always gives
// the same picture, and a new file does not push the others), and blinks what each MCP call read.
// Nothing from the index, NATS or the MCP server is ever written as HTML: text goes through textContent.

// ---------- text ----------
let LANG = "en";
const T = (k, v) => {
  const s = (KG_TEXT[LANG] && KG_TEXT[LANG][k]) ?? KG_TEXT.en[k] ?? k;
  return v ? s.replace(/\{(\w+)\}/g, (_, x) => (v[x] ?? "")) : s;
};
const pickLang = (cfg) => {
  if (cfg === "en" || cfg === "pt-BR") return cfg;
  try { const v = localStorage.getItem("kg-lang"); if (v === "en" || v === "pt-BR") return v; } catch (e) { /* no storage */ }
  return (navigator.language || "en").toLowerCase().startsWith("pt") ? "pt-BR" : "en";
};

const OUT_C = [0.30, 0.64, 1.0], IN_C = [1.0, 0.37, 0.64]; // "uses" and "is used by"
const LV = { gal: .22, sys: 1.0 }; // zoom where the hover focus goes from repository to folder, and folder to file
const BG = [.02, .024, .047];
const MAXG = 120; // galaxies drawn: one uniform per galaxy, within the 256 vectors WebGL2 guarantees
const MAX_EDGES = 80000; // the heaviest links are drawn; focus still sees all of them

// ---------- utilities ----------
const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
function mulberry32(a) { return function () { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
function fnv(s) { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193); } return h >>> 0; }
const gaussOf = (r) => () => { let u = 0; while (!u) u = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * r()); };
const fmt = (n) => Number(n).toLocaleString(LANG);
const hex = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
function hsl(h, s, l) { s /= 100; l /= 100; const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
  const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1))); return [f(0) * 255, f(8) * 255, f(4) * 255]; }
const clock = (ms) => new Date(ms).toLocaleTimeString(LANG);
const T0 = performance.now();
const now = () => (performance.now() - T0) / 1000; // seconds since the page loaded: float32 keeps them exact
const ago = (t) => { const s = Math.max(0, Math.round(now() - t)); return s < 60 ? T("ago", { n: s }) : T("agoMin", { n: Math.round(s / 60) }); };
const clamp01 = (x) => Math.max(0, Math.min(1, x));
async function api(path, opts) {
  const r = await fetch(path, opts);
  if (r.status === 401) { showLogin(); throw new Error("login required"); }
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(body && body.error ? body.error : `${r.status}`);
  return body;
}

// ---------- language colours (ragnar language names) ----------
const LANG_COLOR = { python: "#7fb2ff", go: "#6fd3e8", java: "#ff9f45", kotlin: "#e58fff", scala: "#e0605e", csharp: "#8ee07a",
  javascript: "#ffe17a", typescript: "#5fe0c0", rust: "#ff9a6b", c: "#9fb6c9", cpp: "#9fb6c9", php: "#a3a8ff", ruby: "#ff6f7d",
  swift: "#ff8f50", delphi: "#ffb35c", bash: "#d0d0a0", sql: "#c995ff", markdown: "#aab4c3", text: "#aab4c3" };
const TABLE_C = "#c995ff";
const colorOf = (lang) => (LANG_COLOR[lang] ? hex(LANG_COLOR[lang]) : hsl(fnv(lang || "?") % 360, 55, 70));

// ---------- markup ----------
function markup() {
  document.title = T("title");
  document.documentElement.lang = LANG;
  document.body.insertAdjacentHTML("afterbegin", `
<div id="app">
  <aside id="side">
    <header><h1>kg <span></span></h1><p id="intro"></p></header>
    <nav>
      <button data-tab="terms" class="on"></button><button data-tab="ask"></button><button data-tab="activity"></button>
      <button data-tab="stats"></button><button data-tab="settings"></button>
    </nav>
    <section class="tab" id="tab-terms">
      <input type="text" id="q" autocomplete="off">
      <div class="row" style="margin-top:8px"><select id="qRepo"></select><select id="qKind"></select></div>
      <div class="meta" id="qMeta"></div>
      <ul class="res" id="qRes"></ul>
    </section>
    <section class="tab" id="tab-ask" hidden>
      <label class="f" for="askTool" id="askToolL"></label><select id="askTool"></select>
      <label class="f" for="askText" id="askLabel"></label><textarea id="askText"></textarea>
      <div id="askTargetBox" hidden><label class="f" for="askTarget" id="askTargetL"></label><input type="text" id="askTarget"></div>
      <div class="row" style="margin-top:8px"><select id="askRepo"></select><button class="btn" id="askGo" style="flex:0 0 auto"></button></div>
      <div class="meta" id="askMeta"></div>
      <div id="askRes"></div>
    </section>
    <section class="tab" id="tab-activity" hidden><div class="meta" id="actHint"></div><div id="actList"></div></section>
    <section class="tab" id="tab-stats" hidden>
      <div class="row"><select id="stWin"></select><select id="stRepo"></select></div>
      <div id="stBody"></div>
    </section>
    <section class="tab" id="tab-settings" hidden>
      <div class="set"><h3 data-t="blink"></h3>
        <div class="sl"><span data-t="seconds"></span><input type="range" id="ttl" min="1" max="120" step="1"><span id="ttlV"></span></div>
        <div class="meta" data-t="ttlHint"></div></div>
      <div class="set"><h3 data-t="links"></h3>
        <label class="ck"><input type="checkbox" id="showCross"> <span data-t="cross"></span></label>
        <label class="ck"><input type="checkbox" id="showIntra"> <span data-t="intra"></span></label>
        <label class="ck"><input type="checkbox" id="showSql"> <span data-t="sql"></span></label>
        <label class="ck"><input type="checkbox" id="showFlow"> <span data-t="flow"></span></label>
        <div class="sl"><span data-t="gain"></span><input type="range" id="edgeGain" min="0.2" max="3" step="0.05"><span id="edgeGainV"></span></div>
        <div class="meta" data-t="linksHint"></div></div>
      <div class="set"><h3 data-t="near"></h3>
        <div class="sl"><span data-t="sGal"></span><input type="range" id="sGal" min="0.2" max="3" step="0.05"><span id="sGalV"></span></div>
        <div class="sl"><span data-t="sSys"></span><input type="range" id="sSys" min="0.2" max="3" step="0.05"><span id="sSysV"></span></div>
        <div class="sl"><span data-t="sStar"></span><input type="range" id="sStar" min="0.2" max="3" step="0.05"><span id="sStarV"></span></div>
        <div class="sl"><span data-t="sPla"></span><input type="range" id="sPla" min="0.2" max="3" step="0.05"><span id="sPlaV"></span></div>
        <div class="sl"><span data-t="sNeb"></span><input type="range" id="sNeb" min="0.2" max="3" step="0.05"><span id="sNebV"></span></div></div>
      <div class="set"><h3 data-t="nearOne"></h3><select id="kGalSel"></select>
        <div class="sl"><span data-t="factor"></span><input type="range" id="kGal" min="0.2" max="3" step="0.05"><span id="kGalV"></span></div></div>
      <div class="set"><h3 data-t="show"></h3>
        <label class="ck"><input type="checkbox" id="showFolders"> <span data-t="showFolders"></span></label>
        <label class="ck"><input type="checkbox" id="showFiles"> <span data-t="showFiles"></span></label>
        <label class="ck"><input type="checkbox" id="showPlanets"> <span data-t="showPlanets"></span></label>
        <div class="row" style="margin-top:8px"><select id="langSel"><option value="en">English</option><option value="pt-BR">Português (Brasil)</option></select></div>
        <button class="btn ghost" id="reset" style="margin-top:10px"></button></div>
    </section>
    <section id="detail" hidden></section>
  </aside>
  <main id="stage">
    <canvas id="gl"></canvas><div id="labels"></div><div id="tooltip" hidden></div><div id="toast"></div>
    <div id="empty" hidden></div>
    <button id="toggleSide">☰</button><div id="legend"></div>
    <div id="ctl"><button id="zin">+</button><button id="zout">−</button><button id="zfit">⤢</button></div>
    <div id="status"></div>
  </main>
</div>`);
  $("aside header h1 span").textContent = T("sub");
  $("#intro").textContent = T("intro");
  for (const [tab, key] of [["terms", "tabTerms"], ["ask", "tabAsk"], ["activity", "tabActivity"], ["stats", "tabStats"], ["settings", "tabSettings"]])
    document.querySelector(`nav button[data-tab=${tab}]`).textContent = T(key);
  document.querySelectorAll("[data-t]").forEach((e) => (e.textContent = T(e.dataset.t)));
  $("#q").placeholder = T("qPlaceholder"); $("#qMeta").textContent = T("qHint");
  const kind = $("#qKind");
  for (const [v, k] of [["", "everything"], ["star", "kStar"], ["planet", "kPlanet"], ["system", "kSystem"], ["table", "kTable"]]) kind.append(new Option(T(k), v));
  $("#askToolL").textContent = T("tool"); $("#askTargetL").textContent = T("target"); $("#askGo").textContent = T("ask");
  for (const [v, k] of [["search_code", "toolSearch"], ["find_symbol", "toolSymbol"], ["find_references", "toolRefs"], ["trace_flow", "toolTrace"]]) $("#askTool").append(new Option(T(k), v));
  $("#actHint").textContent = T("actHint");
  for (const [v, k] of [["1", "h1"], ["24", "h24"], ["168", "d7"], ["720", "d30"]]) $("#stWin").append(new Option(T(k), v));
  $("#stWin").value = "24";
  $("#reset").textContent = T("reset");
  $("#zin").title = T("zin"); $("#zout").title = T("zout"); $("#zfit").title = T("zfit"); $("#toggleSide").title = T("toggle");
  $("#empty").textContent = T("empty");
  $("#langSel").value = LANG;
  $("#langSel").onchange = () => { try { localStorage.setItem("kg-lang", $("#langSel").value); } catch (e) { /* no storage */ } location.reload(); };
}

// ---------- settings (kg.toml defaults + localStorage) ----------
const DEFAULTS = { ttl: 10, sGal: 1, sSys: 1, sStar: 1, sPla: 1, sNeb: 1, kGal: {}, edgeGain: 1,
  showCross: true, showIntra: true, showSql: true, showFlow: true, showFolders: true, showFiles: true, showPlanets: true };
const STORE = "kg-settings-1";
const S = Object.assign({}, DEFAULTS);
const save = () => { try { localStorage.setItem(STORE, JSON.stringify(S)); } catch (e) { /* no storage */ } };

// ---------- the universe ----------
const DATA = new Map();  // repo -> galaxy JSON from /api/galaxy/<repo>
let XREFS = [];          // [src repo, src path, dst repo, dst path, weight]
const ETAGS = new Map(); // repo -> etag of the JSON in DATA
const CENTERS = new Map(); // repo -> [cx, cy]: a galaxy keeps its place across rebuilds
const G = [];          // galaxies
const NODES = [];      // folders, files, symbols and tables (folders are not drawn as points)
const DUST = [];       // decoration: dust, cores and the sky
const EDGES = [];      // drawn links {a, b, kind: 0 inside | 1 between repositories | 2 table}
const byKey = new Map(); // repo|path, repo|table|name -> node: how an MCP event finds what it read
let nextId = 1, STAR_RANK = [];
const bridges = [];

function addNode(n) { n.id = nextId++; NODES.push(n); if (n.key) byKey.set(n.key, n); return n; }

function buildGalaxy(d, gi) {
  const repo = d.repo, rnd = mulberry32(fnv("g|" + repo)), gauss = gaussOf(rnd);
  const g = { repo, hue: fnv(repo) % 360, gi, files: d.files.length, symbols: d.symbols.length, k: 1, commit: (d.commit || "").slice(0, 12),
    systems: [], arms: [], recent: [], outG: new Map(), inG: new Map(), intra: 0, langs: new Map() };
  g.R = 16 * Math.sqrt(Math.max(1, d.files.length)) + 140;
  // arms: one top folder per spiral arm, with an angle proportional to its files (plan, 6.4)
  const sysFiles = d.systems.map(() => []);
  d.files.forEach((f, i) => sysFiles[f[1]].push(i));
  const armOf = (s) => (s === "/" ? "/" : s.split("/")[0]);
  const armCount = new Map();
  d.systems.forEach((s, i) => armCount.set(armOf(s), (armCount.get(armOf(s)) || 0) + sysFiles[i].length));
  const arms = [...armCount.entries()].filter(([a]) => a !== "/").sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
  const total = Math.max(1, arms.reduce((s, a) => s + a[1], 0));
  let acc = 0; const twist = 2.4, armAt = new Map();
  for (const [arm, c] of arms) { const w = c / total; armAt.set(arm, { a: (acc + w / 2) * Math.PI * 2, w: w * Math.PI * 2 }); acc += w; }
  g.arms = armAt.size ? [...armAt.values()] : [{ a: 0, w: Math.PI * 2 }];
  const byArm = new Map();
  d.systems.forEach((s, i) => { const a = armOf(s); if (!byArm.has(a)) byArm.set(a, []); byArm.get(a).push(i); });
  const stars = new Array(d.files.length);
  for (const [arm, list] of byArm) {
    list.sort((a, b) => (d.systems[a] < d.systems[b] ? -1 : 1));
    list.forEach((si, j) => {
      const name = d.systems[si];
      let rs, th;
      if (arm === "/") { rs = g.R * .04; th = 0; } // root files sit in the core
      else {
        const A = armAt.get(arm), sr = mulberry32(fnv(repo + "|s|" + name));
        rs = g.R * (0.22 + 0.68 * (j + 0.5) / list.length);
        th = A.a + (sr() - .5) * A.w * .35 + twist * rs / g.R;
      }
      const s = addNode({ kind: "system", g: gi, repo, name, path: name, so: [rs * Math.cos(th), rs * Math.sin(th)], fo: [0, 0], po: [0, 0], th, rs, files: 0, stars: [], langs: new Map() });
      g.systems.push(s);
      for (const fi of sysFiles[si]) stars[fi] = addStar(g, s, d.files[fi]);
    });
  }
  // symbols: a Vogel spiral around each star, in file order
  const bySym = d.symbols.map((x, i) => i).sort((a, b) => d.symbols[a][0] - d.symbols[b][0] || d.symbols[a][4][0][0] - d.symbols[b][4][0][0]);
  for (const i of bySym) {
    const [fi, name, symbol, type, ranges] = d.symbols[i], star = stars[fi]; if (!star) continue;
    const k = star.planets.length, a = k * 2.39996, r = 2.4 * Math.sqrt(k + 1);
    const lines = ranges.reduce((s, x) => s + Math.max(1, x[1] - x[0] + 1), 0);
    const c = star.base.map((v) => v + (255 - v) * .45);
    const p = addNode({ kind: "planet", g: gi, repo, name, path: star.path, symbol, type, star, lang: star.lang, start: ranges[0][0], end: ranges[0][1], ranges,
      so: star.so, fo: star.fo, po: [r * Math.cos(a), r * Math.sin(a)], col: [...c, 210], size: 1.1 + Math.sqrt(lines) * .12 });
    star.planets.push(p);
  }
  // tables: a ring in the core, angle by name
  g.tables = d.tables.map(([name, aliases, weight]) => {
    const tr = mulberry32(fnv(repo + "|t|" + name)), a = tr() * Math.PI * 2, r = g.R * (0.06 + tr() * 0.04);
    return addNode({ kind: "table", g: gi, repo, name, aliases, weight, path: null, key: `${repo}|table|${name}`, so: [r * Math.cos(a), r * Math.sin(a)], fo: [0, 0], po: [0, 0],
      col: [...hex(TABLE_C), 235], size: 4 + Math.min(4, Math.sqrt(weight) * .5), users: [], out: [], inn: [] });
  });
  g.stars = stars;
  galaxyDecor(g, rnd, gauss);
  return g;
}

function galaxyDecor(g, rnd, gauss) { // dust and core: they give the galaxy its shape
  const twist = 2.4, dust = Math.round(500 + g.files * .7);
  for (let i = 0; i < dust; i++) {
    const A = g.arms[Math.floor(rnd() * g.arms.length)], r = g.R * Math.pow(rnd(), .75) * 1.08, th = A.a + twist * r / g.R + gauss() * .22;
    const c = hsl(g.hue + gauss() * 12, 70, 55 + rnd() * 15);
    DUST.push({ kind: "dust", g: g.gi, so: [r * Math.cos(th), r * Math.sin(th)], fo: [0, 0], po: [0, 0], col: [...c, 46 + rnd() * 40], size: .8 + rnd() * 1.4 });
  }
  for (let i = 0; i < 260; i++) {
    const r = Math.abs(gauss()) * g.R * .07, th = rnd() * Math.PI * 2, c = hsl(g.hue, 60, 78);
    DUST.push({ kind: "dust", g: g.gi, so: [r * Math.cos(th), r * Math.sin(th)], fo: [0, 0], po: [0, 0], col: [...c, 70], size: 1.2 + rnd() * 1.6 });
  }
}

function worldDecor() { // the sky behind everything, in absolute positions
  if (!G.length) return;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const g of G) { x0 = Math.min(x0, g.cx - g.R); y0 = Math.min(y0, g.cy - g.R); x1 = Math.max(x1, g.cx + g.R); y1 = Math.max(y1, g.cy + g.R); }
  const mx = (x1 - x0) * .25, my = (y1 - y0) * .25; x0 -= mx; x1 += mx; y0 -= my; y1 += my;
  const rnd = mulberry32(7);
  for (let i = 0; i < 1500; i++) DUST.push({ kind: "dust", t: 3, g: -1, so: [x0 + rnd() * (x1 - x0), y0 + rnd() * (y1 - y0)], fo: [0, 0], po: [0, 0],
    col: [200 + rnd() * 55, 210 + rnd() * 45, 255, 12 + rnd() * 34], size: .5 + rnd() * .8 });
}

function addStar(g, s, f) {
  const [path, , lang, chunks, dim, summary] = f, fr = mulberry32(fnv(g.repo + "|" + path)), gauss = gaussOf(fr);
  s.files++; s.langs.set(lang, (s.langs.get(lang) || 0) + 1); g.langs.set(lang, (g.langs.get(lang) || 0) + 1);
  const spread = 12 * Math.sqrt(s.files + 4) + 8;
  const rr = s.rs + gauss() * spread * .9, th = s.th + 2.4 * (rr - s.rs) / g.R + gauss() * spread / (s.rs + 60) * .55;
  const x = rr * Math.cos(th), y = rr * Math.sin(th), base = colorOf(lang);
  const star = addNode({ kind: "star", g: g.gi, repo: g.repo, name: path.split("/").pop(), path, sys: s, lang, chunks, summary, base,
    key: `${g.repo}|${path}`, so: s.so, fo: [x - s.so[0], y - s.so[1]], po: [0, 0], planets: [], nb: [], out: [], inn: [],
    col: [...(dim ? base.map((v) => v * .55) : base), dim ? 170 : 235], size: 1.6 + Math.sqrt(chunks) * .75 });
  s.stars.push(star);
  return star;
}

function addEdge(a, b, kind, w) { const e = { a, b, kind, w: w || 1 }; a.out.push(e); b.inn.push(e); if (b.kind !== "table") a.nb.push(b); return e; }

function linkScene() {
  const all = [];
  for (const g of G) {
    const d = DATA.get(g.repo);
    for (const [a, b, , w] of d.edges) { const A = g.stars[a], B = g.stars[b]; if (A && B && A !== B) all.push(addEdge(A, B, 0, w)); }
    for (const [f, t, , w] of d.tedges) { const A = g.stars[f], B = g.tables[t]; if (A && B) { if (!B.users.includes(A)) B.users.push(A); all.push(addEdge(A, B, 2, w)); } }
  }
  bridges.length = 0;
  const pair = new Map();
  for (const [ra, pa, rb, pb, w] of XREFS) {
    const A = byKey.get(`${ra}|${pa}`), B = byKey.get(`${rb}|${pb}`); if (!A || !B) continue;
    all.push(addEdge(A, B, 1, w)); A.xref = true;
    const k = A.g + ":" + B.g; pair.set(k, (pair.get(k) || 0) + w);
  }
  for (const [k, w] of pair) { const [a, b] = k.split(":").map(Number); bridges.push({ a: G[a], b: G[b], w }); }
  for (const g of G) { g.outG = new Map(); g.inG = new Map(); g.intra = 0; }
  for (const e of all) {
    const A = G[e.a.g], B = G[e.b.g];
    if (e.kind === 1) { A.outG.set(B, (A.outG.get(B) || 0) + e.w); B.inG.set(A, (B.inG.get(A) || 0) + e.w); } else A.intra++;
  }
  // the heaviest links are drawn; cross-repository ones first, since they are few and tell the most
  all.sort((x, y) => (y.kind === 1) - (x.kind === 1) || y.w - x.w);
  EDGES.length = 0; for (let i = 0; i < Math.min(all.length, MAX_EDGES); i++) EDGES.push(all[i]);
  EDGES.total = all.length;
}

function layoutGalaxies() {
  // simple forces between repositories: attraction by cross-repository links, repulsion by radius (plan, 6.4)
  const n = G.length;
  // a new galaxy starts on a sunflower spiral (in name order, the biggest near the middle), then the forces
  // pull linked ones together and push overlapping ones apart; a galaxy that was already placed stays put
  const avg = G.reduce((s, g) => s + g.R, 0) / Math.max(1, n);
  const order = G.slice().sort((a, b) => b.files - a.files || (a.repo < b.repo ? -1 : 1));
  order.forEach((g, i) => {
    const c = CENTERS.get(g.repo);
    if (c) { [g.cx, g.cy] = c; g.pinned = true; return; }
    const a = i * 2.39996, r = avg * 2.2 * Math.sqrt(i + (i ? .5 : 0));
    g.cx = Math.cos(a) * r * 1.25; g.cy = Math.sin(a) * r; g.pinned = false;
    for (const o of G) if (o !== g && o.pinned && Math.hypot(o.cx - g.cx, o.cy - g.cy) < (o.R + g.R) * 1.2) { g.cx += (o.R + g.R) * 1.3; } // beside the placed ones
  });
  const W2 = new Map(); for (const b of bridges) { const k = [b.a.gi, b.b.gi].sort().join(); W2.set(k, (W2.get(k) || 0) + b.w); }
  const w = (a, b) => W2.get([a.gi, b.gi].sort().join()) || 0;
  if (G.some((g) => !g.pinned)) for (let it = 0; it < 400; it++) {
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const A = G[i], B = G[j]; if (A.pinned && B.pinned) continue;
      let dx = B.cx - A.cx, dy = B.cy - A.cy, d = Math.hypot(dx, dy) || 1; dx /= d; dy /= d;
      const want = (A.R + B.R) * 1.45, f = (d < want ? (want - d) * .08 : 0) - (Math.min(40, w(A, B)) * .004 + .0004) * Math.max(0, d - want);
      if (!A.pinned) { A.cx -= dx * f; A.cy -= dy * f; } if (!B.pinned) { B.cx += dx * f; B.cy += dy * f; }
    }
    for (const g of G) if (!g.pinned) { g.cx *= .998; g.cy *= .998; }
  }
  for (const g of G) CENTERS.set(g.repo, [g.cx, g.cy]);
  try { localStorage.setItem("kg-centers", JSON.stringify([...CENTERS])); } catch (e) { /* no storage */ }
}

// ---------- WebGL2 ----------
let gl, canvas;
function shader(type, src) { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; }
function program(vs, fs) { const p = gl.createProgram(); gl.attachShader(p, shader(gl.VERTEX_SHADER, vs)); gl.attachShader(p, shader(gl.FRAGMENT_SHADER, fs)); gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p)); return p; }
const VIEW = `uniform vec2 u_center; uniform float u_scale; uniform vec2 u_res;
vec4 project(vec2 w) { vec2 p = (w - u_center) * u_scale; return vec4(p.x * 2.0 / u_res.x, -p.y * 2.0 / u_res.y, 0.0, 1.0); }`;
let pointProg, edgeProg, lineProg, U, pVao, eVao, lVao, bSo, bCol, bSize, bHit, bFo, bPo, bMeta, bHl, bT, bE, bLine;
const SEG = 20, EF = 22; // segments per curve; floats per link

function initGL() {
  canvas = $("#gl"); gl = canvas.getContext("webgl2", { antialias: true, alpha: false });
  if (!gl) { const d = el("div", null, T("noGl")); d.id = "nogl"; $("#stage").append(d); throw new Error("no webgl2"); }
  // Points. meta.y: 0 node, 1 table, 3 decoration at an absolute position.
  // hl: 0 nothing, 1 the focus uses it, 2 it uses the focus, 3 the focus itself. With a focus, the rest dims.
  pointProg = program(`#version 300 es
layout(location=0) in vec2 a_so; layout(location=1) in vec4 a_col; layout(location=2) in float a_size; layout(location=3) in vec2 a_hit;
layout(location=4) in vec2 a_fo; layout(location=5) in vec2 a_po; layout(location=6) in vec2 a_meta; layout(location=7) in float a_hl;
${VIEW}
uniform float u_time, u_ttl, u_dpr, u_sgal, u_fa;
uniform vec4 u_gal[${MAXG}]; // per repository: centre·s_gal (xy) and k (z)
uniform vec4 u_s;       // s_folder, s_file, s_symbol, s_table
uniform vec3 u_outc, u_inc;
out vec4 v_col; out float v_act;
void main() {
  // world = centre·s_gal + (folder·s_folder + file·s_file + symbol·s_symbol)·k (plan, 6.4): a slider only changes uniforms
  vec4 g = u_gal[int(a_meta.x)];
  vec2 w;
  if (a_meta.y > 2.5) w = a_so * u_sgal;
  else w = g.xy + (a_so * (a_meta.y > 0.5 ? u_s.w : u_s.x) + a_fo * u_s.y + a_po * u_s.z) * g.z;
  gl_Position = project(w);
  bool decor = a_meta.y > 1.5;
  float px = clamp(a_size * pow(u_scale, 0.55) * 1.7, decor ? 2.6 : 0.7, 30.0);
  float age = u_time - a_hit.x, act = 0.0;
  if (age >= 0.0 && age < u_ttl) act = (1.0 - smoothstep(u_ttl * 0.65, u_ttl, age)) * (0.55 + 0.45 * cos(age * 8.0));
  vec3 hc = a_hit.y < 0.5 ? vec3(1.0, 0.92, 0.6) : (a_hit.y < 1.5 ? vec3(0.45, 0.95, 1.0) : vec3(0.5, 1.0, 0.55));
  vec3 col = a_col.rgb; float al = a_col.a * (decor ? 1.0 : min(1.0, px / 1.8));
  if (a_hl > 0.5 && a_hl < 2.5) { col = mix(col, a_hl < 1.5 ? u_outc : u_inc, 0.8 * u_fa); al = mix(al, 1.0, 0.7 * u_fa); px += 2.5 * u_fa; }
  else if (a_hl < 0.5) al *= 1.0 - 0.72 * u_fa;
  gl_PointSize = (px + act * 16.0) * u_dpr;
  v_col = vec4(mix(col, hc, act * 0.9), clamp(al + act, 0.0, 1.0));
  v_act = act;
}`, `#version 300 es
precision mediump float;
in vec4 v_col; in float v_act; out vec4 o;
void main() {
  vec2 d = gl_PointCoord * 2.0 - 1.0; float r2 = dot(d, d); if (r2 > 1.0) discard;
  float r = sqrt(r2);
  float a = (exp(-r2 * 7.0) + exp(-r2 * 2.2) * 0.3) * v_col.a + v_act * smoothstep(0.55, 0.72, r) * (1.0 - smoothstep(0.72, 1.0, r));
  o = vec4(v_col.rgb * a, a);
}`);
  // Links: one instance per link, a cubic Bézier computed on the GPU. Far away the control points go to the
  // repository centre (one bundle between repositories); midway, to the folder centre; up close the curve is
  // almost straight, file to file. The side of the curve depends on the direction, so both ways get a lane.
  edgeProg = program(`#version 300 es
layout(location=0) in float a_t;
layout(location=1) in vec4 a_s0; layout(location=2) in vec4 a_s1; layout(location=3) in vec4 a_info; layout(location=4) in vec4 a_ids;
layout(location=5) in vec3 a_c0; layout(location=6) in vec3 a_c1;
${VIEW}
uniform vec4 u_gal[${MAXG}]; uniform vec4 u_s;
uniform vec4 u_lod;   // x: bundle at the repository centre, y: bundle strength, z: intensity
uniform vec4 u_alpha; // inside, between repositories, table, pulses
uniform vec4 u_focus; // id, level (0 none, 1 file, 2 folder, 3 repository), strength
uniform vec3 u_outc, u_inc;
out vec4 v_col; out float v_t, v_len;
void main() {
  vec4 gA = u_gal[int(a_info.y)], gB = u_gal[int(a_info.z)];
  float kind = a_info.x, sb = a_info.w > 0.5 ? u_s.w : u_s.x;
  vec2 p0 = gA.xy + (a_s0.xy * u_s.x + a_s0.zw * u_s.y) * gA.z;
  vec2 p3 = gB.xy + (a_s1.xy * sb + a_s1.zw * u_s.y) * gB.z;
  vec2 hA = gA.xy + a_s0.xy * u_s.x * gA.z, hB = gB.xy + a_s1.xy * sb * gB.z;
  float pull = u_lod.y * 0.5;
  if (kind > 0.5 && kind < 1.5) { hA = mix(hA, gA.xy, u_lod.x); hB = mix(hB, gB.xy, u_lod.x); pull = max(pull, u_lod.x * 0.92); }
  p0 = mix(p0, hA, pull); p3 = mix(p3, hB, pull);
  float b = u_lod.y * 0.9;
  vec2 p1 = mix(p0, hA, b), p2 = mix(p3, hB, b);
  vec2 d = p3 - p0; float L = length(d);
  vec2 dd = p2 - p1; float Ld = length(dd);
  vec2 dir = Ld > L * 0.05 ? dd / Ld : (L > 0.0 ? d / L : vec2(1.0, 0.0));
  vec2 off = vec2(-dir.y, dir.x) * (Ld * 0.10 + L * 0.06);
  p1 += off; p2 += off;
  float t = a_t, s = 1.0 - t;
  gl_Position = project(s * s * s * p0 + 3.0 * s * s * t * p1 + 3.0 * s * t * t * p2 + t * t * t * p3);
  float al = kind < 0.5 ? u_alpha.x : (kind < 1.5 ? u_alpha.y : u_alpha.z);
  vec3 c = mix(a_c0, a_c1, t);
  float lvl = u_focus.y, f = u_focus.z, on = 0.0;
  if (lvl > 0.5) {
    vec2 sd = lvl < 1.5 ? a_ids.xy : (lvl < 2.5 ? a_ids.zw : a_info.yz);
    bool so = abs(sd.x - u_focus.x) < 0.5, di = abs(sd.y - u_focus.x) < 0.5;
    on = so && !di ? 1.0 : (di && !so ? 2.0 : (so && di ? 3.0 : 0.0));
  }
  if (on > 0.5 && on < 2.5) { c = mix(c, on < 1.5 ? u_outc : u_inc, f); al = mix(al, max(al * 1.5, 0.5), f); }
  else if (on < 0.5) al *= 1.0 - 0.88 * f * step(0.5, lvl);
  v_col = vec4(c, al * u_lod.z);
  v_t = t; v_len = (L + Ld) * u_scale;
}`, `#version 300 es
precision highp float;
in vec4 v_col; in float v_t, v_len; uniform float u_time; uniform vec4 u_alpha; out vec4 o;
void main() {
  float a = v_col.a;
  if (u_alpha.w > 0.5) { float ph = fract(v_t * v_len / 34.0 - u_time * 0.9); a *= 0.6 + 1.6 * smoothstep(0.8, 1.0, ph); }
  o = vec4(v_col.rgb * a, a);
}`);
  // Plain lines: only the trace_flow path, which fades with the blink.
  lineProg = program(`#version 300 es
layout(location=0) in vec2 a_pos; layout(location=1) in vec4 a_col;
${VIEW}
out vec4 v_col;
void main() { gl_Position = project(a_pos); v_col = a_col; }`, `#version 300 es
precision mediump float; in vec4 v_col; out vec4 o; void main() { o = vec4(v_col.rgb * v_col.a, v_col.a); }`);
  const uniformsOf = (p, names) => Object.fromEntries(names.map((n) => [n, gl.getUniformLocation(p, n)]));
  U = {
    p: uniformsOf(pointProg, ["u_center", "u_scale", "u_res", "u_time", "u_ttl", "u_dpr", "u_gal", "u_s", "u_sgal", "u_fa", "u_outc", "u_inc"]),
    e: uniformsOf(edgeProg, ["u_center", "u_scale", "u_res", "u_gal", "u_s", "u_lod", "u_alpha", "u_focus", "u_outc", "u_inc", "u_time"]),
    l: uniformsOf(lineProg, ["u_center", "u_scale", "u_res"]),
  };
  pVao = gl.createVertexArray(); [bSo, bCol, bSize, bHit, bFo, bPo, bMeta, bHl] = Array.from({ length: 8 }, () => gl.createBuffer());
  gl.bindVertexArray(pVao);
  const attr = (buf, loc, size, type, normalized) => { gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, type, normalized, 0, 0); };
  attr(bSo, 0, 2, gl.FLOAT, false); attr(bCol, 1, 4, gl.UNSIGNED_BYTE, true); attr(bSize, 2, 1, gl.FLOAT, false); attr(bHit, 3, 2, gl.FLOAT, false);
  attr(bFo, 4, 2, gl.FLOAT, false); attr(bPo, 5, 2, gl.FLOAT, false); attr(bMeta, 6, 2, gl.FLOAT, false); attr(bHl, 7, 1, gl.FLOAT, false);
  eVao = gl.createVertexArray(); bT = gl.createBuffer(); bE = gl.createBuffer();
  gl.bindVertexArray(eVao);
  const tv = new Float32Array(SEG * 2); for (let i = 0; i < SEG; i++) { tv[i * 2] = i / SEG; tv[i * 2 + 1] = (i + 1) / SEG; }
  gl.bindBuffer(gl.ARRAY_BUFFER, bT); gl.bufferData(gl.ARRAY_BUFFER, tv, gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 1, gl.FLOAT, false, 0, 0);
  gl.bindBuffer(gl.ARRAY_BUFFER, bE);
  for (const [loc, size, off] of [[1, 4, 0], [2, 4, 4], [3, 4, 8], [4, 4, 12], [5, 3, 16], [6, 3, 19]]) {
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, gl.FLOAT, false, EF * 4, off * 4); gl.vertexAttribDivisor(loc, 1);
  }
  lVao = gl.createVertexArray(); bLine = gl.createBuffer();
  gl.bindVertexArray(lVao); gl.bindBuffer(gl.ARRAY_BUFFER, bLine);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 24, 0);
  gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 24, 8);
  gl.bindVertexArray(null);
}

// order in the buffer: decoration, tables, files, symbols. Symbols last: the level of detail only cuts the count.
let ORDER = [], firstNode = 0, planetStart = 0, POS = new Float32Array(0), HIT = new Float32Array(0), HL = new Float32Array(0);
function rebuildBuffers() {
  const tables = [], stars = [], planets = [];
  for (const n of NODES) (n.kind === "table" ? tables : n.kind === "star" ? stars : n.kind === "planet" ? planets : []).push(n);
  ORDER = DUST.concat(tables, stars, planets); firstNode = DUST.length; planetStart = ORDER.length - planets.length;
  STAR_RANK = stars.slice().sort((a, b) => b.chunks - a.chunks || b.planets.length - a.planets.length);
  const n = ORDER.length, col = new Uint8Array(n * 4), size = new Float32Array(n); POS = new Float32Array(n * 2); HIT = new Float32Array(n * 2); HL = new Float32Array(n);
  const so = new Float32Array(n * 2), fo = new Float32Array(n * 2), po = new Float32Array(n * 2), meta = new Float32Array(n * 2);
  ORDER.forEach((r, i) => {
    r.bi = i; col.set(r.col.map((v) => Math.max(0, Math.min(255, v))), i * 4); size[i] = r.size; HIT[i * 2] = r.hit ? r.hit[0] : -1e9; HIT[i * 2 + 1] = r.hit ? r.hit[1] : 0;
    so.set(r.so, i * 2); fo.set(r.fo, i * 2); po.set(r.po, i * 2);
    meta[i * 2] = Math.max(0, r.g); meta[i * 2 + 1] = r.t || (r.kind === "table" ? 1 : 0);
  });
  for (const [b, a] of [[bSo, so], [bFo, fo], [bPo, po], [bMeta, meta]]) { gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, a, gl.STATIC_DRAW); }
  gl.bindBuffer(gl.ARRAY_BUFFER, bCol); gl.bufferData(gl.ARRAY_BUFFER, col, gl.STATIC_DRAW);
  gl.bindBuffer(gl.ARRAY_BUFFER, bSize); gl.bufferData(gl.ARRAY_BUFFER, size, gl.STATIC_DRAW);
  gl.bindBuffer(gl.ARRAY_BUFFER, bHit); gl.bufferData(gl.ARRAY_BUFFER, HIT, gl.DYNAMIC_DRAW);
  computeHL(curF);
  rebuildEdges();
  updatePositions();
}
function edgeColors(e) {
  const ca = hsl(G[e.a.g].hue, 70, 72), cb = e.b.kind === "table" ? hex(TABLE_C) : hsl(G[e.b.g].hue, 70, 72);
  return [ca.map((v) => v / 255), cb.map((v) => v / 255)];
}
// Links keep only offsets and indexes: the GPU builds the position with the same uniforms as the points.
function rebuildEdges() {
  const E = new Float32Array(EDGES.length * EF);
  EDGES.forEach((e, i) => {
    const o = i * EF, a = e.a, b = e.b, tb = b.kind === "table", [c0, c1] = edgeColors(e);
    E.set([a.so[0], a.so[1], a.fo[0], a.fo[1], b.so[0], b.so[1], b.fo[0], b.fo[1], e.kind, a.g, b.g, tb ? 1 : 0,
      a.id, b.id, a.sys.id, tb ? b.id : b.sys.id, ...c0, ...c1], o);
  });
  gl.bindBuffer(gl.ARRAY_BUFFER, bE); gl.bufferData(gl.ARRAY_BUFFER, E, gl.STATIC_DRAW);
}
// world = centre·s_gal + (folder·s_folder + file·s_file + symbol·s_symbol)·k (plan, 6.4)
function worldOf(r, out) {
  const g = G[r.g], k = g.k, sys = r.kind === "table" ? S.sNeb : S.sSys;
  out[0] = g.cx * S.sGal + (r.so[0] * sys + r.fo[0] * S.sStar + r.po[0] * S.sPla) * k;
  out[1] = g.cy * S.sGal + (r.so[1] * sys + r.fo[1] * S.sStar + r.po[1] * S.sPla) * k;
  return out;
}
const tmp = [0, 0];
let posDirty = true;
// Positions on the CPU only for the mouse and the labels: the shader's formula, redone when a slider moves.
function updatePositions() {
  for (let i = firstNode; i < ORDER.length; i++) { worldOf(ORDER[i], tmp); POS[i * 2] = tmp[0]; POS[i * 2 + 1] = tmp[1]; }
  posDirty = false;
}
const posOf = (r) => worldOf(r, [0, 0]);
const GAL = new Float32Array(MAXG * 4);
const galaxyCenter = (g) => [g.cx * S.sGal, g.cy * S.sGal];
const galaxyRadius = (g) => g.R * g.k * Math.max(S.sSys, .4) * 1.05;

function setHit(r, type, t, info) {
  if (!r || r.bi == null) return;
  r.hit = [t ?? now(), type]; HIT[r.bi * 2] = r.hit[0]; HIT[r.bi * 2 + 1] = type;
  if (info) r.lastHit = { ...info, t: r.hit[0], type };
  gl.bindBuffer(gl.ARRAY_BUFFER, bHit); gl.bufferSubData(gl.ARRAY_BUFFER, r.bi * 8, HIT, r.bi * 2, 2);
}

// ---------- focus: what is under the mouse or selected, and what links to it ----------
const nodeF = (n) => ({ level: 1, id: n.kind === "planet" ? n.star.id : n.id, n, key: "n" + n.id });
const sysF = (s) => ({ level: 2, id: s.id, sys: s, key: "s" + s.id });
const galF = (g) => ({ level: 3, id: g.gi, g, key: "g" + g.gi });
const asF = (x) => (x == null ? null : x.level ? x : x.kind === "system" ? sysF(x) : x.kind === "galaxy" ? galF(x.g) : nodeF(x));
let hoverF = null, selF = null, curF = null, focusAmt = 0;
const RANK = [0, 2, 1, 3]; // priority: the focus itself, then "the focus uses", then "uses the focus"
function mark(n, v) { if (n && n.bi != null && RANK[v] > RANK[HL[n.bi]]) HL[n.bi] = v; }
function computeHL(f) {
  HL.fill(0);
  if (f && f.level === 1) {
    const n = f.n.kind === "planet" ? f.n.star : f.n;
    mark(n, 3); mark(f.n, 3); for (const p of n.planets || []) mark(p, 3);
    for (const e of n.out) mark(e.b, 1); for (const e of n.inn) mark(e.a, 2);
  } else if (f && f.level === 2) {
    const s = f.sys;
    for (const st of s.stars) { mark(st, 3); for (const e of st.out) if (e.b.sys !== s) mark(e.b, 1); for (const e of st.inn) if (e.a.sys !== s) mark(e.a, 2); }
  } else if (f && f.level === 3) {
    const gi = f.g.gi;
    for (const r of ORDER) if (r.g === gi) mark(r, 3);
    for (const e of EDGES) if (e.kind === 1) { if (e.a.g === gi) mark(e.b, 1); if (e.b.g === gi) mark(e.a, 2); }
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, bHl); gl.bufferData(gl.ARRAY_BUFFER, HL, gl.DYNAMIC_DRAW);
}
const zs = () => cam.s;
const zoomLevel = () => (zs() < LV.gal ? 3 : zs() < LV.sys ? 2 : 1);
function focusAt(mx, my) {
  const lv = zoomLevel(), n = pickAt(mx, my, lv === 1 ? 11 : 16);
  if (n) {
    if (lv === 3) return galF(G[n.g]);
    if (n.kind === "table") return nodeF(n);
    if (lv === 2) return sysF(n.kind === "planet" ? n.star.sys : n.sys);
    return nodeF(n);
  }
  if (lv === 3) { const g = galaxyAt(mx, my); return g ? galF(g) : null; }
  return null;
}
function galaxyAt(mx, my) {
  const [wx, wy] = toWorld(mx, my);
  return G.find((g) => { const [cx, cy] = galaxyCenter(g); return Math.hypot(wx - cx, wy - cy) < galaxyRadius(g); });
}

// ---------- camera ----------
let W = 0, H = 0, DPR = 1;
const cam = { x: 0, y: 0, s: .2 }, goal = { x: 0, y: 0, s: .2, on: false };
function resize() { const r = canvas.getBoundingClientRect(); DPR = Math.min(window.devicePixelRatio || 1, 2); W = r.width; H = r.height; canvas.width = Math.round(W * DPR); canvas.height = Math.round(H * DPR); }
const toScreen = (wx, wy) => [(wx - cam.x) * cam.s + W / 2, (wy - cam.y) * cam.s + H / 2];
const toWorld = (sx, sy) => [(sx - W / 2) / cam.s + cam.x, (sy - H / 2) / cam.s + cam.y];
function fit(animate = true) {
  if (!G.length) return;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const g of G) { const [cx, cy] = galaxyCenter(g), r = galaxyRadius(g); x0 = Math.min(x0, cx - r); y0 = Math.min(y0, cy - r); x1 = Math.max(x1, cx + r); y1 = Math.max(y1, cy + r); }
  flyTo((x0 + x1) / 2, (y0 + y1) / 2, Math.min(W / (x1 - x0), H / (y1 - y0)) * .9, animate);
}
function flyTo(x, y, s, animate = true) { Object.assign(goal, { x, y, s, on: true }); if (!animate) { Object.assign(cam, { x, y, s }); goal.on = false; } }
function goTo(x) {
  const f = asF(x);
  if (f.level === 3) { const [cx, cy] = galaxyCenter(f.g); return flyTo(cx, cy, Math.min(W, H) / (2.3 * galaxyRadius(f.g))); }
  if (f.level === 2) { const [sx, sy] = worldOf(f.sys, [0, 0]); return flyTo(sx, sy, Math.max(LV.sys * .75, Math.min(1.6, 160 / (Math.sqrt(f.sys.files) * 14 + 30)))); }
  const [px, py] = posOf(f.n);
  flyTo(px, py, f.n.kind === "planet" ? 9 : 3.2);
}
// for demos and tests: fly to a file, or to a galaxy when path is empty
window.kgFly = (repo, path, zoom, animate = true) => {
  const n = path ? byKey.get(`${repo}|${path}`) : null, g = G.find((x) => x.repo === repo);
  if (n) { const [x, y] = posOf(n); flyTo(x, y, zoom || 3.2, animate); return true; }
  if (g) { const [x, y] = galaxyCenter(g); flyTo(x, y, zoom || Math.min(W, H) / (2.3 * galaxyRadius(g)), animate); return true; }
  return false;
};
window.kgFit = () => fit(false);
window.kgScreenOf = (repo, path) => {
  const n = byKey.get(`${repo}|${path}`); if (!n) return null;
  const [x, y] = posOf(n), [sx, sy] = toScreen(x, y), r = canvas.getBoundingClientRect();
  return [sx + r.left, sy + r.top];
};

let drag = null, moved = false, pinch = null, mouse = null;
const touches = new Map();
const pair = () => { const [a, b] = [...touches.values()]; return { d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2 }; };
function bindCamera() {
  canvas.addEventListener("pointerdown", (e) => {
    touches.set(e.pointerId, [e.clientX, e.clientY]); canvas.setPointerCapture(e.pointerId); canvas.classList.add("drag");
    if (touches.size === 2) { pinch = { d: pair().d, s: cam.s }; drag = null; moved = true; return; } // two fingers: zoom, no selection
    drag = { x: e.clientX, y: e.clientY, cx: cam.x, cy: cam.y }; moved = false;
  });
  canvas.addEventListener("pointermove", (e) => {
    const r = canvas.getBoundingClientRect(); mouse = [e.clientX - r.left, e.clientY - r.top];
    if (touches.has(e.pointerId)) touches.set(e.pointerId, [e.clientX, e.clientY]);
    if (pinch && touches.size === 2) {
      const p = pair(), mx = p.x - r.left, my = p.y - r.top, [wx, wy] = toWorld(mx, my), s = Math.max(.02, Math.min(40, pinch.s * p.d / pinch.d));
      cam.s = s; cam.x = wx - (mx - W / 2) / s; cam.y = wy - (my - H / 2) / s; goal.on = false; return;
    }
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
    cam.x = drag.cx - dx / cam.s; cam.y = drag.cy - dy / cam.s; goal.on = false;
  });
  canvas.addEventListener("pointerup", (e) => {
    touches.delete(e.pointerId); if (touches.size < 2) pinch = null;
    canvas.classList.remove("drag"); const wasDrag = moved; drag = null;
    if (!wasDrag) { const r = canvas.getBoundingClientRect(); select(focusAt(e.clientX - r.left, e.clientY - r.top)); }
  });
  canvas.addEventListener("pointerleave", () => { mouse = null; });
  canvas.addEventListener("pointercancel", (e) => { touches.delete(e.pointerId); pinch = null; canvas.classList.remove("drag"); drag = null; });
  canvas.addEventListener("dblclick", (e) => {
    const r = canvas.getBoundingClientRect(), f = focusAt(e.clientX - r.left, e.clientY - r.top);
    if (f) goTo(f); else fit();
  });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = canvas.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top, [wx, wy] = toWorld(mx, my);
    const s = Math.max(.02, Math.min(40, cam.s * Math.exp(-e.deltaY * .0015)));
    cam.s = s; cam.x = wx - (mx - W / 2) / s; cam.y = wy - (my - H / 2) / s; goal.on = false;
  }, { passive: false });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape") select(null); });
  $("#zin").onclick = () => flyTo(cam.x, cam.y, cam.s * 1.8);
  $("#zout").onclick = () => flyTo(cam.x, cam.y, cam.s / 1.8);
  $("#zfit").onclick = () => fit();
  $("#toggleSide").onclick = () => { $("#app").classList.toggle("collapsed"); setTimeout(() => { const first = !W; resize(); if (first && W) fit(false); }, 0); };
  window.addEventListener("resize", () => { const first = !W; resize(); if (first && W) fit(false); });
}

// ---------- selection and detail ----------
const narrow = () => window.innerWidth < 760;
const closeSideIfNarrow = () => { if (narrow()) $("#app").classList.add("collapsed"); };
const planetsOn = () => S.showPlanets && zs() > 2.6;
function pickAt(mx, my, rpx = 11) {
  if (posDirty) updatePositions();
  const [wx, wy] = toWorld(mx, my), lim = planetsOn() ? ORDER.length : planetStart;
  let best = null, bd = (rpx / cam.s) ** 2;
  for (let i = firstNode; i < lim; i++) { const dx = POS[i * 2] - wx, dy = POS[i * 2 + 1] - wy, d = dx * dx + dy * dy; if (d < bd) { bd = d; best = ORDER[i]; } }
  return best;
}
function describe(n) {
  if (n.kind === "planet") return `${n.repo} › ${n.path} › ${n.symbol}`;
  if (n.kind === "table") return `${n.repo} › ${T("table")} ${n.name}`;
  return `${n.repo} › ${n.path}`;
}
const KIND = { star: "file", planet: "symbol", table: "table", system: "folder", galaxy: "repo" };
const countBy = (items) => { const m = new Map(); for (const k of items) m.set(k, (m.get(k) || 0) + 1); return [...m].sort((a, b) => b[1] - a[1]); };
const sysLabel = (k, from) => (k.kind === "table" ? `${T("table")} ${k.name}` : `${k.repo !== from ? k.repo + " › " : ""}${k.name}/`);
const nodeItem = (n, from) => ({ label: n.kind === "table" ? `${T("table")} ${n.name}` : n.name, sub: n.kind === "table" ? n.repo : `${n.repo !== from ? n.repo + " › " : ""}${n.path}`, go: n });
const nFiles = (n) => (n === 1 ? T("nFile1") : T("nFiles", { n: fmt(n) }));
const topLangs = (m) => [...m].sort((a, b) => b[1] - a[1]).slice(0, 2).map((x) => x[0]).join(", ");

// Everything the tooltip and the panel show comes from here: title, rows and the "uses" / "used by" groups.
function infoOf(f) {
  const rows = [], groups = []; let title, sub, cite = null, hit = null, desc = null;
  if (f.level === 3) {
    const g = f.g; title = g.repo; sub = T("repo");
    rows.push([T("files"), fmt(g.files)], [T("symbols"), fmt(g.symbols)], [T("commit"), g.commit], [T("intraLinks"), fmt(g.intra)]);
    const gi = (m) => [...m].sort((a, b) => b[1] - a[1]).map(([x, c]) => ({ label: x.repo, count: c, go: galF(x) }));
    groups.push({ title: T("usesG"), cls: "out", items: gi(g.outG) }, { title: T("usedByG"), cls: "in", items: gi(g.inG) });
    if (g.recent.length) groups.push({ title: T("recentG"), cls: "hit", items: g.recent.map((r) => ({ label: r.n.kind === "planet" ? r.n.symbol : r.n.name, sub: `${ago(r.t)} · ${r.client} · ${r.tool}`, go: r.n })) });
  } else if (f.level === 2) {
    const s = f.sys; title = s.name + "/"; sub = `${s.repo} · ${T("folder")}`;
    rows.push([T("files"), fmt(s.files)], [T("language"), topLangs(s.langs)]);
    const out = [], inn = [];
    for (const st of s.stars) { for (const e of st.out) { const k = e.b.kind === "table" ? e.b : e.b.sys; if (k !== s) out.push(k); } for (const e of st.inn) if (e.a.sys !== s) inn.push(e.a.sys); }
    const it = (list) => countBy(list).map(([k, c]) => ({ label: sysLabel(k, s.repo), count: c, go: k }));
    groups.push({ title: T("usesG"), cls: "out", items: it(out) }, { title: T("usedByG"), cls: "in", items: it(inn) });
    hit = s.stars.reduce((b, st) => (st.lastHit && (!b || st.lastHit.t > b.t) ? st.lastHit : b), null);
  } else {
    const n = f.n, st = n.kind === "planet" ? n.star : n;
    title = n.kind === "planet" ? n.symbol : n.name; sub = describe(n); hit = n.lastHit || null;
    if (n.kind === "star") { rows.push([T("language"), n.lang], [T("chunks"), n.chunks], [T("symbols"), n.planets.length]); cite = n.path; desc = n.summary; }
    if (n.kind === "planet") { rows.push([T("lines"), n.ranges.map((r) => `${r[0]}-${r[1]}`).join(", ")], [T("file"), n.star.name]); cite = `${n.path}:${n.start}`; }
    if (n.kind === "table") rows.push([T("usedByN"), nFiles(n.inn.length)]);
    const pre = n.kind === "planet" ? T("fileUses") : T("usesG"), pin = n.kind === "planet" ? T("fileUsedBy") : T("usedByG");
    if (n.kind !== "table") groups.push({ title: pre, cls: "out", items: st.out.map((e) => nodeItem(e.b, n.repo)) });
    groups.push({ title: n.kind === "table" ? T("readWrittenBy") : pin, cls: "in", items: st.inn.map((e) => nodeItem(e.a, n.repo)) });
  }
  return { title, sub, rows, groups, cite, hit, desc };
}
function hitLine(h) {
  if (!h) return null;
  const live = now() - h.t < S.ttl;
  return el("div", live ? "hitl" : "hitl old", `${h.note || T("queried")} ${ago(h.t)} · ${h.client} · ${h.tool}${h.ms ? ` · ${h.ms} ms` : ""}`);
}

function select(x) {
  const f = asF(x); selF = f;
  const d = $("#detail");
  if (!f) { d.hidden = true; return; }
  d.hidden = false; d.replaceChildren();
  const info = infoOf(f);
  const close = el("button", "x", "×"); close.title = T("close"); close.onclick = () => select(null); d.append(close);
  d.append(el("h2", null, info.title), el("div", "pt", info.sub));
  if (info.desc) d.append(el("div", "meta", info.desc));
  const hl = hitLine(info.hit); if (hl) d.append(hl);
  const dl = el("dl"); for (const [k, v] of info.rows) dl.append(el("dt", null, k), el("dd", null, String(v))); d.append(dl);
  if (info.cite) {
    const b = el("button", "btn ghost", T("copy", { x: info.cite })), done = (t) => (b.textContent = t);
    b.onclick = () => { try { navigator.clipboard.writeText(info.cite).then(() => done(T("copied")), () => done(T("cantCopy", { x: info.cite }))); } catch (e) { done(T("cantCopy", { x: info.cite })); } };
    d.append(b);
  }
  for (const gr of info.groups) {
    if (!gr.items.length) continue;
    d.append(el("div", "gt " + gr.cls, `${gr.title} (${gr.items.length})`));
    const ul = el("ul", "res");
    for (const it of gr.items.slice(0, 40)) {
      const li = el("li", "relrow " + gr.cls), left = el("div");
      left.append(el("div", "nm", it.label)); if (it.sub) left.append(el("div", "pt", it.sub));
      li.append(left); if (it.count) li.append(el("span", "c", `${it.count} ${T("links_")}`));
      li.onclick = () => { select(it.go); goTo(it.go); }; ul.append(li);
    }
    if (gr.items.length > 40) ul.append(el("li", "meta", `+${gr.items.length - 40}`));
    d.append(ul);
  }
}

// ---------- labels and tooltip ----------
// Zooming in brings names in by level: repositories always; folders with a short description from the
// middle zoom; file names next (the biggest files first, never overlapping); then each file's summary or
// main symbols; and up close the symbol names. A name that would cover another is left out.
const labelsEl = () => $("#labels");
const galaxyLabels = new Map(), pools = { s: [], f: [], p: [], n: [] };
let tipKey = "";
function label(pool, i, cls) {
  let e = pools[pool][i]; if (!e) { e = el("div", cls); labelsEl().append(e); pools[pool].push(e); }
  e.hidden = false; return e;
}
function setText(e, main, small) {
  const key = main + "\u0001" + (small || "");
  if (e.dataset.k === key) return;
  e.dataset.k = key; e.w = 0;
  e.replaceChildren(document.createTextNode(main)); if (small) e.append(el("small", null, small));
}
const overlaps = (placed, x, y, w, h) => placed.some((r) => x < r[0] + r[2] && x + w > r[0] && y < r[1] + r[3] && y + h > r[1]);
const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s);
function fileDesc(n) {
  if (n.summary) return short(n.summary, 110);
  if (n.planets.length) return short(n.planets.slice(0, 3).map((p) => p.name).join(", ") + (n.planets.length > 3 ? ` +${n.planets.length - 3}` : ""), 70);
  return "";
}

function placeLabels() {
  const fg = curF && focusAmt > .3 ? curF : null, placed = [];
  for (const g of G) {
    let e = galaxyLabels.get(g.repo); if (!e) { e = el("div", "glbl"); labelsEl().append(e); galaxyLabels.set(g.repo, e); }
    const txt = `${fmt(g.files)} ${T("files")} · ${fmt(g.symbols)} ${T("symbols")} · ${g.commit}`;
    if (e.dataset.t !== txt + g.repo) { e.dataset.t = txt + g.repo; e.replaceChildren(document.createTextNode(g.repo), el("small", null, txt)); }
    const [cx, cy] = galaxyCenter(g), [sx, sy] = toScreen(cx, cy - galaxyRadius(g));
    e.style.left = sx + "px"; e.style.top = (sy - 4) + "px";
    e.style.opacity = zs() > 3 ? .25 : 1;
    const rel = fg && fg.level === 3 ? (fg.g.outG.has(g) ? "out" : fg.g.inG.has(g) ? "in" : "") : "";
    e.classList.toggle("out", rel === "out"); e.classList.toggle("in", rel === "in");
    if (zs() <= 3) placed.push([sx - 80, sy - 34, 160, 34]);
  }
  for (const [repo, e] of galaxyLabels) if (!G.some((g) => g.repo === repo)) { e.remove(); galaxyLabels.delete(repo); }
  if (posDirty) updatePositions();
  // neighbours of the file in focus first: blue (uses) and pink (is used by)
  let nu = 0;
  if (fg && fg.level === 1 && zs() >= LV.sys) {
    const st = fg.n.kind === "planet" ? fg.n.star : fg.n, list = [];
    for (const e of st.out || []) list.push([e.b, "out"]); for (const e of st.inn) list.push([e.a, "in"]);
    for (const [n, cls] of list) {
      if (nu >= 16) break;
      const [wx, wy] = posOf(n), [sx, sy] = toScreen(wx, wy);
      if (sx < 0 || sy < 0 || sx > W || sy > H) continue;
      const e = label("n", nu, "nlbl"); setText(e, (n.kind === "table" ? T("table") + " " : "") + n.name + (n.repo !== st.repo ? ` (${n.repo})` : ""));
      e.className = "nlbl " + cls;
      if (!e.w) { e.w = e.offsetWidth; e.h = e.offsetHeight; }
      let x0 = sx + 8 + e.w > W - 8 ? sx - 8 - e.w : sx + 8, y0 = sy - e.h / 2;
      for (let k = 0; k < placed.length; k++) { const r = placed[k]; if (x0 < r[0] + r[2] && x0 + e.w > r[0] && y0 < r[1] + r[3] + 2 && y0 + e.h + 2 > r[1]) { y0 = r[1] + r[3] + 2; k = -1; } }
      placed.push([x0, y0, e.w, e.h]); e.style.left = x0 + "px"; e.style.top = y0 + "px"; e.style.opacity = Math.min(1, focusAmt * 1.4); nu++;
    }
  }
  for (let i = nu; i < pools.n.length; i++) pools.n[i].hidden = true;
  // folders: from the middle zoom, the biggest first, with how many files and which languages
  let used = 0;
  const z = zs();
  if (S.showFolders && z > .55) {
    const showDesc = z > .9, fade = z > 3.5 ? .45 : 1;
    const list = [];
    for (const g of G) for (const s of g.systems) if (s.name !== "/") list.push(s);
    list.sort((a, b) => b.files - a.files);
    for (const s of list) {
      if (used >= 60) break;
      const [wx, wy] = worldOf(s, tmp), [sx, sy] = toScreen(wx, wy);
      if (sx < -60 || sy < -20 || sx > W + 60 || sy > H + 20) continue;
      const e = label("s", used, "slbl");
      setText(e, s.name.split("/").slice(-1)[0] + "/", showDesc ? `${nFiles(s.files)} · ${topLangs(s.langs)}` : "");
      if (!e.w) { e.w = e.offsetWidth; e.h = e.offsetHeight; }
      const x0 = sx - e.w / 2, y0 = sy - e.h / 2;
      if (overlaps(placed, x0, y0, e.w, e.h)) { e.hidden = true; continue; }
      placed.push([x0, y0, e.w, e.h]);
      e.style.left = sx + "px"; e.style.top = sy + "px"; e.style.opacity = fade; used++;
    }
  }
  for (let i = used; i < pools.s.length; i++) pools.s[i].hidden = true;
  // files: names from zoom 1.4, a description (summary or main symbols) from 3.2; what blinks comes first
  let fu = 0;
  if (S.showFiles && z > 1.4) {
    const desc = z > 3.2, t = now(), live = [], rest = [];
    for (const n of STAR_RANK) {
      const bi = n.bi; if (bi == null) continue;
      const [sx, sy] = toScreen(POS[bi * 2], POS[bi * 2 + 1]);
      if (sx < -20 || sy < -10 || sx > W + 20 || sy > H + 10) continue;
      (n.hit && t - n.hit[0] < S.ttl ? live : rest).push([n, sx, sy]);
      if (live.length + rest.length > 1500) break;
    }
    for (const [n, sx, sy] of live.concat(rest)) {
      if (fu >= 110) break;
      const e = label("f", fu, "flbl");
      setText(e, n.name, desc ? fileDesc(n) : "");
      const hot = n.hit && t - n.hit[0] < S.ttl;
      e.className = "flbl" + (hot ? (n.hit[1] === 1 ? " kg" : " hit") : "");
      if (!e.w) { e.w = e.offsetWidth; e.h = e.offsetHeight; }
      const x0 = sx + 6, y0 = sy - 7;
      if (overlaps(placed, x0, y0, e.w, e.h)) { e.hidden = true; continue; }
      placed.push([x0, y0, e.w, e.h]);
      e.style.left = x0 + "px"; e.style.top = y0 + "px"; fu++;
    }
  }
  for (let i = fu; i < pools.f.length; i++) pools.f[i].hidden = true;
  // symbols: only very close
  let pu = 0;
  if (planetsOn() && z > 7) {
    for (let i = planetStart; i < ORDER.length && pu < 80; i++) {
      const [sx, sy] = toScreen(POS[i * 2], POS[i * 2 + 1]);
      if (sx < 0 || sy < 0 || sx > W || sy > H) continue;
      const n = ORDER[i], e = label("p", pu, "plbl"); setText(e, n.name);
      if (!e.w) { e.w = e.offsetWidth; e.h = e.offsetHeight; }
      const x0 = sx + 5, y0 = sy - 6;
      if (overlaps(placed, x0, y0, e.w, e.h)) { e.hidden = true; continue; }
      placed.push([x0, y0, e.w, e.h]); e.style.left = x0 + "px"; e.style.top = y0 + "px"; pu++;
    }
  }
  for (let i = pu; i < pools.p.length; i++) pools.p[i].hidden = true;
  // tooltip: what blinked and the relations appear only here
  const tip = $("#tooltip");
  if (!hoverF || !mouse) { tip.hidden = true; tipKey = ""; return; }
  const key = hoverF.key + "|" + Math.floor(now());
  if (key !== tipKey) {
    tipKey = key;
    const info = infoOf(hoverF); tip.replaceChildren(el("div", "nm", info.title), el("div", "pt", info.sub));
    if (info.desc) tip.append(el("div", "rows", short(info.desc, 200)));
    const hl = hitLine(info.hit); if (hl) tip.append(hl);
    if (info.rows.length) tip.append(el("div", "rows", info.rows.map(([k, v]) => `${k} ${v}`).join(" · ")));
    for (const gr of info.groups) {
      if (!gr.items.length) continue;
      tip.append(el("div", "gt " + gr.cls, `${gr.title} (${gr.items.length})`));
      for (const it of gr.items.slice(0, 5)) {
        const r = el("div", "relrow " + gr.cls); r.append(el("span", "nm", it.label));
        if (it.count) r.append(el("span", "c", String(it.count))); else if (it.sub && it.sub !== it.label) r.append(el("span", "c", it.sub.length > 34 ? "…" + it.sub.slice(-33) : it.sub));
        tip.append(r);
      }
      if (gr.items.length > 5) tip.append(el("div", "more", T("more", { n: gr.items.length - 5 })));
    }
    tip.hidden = false;
  }
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  tip.style.left = Math.max(4, mouse[0] + 16 + tw > W ? mouse[0] - 16 - tw : mouse[0] + 16) + "px";
  tip.style.top = Math.max(4, Math.min(H - th - 30, mouse[1] + 14)) + "px";
}

// ---------- trace_flow path ----------
let trace = null;
function traceLines() {
  if (!trace || now() - trace.t0 >= S.ttl) return null;
  const v = [], a = Math.max(0, 1 - (now() - trace.t0) / S.ttl) * .9;
  for (let i = 1; i < trace.nodes.length; i++) { const p = posOf(trace.nodes[i - 1]), q = posOf(trace.nodes[i]); v.push(p[0], p[1], .45, .95, 1, a, q[0], q[1], .45, .95, 1, a); }
  return new Float32Array(v);
}

// ---------- frame ----------
let frames = 0, fps = 0, fpsT = performance.now();
const rampL = (s, a, b) => clamp01((Math.log(s) - Math.log(a)) / (Math.log(b) - Math.log(a)));
function frame() {
  if (goal.on) { cam.x += (goal.x - cam.x) * .14; cam.y += (goal.y - cam.y) * .14; cam.s *= Math.pow(goal.s / cam.s, .14); if (Math.abs(goal.s / cam.s - 1) < .002 && Math.hypot(goal.x - cam.x, goal.y - cam.y) * cam.s < .5) goal.on = false; }
  hoverF = mouse && !drag ? focusAt(mouse[0], mouse[1]) : null;
  const want = hoverF || selF;
  if (want && (!curF || want.level !== curF.level || want.id !== curF.id || want.key !== curF.key)) { curF = want; computeHL(curF); }
  focusAmt += ((want ? 1 : 0) - focusAmt) * .2;
  if (!want && focusAmt < .01 && curF) { curF = null; computeHL(null); }

  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.clearColor(...BG, 1); gl.clear(gl.COLOR_BUFFER_BIT);
  gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
  G.forEach((g, i) => { if (i < MAXG) { GAL[i * 4] = g.cx * S.sGal; GAL[i * 4 + 1] = g.cy * S.sGal; GAL[i * 4 + 2] = g.k; } });
  if (EDGES.length) {
    const s = zs();
    gl.useProgram(edgeProg);
    gl.uniform2f(U.e.u_center, cam.x, cam.y); gl.uniform1f(U.e.u_scale, cam.s); gl.uniform2f(U.e.u_res, W, H); gl.uniform1f(U.e.u_time, now());
    gl.uniform4fv(U.e.u_gal, GAL); gl.uniform4f(U.e.u_s, S.sSys, S.sStar, S.sPla, S.sNeb);
    gl.uniform4f(U.e.u_lod, 1 - rampL(s, .25, .8), 1 - rampL(s, 1, 3.2), S.edgeGain, 0);
    gl.uniform4f(U.e.u_alpha,
      S.showIntra ? rampL(s, .16, .4) * (.05 + .2 * rampL(s, .6, 2.5)) : 0,
      S.showCross ? .1 + .2 * rampL(s, .7, 2.5) : 0,
      S.showSql ? rampL(s, .3, .8) * (.06 + .16 * rampL(s, .8, 2.5)) : 0,
      S.showFlow ? 1 : 0);
    gl.uniform4f(U.e.u_focus, curF ? curF.id : -1, curF ? curF.level : 0, focusAmt, 0);
    gl.uniform3f(U.e.u_outc, ...OUT_C); gl.uniform3f(U.e.u_inc, ...IN_C);
    gl.bindVertexArray(eVao); gl.drawArraysInstanced(gl.LINES, 0, SEG * 2, EDGES.length);
  }
  const tv = traceLines();
  if (tv && tv.length) {
    gl.useProgram(lineProg); gl.uniform2f(U.l.u_center, cam.x, cam.y); gl.uniform1f(U.l.u_scale, cam.s); gl.uniform2f(U.l.u_res, W, H);
    gl.bindVertexArray(lVao); gl.bindBuffer(gl.ARRAY_BUFFER, bLine); gl.bufferData(gl.ARRAY_BUFFER, tv, gl.STREAM_DRAW); gl.drawArrays(gl.LINES, 0, tv.length / 6);
  }
  if (ORDER.length) {
    gl.useProgram(pointProg);
    gl.uniform2f(U.p.u_center, cam.x, cam.y); gl.uniform1f(U.p.u_scale, cam.s); gl.uniform2f(U.p.u_res, W, H);
    gl.uniform1f(U.p.u_time, now()); gl.uniform1f(U.p.u_ttl, S.ttl); gl.uniform1f(U.p.u_dpr, DPR); gl.uniform1f(U.p.u_sgal, S.sGal); gl.uniform1f(U.p.u_fa, curF ? focusAmt : 0);
    gl.uniform4fv(U.p.u_gal, GAL); gl.uniform4f(U.p.u_s, S.sSys, S.sStar, S.sPla, S.sNeb);
    gl.uniform3f(U.p.u_outc, ...OUT_C); gl.uniform3f(U.p.u_inc, ...IN_C);
    gl.bindVertexArray(pVao); gl.drawArrays(gl.POINTS, 0, planetsOn() ? ORDER.length : planetStart);
  }
  gl.bindVertexArray(null);
  placeLabels();
  frames++; const t = performance.now(); if (t - fpsT > 1000) { fps = Math.round(frames * 1000 / (t - fpsT)); frames = 0; fpsT = t; status(); }
  requestAnimationFrame(frame);
}
let STATUS = { nats: false, db: false, mcp: false };
function status() {
  const stars = planetStart - firstNode, planets = ORDER.length - planetStart;
  const s = $("#status"); s.replaceChildren();
  for (const [k, t] of [["nats", "natsOk"], ["db", "dbOk"], ["mcp", "mcpOk"]]) {
    const sp = el("span"); sp.append(el("i", STATUS[k] ? "dot" : "dot off"), document.createTextNode(T(t) + (STATUS[k] ? "" : " " + T("down")))); s.append(sp);
  }
  const lod = el("span", "lod"), lv = zoomLevel();
  lod.append(T("mouseShows"), el("b", null, lv === 3 ? T("lvRepos") : lv === 2 ? T("lvFolders") : T("lvFiles")), lv === 1 ? "" : T("zoomMore"));
  s.append(lod);
  s.append(el("span", null, T("counts", { g: fmt(G.length), s: fmt(stars), p: fmt(planets), hidden: planetsOn() ? "" : T("hiddenZoom"), e: fmt(EDGES.total || 0) })));
  s.append(el("span", null, `${fps} fps`));
  window.kgFps = fps;
}

// ---------- MCP events from the server ----------
const ACT_MAX = 200;
// An MCP event as kg forwards it from NATS. Each node lights its file, the innermost symbol whose lines hold
// start_line, and the table it names (step=table). Nothing gets a label: the node blinks and keeps the call,
// which the tooltip shows.
function resolveNodes(repo, nodes) {
  const out = [];
  for (const nd of nodes) {
    const star = byKey.get(`${repo}|${nd.path}`), line = nd.start_line;
    let planet = null;
    if (star && line != null) {
      let best = Infinity;
      for (const p of star.planets) for (const r of p.ranges) if (r[0] <= line && line <= r[1] && r[1] - r[0] < best) { best = r[1] - r[0]; planet = p; }
    }
    const table = nd.step === "table" && nd.target ? byKey.get(`${repo}|table|${String(nd.target).split(".").pop().toLowerCase()}`) : null;
    out.push([table, planet, star].filter(Boolean));
  }
  return out;
}
function onMcp(p, replay) {
  const type = p.own ? 1 : 0, t = now(), info = { tool: p.tool, client: p.client, ms: p.ms }, targets = [];
  let missing = false;
  for (const lit of resolveNodes(p.repo, p.nodes)) {
    if (!lit.length) { missing = true; continue; } // kg may be a few seconds behind the index
    if (!replay) for (const n of lit) setHit(n, type, t, info);
    if (!targets.includes(lit[0])) targets.push(lit[0]);
  }
  if (missing && !replay) flashGalaxy(p.repo);
  const g = G.find((x) => x.repo === p.repo);
  if (g && targets.length && !replay) { g.recent.unshift({ n: targets[0], t, ...info }); g.recent.length = Math.min(g.recent.length, 5); }
  return targets;
}
function flashGalaxy(repo) {
  const e = galaxyLabels.get(repo); if (!e) return;
  e.classList.add("flash"); clearTimeout(e.flashT); e.flashT = setTimeout(() => e.classList.remove("flash"), S.ttl * 1000);
}
function activityItem(p) {
  const d = el("div", p.own ? "act kg" : "act");
  d.append(el("div", "nm", `${clock(p.ts)} · ${p.client} · ${p.tool}`), el("div", "pt", `${p.repo} · ${T("nodes", { n: p.nodes.length })} · ${p.ms} ms`));
  const more = el("a", null, T("payload")); d.append(more);
  more.onclick = (e) => { e.stopPropagation(); const x = d.querySelector("pre"); if (x) x.remove(); else d.append(el("pre", null, JSON.stringify(p, null, 1))); };
  d.onclick = () => { const t = now(), info = { tool: p.tool, client: p.client, ms: p.ms }; for (const lit of resolveNodes(p.repo, p.nodes)) for (const n of lit) setHit(n, p.own ? 1 : 0, t, info); };
  return d;
}
function addActivity(p) {
  const list = $("#actList");
  list.querySelector(".meta")?.remove();
  list.prepend(activityItem(p));
  while (list.children.length > ACT_MAX) list.lastChild.remove();
}

function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("on"), 4000); }

// ---------- loading ----------
let sceneTimer = null;
function scheduleScene() { clearTimeout(sceneTimer); sceneTimer = setTimeout(buildScene, 150); }
function buildScene() {
  const keepSel = selF && selF.n ? selF.n.key : null;
  G.length = 0; NODES.length = 0; DUST.length = 0; EDGES.length = 0; byKey.clear(); nextId = 1;
  hoverF = null; curF = null; selF = null; $("#detail").hidden = true;
  const names = [...DATA.keys()].sort();
  names.forEach((repo, gi) => { if (gi < MAXG) G.push(buildGalaxy(DATA.get(repo), gi)); });
  if (names.length > MAXG) toast(T("tooMany", { n: names.length, max: MAXG })); // narrow ragnar.repos in kg.toml
  for (const g of G) g.k = (S.kGal && S.kGal[g.repo]) || 1;
  linkScene(); layoutGalaxies(); worldDecor();
  rebuildBuffers(); fillSelects(); legend();
  $("#empty").hidden = G.length > 0;
  if (keepSel && byKey.get(keepSel)) select(byKey.get(keepSel));
  if (trace) trace.nodes = trace.nodes.map((n) => byKey.get(n.key)).filter(Boolean);
}
async function loadGalaxy(repo, etag) {
  if (etag && ETAGS.get(repo) === etag) return false;
  const d = await api(`/api/galaxy/${encodeURIComponent(repo)}`);
  DATA.set(repo, d); ETAGS.set(repo, etag || "");
  return true;
}
let bridgesEtag = null;
async function loadUniverse() {
  const u = await api("/api/universe");
  STATUS = u.status || STATUS;
  let changed = false;
  const names = new Set(u.galaxies.map((g) => g.repo));
  for (const repo of [...DATA.keys()]) if (!names.has(repo)) { DATA.delete(repo); ETAGS.delete(repo); changed = true; }
  for (const g of u.galaxies) if (await loadGalaxy(g.repo, g.etag).catch(() => false)) changed = true;
  if (u.bridges !== bridgesEtag) { XREFS = await api("/api/bridges").catch(() => []); bridgesEtag = u.bridges; changed = true; }
  if (changed) buildScene();
  return changed;
}
function connectEvents() {
  const es = new EventSource("/api/events");
  // every open, the first one and each reconnection: what was sent while away is lost, so reload what changed
  es.addEventListener("open", () => { loadUniverse().catch(() => {}); });
  es.addEventListener("mcp", (m) => { const p = JSON.parse(m.data); onMcp(p); addActivity(p); });
  es.addEventListener("status", (m) => { STATUS = JSON.parse(m.data); status(); });
  es.addEventListener("galaxy", async (m) => {
    const p = JSON.parse(m.data);
    if (p.removed) { DATA.delete(p.repo); ETAGS.delete(p.repo); toast(T("removedG", { repo: p.repo })); scheduleScene(); return; }
    try {
      const old = DATA.get(p.repo), oldPaths = new Set(old ? old.files.map((f) => f[0]) : []);
      if (await loadGalaxy(p.repo, p.etag)) {
        const d = DATA.get(p.repo); toast(T("rebuilt", { repo: p.repo, commit: (d.commit || "").slice(0, 12) }));
        buildScene();
        if (old) { const t = now(); for (const f of d.files) if (!oldPaths.has(f[0])) setHit(byKey.get(`${p.repo}|${f[0]}`), 2, t, { tool: "index", client: "ragnar", ms: 0, note: T("newIndex") }); }
      }
    } catch (e) { /* the next open or event retries */ }
  });
  es.addEventListener("bridges", async (m) => {
    const p = JSON.parse(m.data); if (p.etag === bridgesEtag) return;
    try { XREFS = await api("/api/bridges"); bridgesEtag = p.etag; scheduleScene(); } catch (e) { /* retried on reconnect */ }
  });
  es.addEventListener("lagged", () => { loadUniverse().catch(() => {}); });
}

// ---------- term search (kg.db) ----------
let qTimer = null, qSeq = 0;
async function runQuery() {
  const q = $("#q").value.trim(), repo = $("#qRepo").value, kind = $("#qKind").value, ul = $("#qRes");
  if (q.length < 3) { ul.replaceChildren(); $("#qMeta").textContent = T("qShort"); return; }
  const seq = ++qSeq;
  let r;
  try { r = await api(`/api/search?${new URLSearchParams({ q, repo, kind, limit: "50" })}`); } catch (e) { if (seq === qSeq) $("#qMeta").textContent = e.message; return; }
  if (seq !== qSeq) return;
  ul.replaceChildren();
  $("#qMeta").textContent = r.hits.length ? T("qCount", { n: r.hits.length + (r.hits.length === 50 ? "+" : ""), ms: r.ms.toFixed(1) }) : T("qNone");
  for (const h of r.hits) {
    const n = h.kind === "table" ? byKey.get(`${h.repo}|table|${h.name}`) : h.kind === "system" ? G.find((g) => g.repo === h.repo)?.systems.find((s) => s.name === h.path)
      : h.kind === "planet" ? byKey.get(`${h.repo}|${h.path}`)?.planets.find((p) => p.symbol === h.symbol) : byKey.get(`${h.repo}|${h.path}`);
    const li = el("li"), top = el("div"); top.append(el("span", "badge", T(KIND[h.kind])), el("span", "nm", h.kind === "planet" ? h.symbol : h.name));
    li.append(top, el("div", "pt", h.kind === "planet" ? `${h.repo} › ${h.path}:${h.line}` : `${h.repo} › ${h.path || T("table")}`));
    if (n) li.onclick = () => { closeSideIfNarrow(); select(n); goTo(n); }; // a search selects; only MCP calls blink
    ul.append(li);
  }
}

// ---------- ask the MCP server ----------
const ASK = { search_code: ["question", "phSearch", "query"], find_symbol: ["name", "phSymbol", "name"], find_references: ["name", "phRefs", "name"], trace_flow: ["source", "phTrace", "source"] };
function askTool() {
  const tool = $("#askTool").value, [lab, ph] = ASK[tool];
  $("#askLabel").textContent = T(lab); $("#askText").placeholder = T(ph);
  $("#askTargetBox").hidden = tool !== "trace_flow"; $("#askTarget").placeholder = T("phTarget");
}
async function ask() {
  const tool = $("#askTool").value, text = $("#askText").value.trim() || $("#askText").placeholder, repo = $("#askRepo").value, box = $("#askRes");
  const args = { [ASK[tool][2]]: text };
  if (tool === "trace_flow") args.target = $("#askTarget").value.trim() || $("#askTarget").placeholder;
  if (repo) args.repo = repo;
  $("#askGo").disabled = true; box.replaceChildren(el("div", "meta", T("asking")));
  let r;
  try { r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tool, args }) }); }
  catch (e) { box.replaceChildren(el("div", "meta", e.message)); return; }
  finally { $("#askGo").disabled = false; }
  box.replaceChildren(el("div", "meta", r.results.length ? T("askCount", { n: r.results.length, tool, ms: r.ms }) : (r.empty || T("qNone"))));
  const t = now(), nodes = [];
  for (const f of r.results) {
    const [lit] = resolveNodes(f.repo, [{ path: f.path, start_line: f.start_line, step: "hit" }]), n = lit[0];
    if (n) nodes.push(n);
    const c = el("div", "chunk"), h = el("div", "h");
    h.append(el("span", "badge", f.note || tool), el("span", "nm", f.symbol || f.path.split("/").pop()),
      el("div", "pt", `${f.repo} › ${f.path}${f.start_line ? ":" + f.start_line + (f.end_line && f.end_line !== f.start_line ? "-" + f.end_line : "") : ""}`));
    c.append(h); if (f.text) c.append(el("pre", null, f.text.length > 1200 ? f.text.slice(0, 1200) + "…" : f.text));
    if (n) c.onclick = () => { closeSideIfNarrow(); select(n); goTo(n); };
    box.append(c);
  }
  // the call itself comes back on NATS and blinks like any other; the path of a trace is drawn here
  if (tool === "trace_flow" && nodes.length > 1) trace = { nodes, t0: t };
  if (nodes[0]) goTo(nodes.length > 1 && tool !== "find_symbol" ? (nodes[0].star || nodes[0]) : nodes[0]);
}

// ---------- statistics (activity.db) ----------
let statsTimer = null;
function bars(title, rows, label, go) {
  const box = el("div"), head = el("div", "stat-h"); head.append(el("h3", null, title)); box.append(head);
  const max = Math.max(1, ...rows.map((r) => r.calls));
  for (const r of rows) {
    const b = el("div", "bar"), fill = el("i"), row = el("div", "relrow");
    fill.style.width = (100 * r.calls / max).toFixed(1) + "%";
    row.append(el("span", "nm", label(r)), el("span", "c", `${fmt(r.calls)} ${T("calls")}${r.clients ? ` · ${r.clients} ${T("clients")}` : ""}`));
    b.append(fill, row);
    if (r.repo) b.append(el("div", "pt", r.repo));
    if (go) b.onclick = () => go(r);
    box.append(b);
  }
  return box;
}
async function loadStats() {
  if ($("#tab-stats").hidden) return;
  const hours = $("#stWin").value, repo = $("#stRepo").value, body = $("#stBody");
  let s, hot;
  try {
    [s, hot] = await Promise.all([api(`/api/stats?${new URLSearchParams({ hours, repo })}`), api(`/api/stats/hot?${new URLSearchParams({ hours, repo, min_calls: "3" })}`)]);
  } catch (e) { body.replaceChildren(el("div", "meta", e.message)); return; }
  body.replaceChildren();
  const head = el("div", "stat-h"); head.append(el("span", "big", T("statsCalls", { n: fmt(s.calls) })), el("span", "meta", T("statsRecorder", { r: fmt(s.recorder.recorded), d: fmt(s.recorder.dropped) })));
  body.append(head);
  if (!s.calls) { body.append(el("div", "meta", T("statsEmpty"))); return; }
  // calls per hour over the window
  const sp = el("div", "spark"), byH = new Map(s.hourly.map(([h, c]) => [h, c])), h0 = Math.floor(s.since / 3600000) * 3600000, n = Math.min(720, Math.ceil((s.until - h0) / 3600000));
  const step = Math.max(1, Math.ceil(n / 120)), cols = [];
  for (let i = 0; i < n; i += step) { let c = 0; for (let k = 0; k < step; k++) c += byH.get(h0 + (i + k) * 3600000) || 0; cols.push([h0 + i * 3600000, c]); }
  const mx = Math.max(1, ...cols.map((c) => c[1]));
  for (const [h, c] of cols) { const i = el("i"); i.style.height = (100 * c / mx) + "%"; i.title = `${new Date(h).toLocaleString(LANG)} · ${c}`; sp.append(i); }
  const hh = el("div", "stat-h"); hh.append(el("h3", null, T("statsHourly"))); body.append(hh, sp);
  const tt = el("table", "tt"), tr = el("tr");
  for (const k of ["statsTool", "calls", "statsAvg", "statsP95"]) tr.append(el("th", null, T(k)));
  tt.append(tr);
  for (const r of s.by_tool) { const row = el("tr"); for (const v of [r.tool, fmt(r.calls), r.avg_ms + " ms", r.p95_ms + " ms"]) row.append(el("td", null, String(v))); tt.append(row); }
  const th = el("div", "stat-h"); th.append(el("h3", null, T("statsTools"))); body.append(th, tt);
  const fly = (r) => { const n = byKey.get(`${r.repo}|${r.path}`); if (n) { closeSideIfNarrow(); select(n); goTo(n); } };
  const flySys = (r) => { const s2 = G.find((g) => g.repo === r.repo)?.systems.find((x) => x.name === r.path); if (s2) { closeSideIfNarrow(); select(s2); goTo(s2); } };
  body.append(bars(T("statsFiles"), s.top_files, (r) => r.path, fly));
  body.append(bars(T("statsFolders"), s.top_folders, (r) => (r.path === "/" ? T("root") : r.path + "/"), flySys));
  body.append(bars(T("statsSymbols"), s.top_symbols, (r) => r.path));
  body.append(bars(T("statsRepos"), s.by_repo.map((r) => ({ calls: r.calls, key: r.key })), (r) => r.key, (r) => { const g = G.find((x) => x.repo === r.key); if (g) goTo(galF(g)); }));
  body.append(bars(T("statsClients"), s.by_client.map((r) => ({ calls: r.calls, key: r.key })), (r) => r.key));
  const hb = el("div", "stat-h"); hb.append(el("h3", null, T("statsHot"))); body.append(hb);
  body.append(el("div", "meta", T("statsHotHint", { min: hot.min_calls, url: `/api/stats/hot?hours=${hours}&min_calls=${hot.min_calls}` })));
  body.append(bars("", hot.files.slice(0, 15), (r) => r.path, fly));
}

// ---------- settings ----------
const X = (v) => (+v).toFixed(2) + "×";
const SL = { ttl: (v) => v + " s", edgeGain: X, sGal: X, sSys: X, sStar: X, sPla: X, sNeb: X };
function bindSettings() {
  for (const [id, f] of Object.entries(SL)) {
    const inp = $("#" + id), out = $("#" + id + "V"); inp.value = S[id]; out.textContent = f(S[id]);
    inp.oninput = () => { S[id] = +inp.value; out.textContent = f(S[id]); if (id.startsWith("s")) posDirty = true; };
    inp.onchange = () => { if (id.startsWith("s")) updatePositions(); save(); };
  }
  for (const id of ["showCross", "showIntra", "showSql", "showFlow", "showFolders", "showFiles", "showPlanets"]) { const c = $("#" + id); c.checked = S[id]; c.onchange = () => { S[id] = c.checked; save(); }; }
  const kSel = $("#kGalSel"), k = $("#kGal");
  const showK = () => { const g = G.find((x) => x.repo === kSel.value); if (g) { k.value = g.k; $("#kGalV").textContent = g.k.toFixed(2) + "×"; } };
  kSel.onchange = showK; k.oninput = () => { const g = G.find((x) => x.repo === kSel.value); if (g) { g.k = +k.value; S.kGal = { ...S.kGal, [g.repo]: g.k }; $("#kGalV").textContent = g.k.toFixed(2) + "×"; posDirty = true; } };
  k.onchange = () => { updatePositions(); save(); };
  showK();
}
function fillSelects() {
  for (const id of ["#qRepo", "#askRepo", "#stRepo"]) { const s = $(id), v = s.value; s.replaceChildren(new Option(T("allRepos"), "")); for (const g of G) s.append(new Option(g.repo, g.repo)); s.value = G.some((g) => g.repo === v) ? v : ""; }
  const s = $("#kGalSel"), v = s.value; s.replaceChildren(); for (const g of G) s.append(new Option(g.repo, g.repo)); if (v && G.some((g) => g.repo === v)) s.value = v;
  if (s.onchange) s.onchange();
}
function legend() {
  const box = $("#legend"), shut = box.classList.contains("shut"); box.replaceChildren();
  const head = el("button", "lgh", T("legend")), lg = el("section");
  box.append(head, lg); head.onclick = () => box.classList.toggle("shut");
  if (shut) box.classList.add("shut");
  const row = (style, cls, text) => { const d = el("div"), i = el("i", cls); i.style.cssText = style; d.append(i, document.createTextNode(text)); lg.append(d); };
  const langs = new Map(); for (const g of G) for (const [l, c] of g.langs) langs.set(l, (langs.get(l) || 0) + c);
  for (const [l] of [...langs].sort((a, b) => b[1] - a[1]).slice(0, 9)) { const [r, g2, b] = colorOf(l); row(`background:rgb(${r | 0},${g2 | 0},${b | 0})`, "", l); }
  row(`background:${TABLE_C}`, "", T("table"));
  lg.append(el("hr"));
  row("background:var(--hit);box-shadow:0 0 6px var(--hit)", "", T("agentCall"));
  row("background:var(--kg);box-shadow:0 0 6px var(--kg)", "", T("kgCall"));
  row("background:var(--new);box-shadow:0 0 6px var(--new)", "", T("newIndex"));
  lg.append(el("hr"));
  row("background:var(--out)", "ln", T("uses"));
  row("background:var(--in)", "ln", T("usedBy"));
  lg.append(el("div", "meta", T("pulse")));
}

// ---------- login (only with KG_UI_TOKEN) ----------
function showLogin() {
  if ($("#login")) return;
  const wrap = el("div"); wrap.id = "login";
  const f = el("form"), inp = el("input"), msg = el("div", "meta"), b = el("button", "btn", T("loginGo"));
  inp.type = "password"; inp.autocomplete = "current-password"; b.type = "submit"; b.style.marginTop = "10px";
  f.append(el("h2", null, T("loginTitle")), inp, b, msg); wrap.append(f); document.body.append(wrap);
  f.onsubmit = async (e) => {
    e.preventDefault();
    const r = await fetch("/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: inp.value }) });
    if (r.ok) location.reload(); else msg.textContent = T("loginBad");
  };
}

// ---------- start ----------
async function start() {
  let cfg = { hit_ttl_seconds: 10, lang: "auto", ask: false };
  try { cfg = await (await fetch("/api/config")).json(); } catch (e) { /* defaults */ }
  LANG = pickLang(cfg.lang);
  DEFAULTS.ttl = cfg.hit_ttl_seconds || 10;
  Object.assign(S, DEFAULTS);
  try { Object.assign(S, JSON.parse(localStorage.getItem(STORE) || "{}")); } catch (e) { /* no storage */ }
  try { for (const [k, v] of JSON.parse(localStorage.getItem("kg-centers") || "[]")) CENTERS.set(k, v); } catch (e) { /* no storage */ }
  markup();
  initGL(); bindCamera(); bindSettings(); askTool();
  if (!cfg.ask) { $("#askMeta").textContent = T("askOff"); $("#askGo").disabled = true; } else $("#askMeta").textContent = T("askHint");
  $("#q").oninput = () => { clearTimeout(qTimer); qTimer = setTimeout(runQuery, 120); };
  $("#qRepo").onchange = runQuery; $("#qKind").onchange = runQuery;
  $("#askTool").onchange = askTool; $("#askGo").onclick = ask;
  $("#stWin").onchange = loadStats; $("#stRepo").onchange = loadStats;
  $("#reset").onclick = () => { Object.assign(S, DEFAULTS, { kGal: {} }); for (const g of G) g.k = 1; save(); bindSettings(); posDirty = true; };
  document.querySelectorAll("nav button").forEach((b) => b.onclick = () => {
    document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("on", x === b));
    document.querySelectorAll(".tab").forEach((t) => (t.hidden = t.id !== "tab-" + b.dataset.tab));
    if (b.dataset.tab === "stats") loadStats();
  });
  statsTimer = setInterval(loadStats, 10000);
  if (window.innerWidth < 760) $("#app").classList.add("collapsed");
  if (window.innerHeight < 760) $("#legend").classList.add("shut");
  resize();
  try { await loadUniverse(); } catch (e) { /* the event stream retries */ }
  if (!G.length) buildScene();
  if (W) fit(false);
  try {
    const recent = await api("/api/activity");
    const list = $("#actList");
    if (!recent.length) list.append(el("div", "meta", T("actNone")));
    for (const p of recent.slice().reverse()) { onMcp(p, true); addActivity(p); }
  } catch (e) { /* login or server down */ }
  status();
  connectEvents();
  requestAnimationFrame(frame);
}
start();
