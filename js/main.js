// GeoOperate atlas: one page, seven tabs, one WebGL canvas shared by the 3D tabs.
// All numbers come from data/*.json, written by tools/build_site.py from runs of GeoOperate on the synthetic Demo Mine.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const $ = (s, el = document) => el.querySelector(s);
const fmt = (v, d = 0) => (v == null || Number.isNaN(+v) ? '-' : Number(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }));
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const p2 = (v) => String(v).padStart(2, '0');
const clockOf = (t, start) => { const s = Math.floor(start + t) % 86400; return `${p2(Math.floor(s / 3600))}:${p2(Math.floor(s / 60) % 60)}`; };
const mmss = (s) => `${Math.floor(s / 60)}:${p2(Math.round(s % 60))}`;
const cache = {};
const load = (n) => (cache[n] ??= fetch(`data/${n}.json`).then((r) => { if (!r.ok) throw new Error(`data/${n}.json: ${r.status}`); return r.json(); }));

// ------------------------------------------------------------------ state colours (truck states in the engine)
const STATES = ['Travel Empty', 'Queue Load', 'Spotting', 'Loading', 'Travel Loaded', 'Queue Dump', 'Spotting Dump',
  'Dumping', 'Blocked', 'Standby', 'Refuelling', 'Down'];
const GROUPS = [
  { name: 'Driving empty', color: '#0284c7', states: [0] },
  { name: 'Driving loaded', color: '#d97706', states: [4] },
  { name: 'Waiting (queue or blocked)', color: '#dc2626', states: [1, 5, 8] },
  { name: 'Spotting, loading, tipping', color: '#16a34a', states: [2, 3, 6, 7] },
  { name: 'Break, refuel or repair', color: '#64748b', states: [9, 10, 11] },
];
const GROUP_OF = []; GROUPS.forEach((g, i) => g.states.forEach((s) => { GROUP_OF[s] = i; }));
const PART_COLORS = { 'Travel Empty': '#0284c7', 'Queue Load': '#ef4444', 'Spotting': '#86efac', 'Loading': '#16a34a',
  'Travel Loaded': '#d97706', 'Queue Dump': '#f87171', 'Spotting Dump': '#4ade80', 'Dumping': '#15803d', 'Blocked': '#991b1b',
  'Standby': '#94a3b8', 'Refuelling': '#64748b', 'Down': '#334155' };
const PART_NAMES = { 'Travel Empty': 'Drive back empty', 'Queue Load': 'Queue at the digger', 'Spotting': 'Spot under the digger',
  'Loading': 'Loading', 'Travel Loaded': 'Haul loaded', 'Queue Dump': 'Queue at the dump', 'Spotting Dump': 'Spot at the dump',
  'Dumping': 'Tip the load', 'Blocked': 'Blocked by traffic', 'Standby': 'Break / blasting', 'Refuelling': 'Refuel', 'Down': 'Breakdown' };
// ------------------------------------------------------------------ light / dark theme (dark by default, shared with the app)
const root = document.documentElement;
const isDark = () => root.dataset.theme !== 'light';
const PAL = {
  dark: { scene: 0x111922, terrain: 0xc4c4c4, ink: '#e6edf3', muted: '#a3b1bf', grid: '#2a3644', labelBg: 'rgba(21,29,39,0.92)', labelLine: '#3b4a5c',
    bar: '#2dd4bf', barOff: '#1f5f59', barText: '#99f6e4', queue: '#f87171', dot: '#2dd4bf', pq: '#fbbf24', p50: '#e6edf3', halo: '#151d27' },
  light: { scene: 0xeef3f6, terrain: 0xffffff, ink: '#1c2530', muted: '#5b6572', grid: '#e5e7eb', labelBg: 'rgba(255,255,255,0.92)', labelLine: '#cbd5e1',
    bar: '#0f766e', barOff: '#99d3cb', barText: '#0b5a54', queue: '#dc2626', dot: '#0f766e', pq: '#b45309', p50: '#1c2530', halo: '#ffffff' },
};
const pal = () => PAL[isDark() ? 'dark' : 'light'];
const themed = { scenes: [], terrains: [], labels: [] };   // scene pieces recoloured when the theme changes

const LEGEND_TRUCKS = GROUPS.map((g) => `<span><i style="background:${g.color}"></i>${g.name}</span>`).join('');

// ------------------------------------------------------------------ renderer, camera, controls (shared)
const canvas = $('#gl'), view = $('#view');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setClearColor(pal().scene);
const camera = new THREE.PerspectiveCamera(45, 1, 2, 30000);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true; controls.dampingFactor = 0.12; controls.screenSpacePanning = true;
controls.minDistance = 40; controls.maxDistance = 6000;

let C = { x: 0, y: 0, z: 430 };                       // scene centre (engine coordinates: x east, y north, z RL)
const V = (x, y, z) => new THREE.Vector3(x - C.x, z - C.z, -(y - C.y));
const sceneFrame = () => {
  const s = new THREE.Scene();
  s.background = new THREE.Color(pal().scene); themed.scenes.push(s);
  s.add(new THREE.HemisphereLight(0xffffff, 0x9aa59a, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 1.5); sun.position.set(-500, 900, 400); s.add(sun);
  return s;
};

function resize() {
  const w = view.clientWidth, h = view.clientHeight;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  camera.aspect = w / h; camera.updateProjectionMatrix();
  active?.onResize?.();
}
new ResizeObserver(resize).observe(view);

// ------------------------------------------------------------------ geometry helpers
function decodeTerrain(t) {
  // heights: running sum of 0.1 m steps; road cells: alternating run lengths (off, on, off, ...)
  const n = t.nx * t.ny, z = new Float32Array(n), road = new Uint8Array(n);
  let q = 0;
  for (let k = 0; k < n; k++) { q += t.dz[k]; z[k] = t.zmin + q * t.scale; }
  let pos = 0, on = 0;
  for (const run of t.roadRuns) { if (on) road.fill(1, pos, Math.min(n, pos + run)); pos += run; on ^= 1; }
  return { ...t, z, road };
}
const terrainCache = new WeakMap();
function terrainGeometry(t) {
  if (terrainCache.has(t)) return terrainCache.get(t);
  const g = decodeTerrain(t), n = g.nx * g.ny;
  const pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
  let zmin = Infinity, zmax = -Infinity;
  for (const v of g.z) { if (v < zmin) zmin = v; if (v > zmax) zmax = v; }
  const lo = new THREE.Color('#c8b79c'), hi = new THREE.Color('#dfe6d2'), rd = new THREE.Color('#a39d93'), c = new THREE.Color();
  for (let j = 0; j < g.ny; j++) for (let i = 0; i < g.nx; i++) {
    const k = j * g.nx + i, x = g.x0 + i * g.cell, y = g.y0 + j * g.cell;
    pos[3 * k] = x - C.x; pos[3 * k + 1] = g.z[k] - C.z; pos[3 * k + 2] = -(y - C.y);
    c.copy(lo).lerp(hi, Math.min(1, Math.max(0, (g.z[k] - zmin) / (zmax - zmin || 1)) ** 0.7));
    if (g.road[k]) c.lerp(rd, 0.55);
    col[3 * k] = c.r; col[3 * k + 1] = c.g; col[3 * k + 2] = c.b;
  }
  const idx = [];
  for (let j = 0; j < g.ny - 1; j++) for (let i = 0; i < g.nx - 1; i++) {
    const a = j * g.nx + i, b = a + 1, d = a + g.nx, e = d + 1;
    idx.push(a, b, d, b, e, d);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  geo.setIndex(idx); geo.computeVertexNormals();
  const out = { geo, zmin, zmax, ext: { x0: g.x0, y0: g.y0, x1: g.x0 + (g.nx - 1) * g.cell, y1: g.y0 + (g.ny - 1) * g.cell } };
  terrainCache.set(t, out);
  return out;
}
function terrainMesh(t, opacity = 1) {
  const { geo } = terrainGeometry(t);
  const mat = new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide, transparent: opacity < 1, opacity,
    depthWrite: opacity >= 1, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1, color: pal().terrain });
  themed.terrains.push(mat);                          // a little dimmer on the dark page
  return new THREE.Mesh(geo, mat);
}

// tubes along polylines (flat engine coordinates [x,y,z,...]); several merged into one mesh
class TubeBuilder {
  constructor(seg = 6) { this.seg = seg; this.pos = []; this.col = []; this.idx = []; }
  add(flat, rx, ry, colorAt, lift = 0) {
    const n = flat.length / 3; if (n < 2) return;
    const P = []; for (let i = 0; i < n; i++) P.push(V(flat[3 * i], flat[3 * i + 1], flat[3 * i + 2] + lift));
    const up = new THREE.Vector3(0, 1, 0), T = new THREE.Vector3(), N = new THREE.Vector3(), B = new THREE.Vector3(), c = new THREE.Color();
    const base = this.pos.length / 3, seg = this.seg;
    for (let i = 0; i < n; i++) {
      T.subVectors(P[Math.min(i + 1, n - 1)], P[Math.max(i - 1, 0)]).normalize();
      N.crossVectors(T, up); if (N.lengthSq() < 1e-6) N.set(1, 0, 0); N.normalize();
      B.crossVectors(N, T).normalize();
      c.set(colorAt(i, flat));
      for (let s = 0; s < seg; s++) {
        const a = (s / seg) * Math.PI * 2, ca = Math.cos(a) * rx, sa = Math.sin(a) * ry;
        this.pos.push(P[i].x + N.x * ca + B.x * sa, P[i].y + N.y * ca + B.y * sa, P[i].z + N.z * ca + B.z * sa);
        this.col.push(c.r, c.g, c.b);
      }
    }
    for (let i = 0; i < n - 1; i++) for (let s = 0; s < seg; s++) {
      const a = base + i * seg + s, b = base + i * seg + ((s + 1) % seg), d = a + seg, e = b + seg;
      this.idx.push(a, d, b, b, d, e);
    }
  }
  mesh(opts = {}) {
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(this.pos, 3));
    geo.setAttribute('color', new THREE.Float32BufferAttribute(this.col, 3));
    geo.setIndex(this.idx); geo.computeVertexNormals();
    return new THREE.Mesh(geo, new THREE.MeshLambertMaterial({ vertexColors: true, ...opts }));
  }
}
const gradeAt = (i, f) => {
  const n = f.length / 3, a = Math.max(0, i - 1), b = Math.min(n - 1, i + 1);
  const dxy = Math.hypot(f[3 * b] - f[3 * a], f[3 * b + 1] - f[3 * a + 1]);
  return dxy > 0.5 ? Math.abs(f[3 * b + 2] - f[3 * a + 2]) / dxy * 100 : 0;
};
const GRADE_BINS = [[3, '#16a34a', 'under 3 %'], [6, '#84cc16', '3-6 %'], [8.5, '#eab308', '6-8.5 %'], [10.5, '#f97316', '8.5-10.5 %'], [99, '#dc2626', 'over 10.5 %']];
const gradeColor = (g) => GRADE_BINS.find((b) => g < b[0])[1];
const ROAD_KIND = { haul: ['#475569', 'Haul road'], pit: ['#7c3aed', 'In-pit road and ramp'], decline: ['#ea580c', 'Decline'],
  level: ['#2563eb', 'Level drive'], drawpoint: ['#db2777', 'Draw point'] };
function roadMesh(roads, mode = 'kind', { r = 4.5, ry = 1.3, lift = 1.2, kinds = null, color = null } = {}) {
  const tb = new TubeBuilder(6);
  for (const rd of roads) {
    if (kinds && !kinds.includes(rd.kind)) continue;
    const isDump = /dump ramp/i.test(rd.name);
    const kc = color || (isDump ? '#78350f' : ROAD_KIND[rd.kind]?.[0] || '#475569');
    tb.add(rd.pts, r, ry, mode === 'grade' ? (i, f) => gradeColor(gradeAt(i, f)) : () => kc, lift);
  }
  return tb.mesh();
}

// text labels: sprites that keep their screen size
function label(text, pos, { size = 0.042 } = {}) {
  const cv = document.createElement('canvas'), ctx = cv.getContext('2d'), fs = 34;
  ctx.font = `600 ${fs}px system-ui, sans-serif`;
  const w = Math.ceil(ctx.measureText(text).width) + 24, h = fs + 18;
  cv.width = w; cv.height = h;
  const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
  const paint = () => {                               // drawn again when the theme changes
    const P = pal();
    ctx.clearRect(0, 0, w, h);
    ctx.font = `600 ${fs}px system-ui, sans-serif`;
    ctx.fillStyle = P.labelBg; ctx.strokeStyle = P.labelLine; ctx.lineWidth = 2;
    ctx.beginPath(); if (ctx.roundRect) ctx.roundRect(1, 1, w - 2, h - 2, 10); else ctx.rect(1, 1, w - 2, h - 2); ctx.fill(); ctx.stroke();
    ctx.fillStyle = P.ink; ctx.textBaseline = 'middle'; ctx.fillText(text, 12, h / 2 + 1);
    tex.needsUpdate = true;
  };
  paint(); themed.labels.push(paint);
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, depthTest: false, sizeAttenuation: false, transparent: true }));
  sp.scale.set(size * w / h, size, 1); sp.center.set(0.5, -0.25); sp.position.copy(pos); sp.renderOrder = 20;
  return sp;
}
function pin(pos, color, h = 22) {
  const g = new THREE.Group();
  const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.9, 0.9, h, 6), new THREE.MeshLambertMaterial({ color }));
  stem.position.y = h / 2; g.add(stem);
  const head = new THREE.Mesh(new THREE.SphereGeometry(4, 12, 8), new THREE.MeshLambertMaterial({ color }));
  head.position.y = h; g.add(head);
  g.position.copy(pos); return g;
}

// trucks and diggers (drawn larger than life)
function truckMesh(scale) {
  const g = new THREE.Group();
  const body = new THREE.Mesh(new THREE.BoxGeometry(9, 2.6, 5.2), new THREE.MeshLambertMaterial({ color: '#0284c7' }));
  body.position.y = 2.4; g.add(body);
  const cab = new THREE.Mesh(new THREE.BoxGeometry(2.4, 2.4, 4.6), new THREE.MeshLambertMaterial({ color: '#1f2937' }));
  cab.position.set(4.6, 3.4, 0); g.add(cab);
  const load = new THREE.Mesh(new THREE.ConeGeometry(2.6, 2.2, 4), new THREE.MeshLambertMaterial({ color: '#7c5b3b' }));
  load.position.set(-0.6, 4.6, 0); load.rotation.y = Math.PI / 4; g.add(load);
  const wheels = new THREE.Mesh(new THREE.BoxGeometry(8, 1.6, 5.6), new THREE.MeshLambertMaterial({ color: '#111827' }));
  wheels.position.y = 0.8; g.add(wheels);
  g.scale.setScalar(scale);
  g.userData = { body, load };
  return g;
}
const DIGGER_COLORS = { Loading: '#16a34a', Ready: '#16a34a', 'Waiting for trucks': '#f59e0b', Down: '#dc2626', Tramming: '#7c3aed', Finished: '#64748b' };
function diggerMesh(scale) {
  const g = new THREE.Group();
  const base = new THREE.Mesh(new THREE.BoxGeometry(7, 2, 6), new THREE.MeshLambertMaterial({ color: '#374151' }));
  base.position.y = 1; g.add(base);
  const house = new THREE.Mesh(new THREE.BoxGeometry(6, 4, 5), new THREE.MeshLambertMaterial({ color: '#facc15' }));
  house.position.y = 4; g.add(house);
  const boom = new THREE.Mesh(new THREE.BoxGeometry(10, 1.2, 1.2), new THREE.MeshLambertMaterial({ color: '#facc15' }));
  boom.position.set(6, 6, 0); boom.rotation.z = -0.5; g.add(boom);
  const lamp = new THREE.Mesh(new THREE.SphereGeometry(1.6, 10, 8), new THREE.MeshLambertMaterial({ color: '#16a34a' }));
  lamp.position.y = 7.4; g.add(lamp);
  g.scale.setScalar(scale);
  g.userData = { lamp, house };
  return g;
}

// keyframes: flat [t, x, y, z, ...]; states: flat [t, code, loaded, ...]
function lerpTrack(k, t, out) {
  const n = k.length / 4;
  if (t <= k[0]) return out.set(k[1], k[2], k[3]);
  if (t >= k[4 * (n - 1)]) return out.set(k[4 * n - 3], k[4 * n - 2], k[4 * n - 1]);
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (k[4 * m] <= t) lo = m; else hi = m; }
  const f = (t - k[4 * lo]) / (k[4 * hi] - k[4 * lo] || 1);
  return out.set(k[4 * lo + 1] + (k[4 * hi + 1] - k[4 * lo + 1]) * f, k[4 * lo + 2] + (k[4 * hi + 2] - k[4 * lo + 2]) * f,
    k[4 * lo + 3] + (k[4 * hi + 3] - k[4 * lo + 3]) * f);
}
function stateAt(s, t, stride = 3) {
  let lo = 0, hi = s.length / stride - 1;
  if (t < s[0]) return 0;
  while (hi > lo) { const m = (lo + hi + 1) >> 1; if (s[stride * m] <= t) lo = m; else hi = m - 1; }
  return lo;
}
const lastBefore = (arr, t, key = (x) => x.t) => { let lo = -1, hi = arr.length - 1; while (hi > lo) { const m = (lo + hi + 1) >> 1; if (key(arr[m]) <= t) lo = m; else hi = m - 1; } return lo; };

// a fleet replay on a scene: trucks and diggers placed at time t
function makeReplay(scene, R, { truckScale = 2.2, diggerScale = 2.2, lift = 1.5 } = {}) {
  const tmp = new THREE.Vector3(), tmp2 = new THREE.Vector3();
  const trucks = R.trucks.map((tr) => { const m = truckMesh(truckScale); scene.add(m); return { ...tr, m, heading: 0 }; });
  const diggers = Object.entries(R.loaders).map(([id, L]) => { const m = diggerMesh(diggerScale); scene.add(m); return { id, ...L, m }; });
  const grp = new THREE.Color();
  function set(t) {
    for (const tr of trucks) {
      lerpTrack(tr.k, t, tmp); lerpTrack(tr.k, t + 4, tmp2);
      const dx = tmp2.x - tmp.x, dy = tmp2.y - tmp.y;
      if (Math.hypot(dx, dy) > 0.4) tr.heading = Math.atan2(dy, dx);
      tr.m.position.copy(V(tmp.x, tmp.y, tmp.z + lift));
      tr.m.rotation.y = tr.heading;
      const i = stateAt(tr.s, t), code = tr.s[3 * i + 1], loaded = tr.s[3 * i + 2];
      tr.state = STATES[code]; tr.group = GROUP_OF[code] ?? 4;
      tr.m.userData.body.material.color.copy(grp.set(GROUPS[tr.group].color));
      tr.m.userData.load.visible = !!loaded;
    }
    for (const d of diggers) {
      const row = d.s[Math.max(0, lastBefore(d.s, t, (x) => x[0]))];
      const st = R.loaderStates[row[1]], p = R.nodes[row[2]];
      if (p) d.m.position.copy(V(p[0], p[1], p[2] + 0.5));
      d.state = st; d.block = row[3];
      d.m.userData.lamp.material.color.set(DIGGER_COLORS[st] || '#64748b');
    }
  }
  return { trucks, diggers, set };
}

// ------------------------------------------------------------------ small SVG charts
function svgEl(w, h) { return `<svg viewBox="0 0 ${w} ${h}" xmlns="http://www.w3.org/2000/svg" role="img" font-family="system-ui, sans-serif">`; }
function niceTicks(lo, hi, n = 5) {
  const span = hi - lo || 1, step0 = span / n, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
  const out = []; for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

// ------------------------------------------------------------------ page plumbing
const TABS = [];
let active = null, activeId = null, playing = false;
const hud = $('#hud'), legend = $('#legend'), ctrls = $('#controls'), text = $('#text'), chart = $('#chart'), loading = $('#loading');

function setHome(tab, target, dist, dir = [0.2, 0.95, 0.9]) {
  const d = new THREE.Vector3(...dir).normalize();
  tab.home = { target: target.clone(), dir: d, dist };
}
function fitDist(radius) {
  const vf = THREE.MathUtils.degToRad(camera.fov), hf = 2 * Math.atan(Math.tan(vf / 2) * camera.aspect);
  return radius / Math.sin(Math.min(vf, hf) / 2);
}
function goHome(tab) {
  const h = tab.home; if (!h) return;
  controls.target.copy(h.target);
  camera.position.copy(h.target).addScaledVector(h.dir, fitDist(h.dist));
  camera.updateProjectionMatrix(); controls.update();
}
function zoom(f) {
  const off = camera.position.clone().sub(controls.target).multiplyScalar(f);
  const len = THREE.MathUtils.clamp(off.length(), controls.minDistance, controls.maxDistance);
  camera.position.copy(controls.target).add(off.setLength(len));
}
$('#viewbtns').addEventListener('click', (e) => {
  const a = e.target.closest('button')?.dataset.act; if (!a || !active) return;
  if (a === 'in') zoom(0.72); else if (a === 'out') zoom(1.38); else goHome(active);
});

function button(label, { pressed = null, cls = '', title = '' } = {}) {
  const b = document.createElement('button'); b.type = 'button'; b.className = `btn ${cls}`; b.innerHTML = label;
  if (pressed !== null) b.setAttribute('aria-pressed', String(!!pressed));
  if (title) b.title = title;
  return b;
}
function group(label, ...els) {
  const g = document.createElement('div'); g.className = 'grp';
  if (label) { const s = document.createElement('span'); s.className = 'lbl'; s.textContent = label; g.append(s); }
  g.append(...els); return g;
}
function toggle(label, on, fn) {
  const b = button(label, { pressed: on });
  b.addEventListener('click', () => { const v = b.getAttribute('aria-pressed') !== 'true'; b.setAttribute('aria-pressed', String(v)); fn(v); });
  return b;
}
function choice(label, options, cur, fn) {
  const btns = options.map(([v, l]) => { const b = button(l, { pressed: v === cur }); b.dataset.v = v; return b; });
  btns.forEach((b) => b.addEventListener('click', () => { btns.forEach((x) => x.setAttribute('aria-pressed', String(x === b))); fn(b.dataset.v); }));
  return group(label, ...btns);
}
function slider(label, min, max, step, val, fn, show = (v) => v) {
  const w = document.createElement('label'); w.className = 'slider';
  w.innerHTML = `<span class="lbl">${label}</span><input type="range" min="${min}" max="${max}" step="${step}" value="${val}"><output></output>`;
  const inp = $('input', w), out = $('output', w);
  const upd = () => { out.textContent = show(+inp.value); fn(+inp.value); };
  inp.addEventListener('input', upd); out.textContent = show(val);
  return { el: w, input: inp, set: (v) => { inp.value = v; out.textContent = show(+v); } };
}
const kpi = (v, k) => `<div class="kpi"><div class="v">${v}</div><div class="k">${k}</div></div>`;

// play / pause / speed / time slider shared by the replay tabs
function playbar(tab, duration, speeds, start, onTime) {
  tab.t = tab.t ?? 0; tab.speed = tab.speed ?? speeds[1][0];
  const play = button('&#9654; Play', { cls: 'primary' });
  const setPlay = (v) => { playing = v; play.innerHTML = v ? '&#10074;&#10074; Pause' : '&#9654; Play'; };
  play.addEventListener('click', () => { if (tab.t >= duration - 1) tab.t = 0; setPlay(!playing); });
  const sp = choice('Speed', speeds.map(([v, l]) => [String(v), l]), String(tab.speed), (v) => { tab.speed = +v; });
  const sl = slider('Time', 0, duration, 10, tab.t, (v) => { tab.t = v; onTime(v); }, (v) => clockOf(v, start));
  tab.tick = (dt) => {
    if (!playing) return;
    tab.t = Math.min(duration, tab.t + dt * tab.speed);
    if (tab.t >= duration) setPlay(false);
    sl.set(tab.t); onTime(tab.t);
  };
  tab.setPlay = setPlay;
  return [group('', play), sp, sl.el];
}

let showToken = 0;
async function show(id) {
  const tab = TABS.find((t) => t.id === id) || TABS[0], token = ++showToken;
  if (active?.home) active.view = { pos: camera.position.clone(), target: controls.target.clone() };
  playing = false;
  activeId = tab.id;
  for (const b of $('#tabs').children) b.setAttribute('aria-selected', String(b.dataset.id === tab.id));
  $('#tabs').querySelector(`[data-id="${tab.id}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  history.replaceState(null, '', `#${tab.id}`);
  loading.hidden = false; hud.innerHTML = ''; legend.innerHTML = ''; ctrls.innerHTML = ''; text.innerHTML = '';
  try {
    await (tab.ready ??= tab.build(tab));
  } catch (err) {
    tab.ready = null; loading.hidden = true; text.innerHTML = `<h2>Could not load this tab</h2><p class="note">${esc(err.message)}</p>`; console.error(err); return;
  }
  if (token !== showToken) return;               // another tab was picked while this one loaded
  active = tab;
  hud.innerHTML = ''; legend.innerHTML = ''; ctrls.innerHTML = ''; text.innerHTML = '';
  if (tab.C) C = tab.C;
  const is3d = !!tab.scene;
  $('#panel').classList.toggle('wide', tab.kind === 'text');
  $('.stage').hidden = tab.kind === 'text';
  canvas.style.visibility = is3d ? 'visible' : 'hidden';
  $('#viewbtns').hidden = !is3d;
  chart.hidden = tab.kind !== 'chart';
  controls.maxPolarAngle = tab.below ? Math.PI : Math.PI * 0.49;
  ctrls.append(...(tab.controls ? tab.controls() : []));
  text.innerHTML = tab.text ? tab.text() : '';
  legend.innerHTML = tab.legend ? tab.legend() : '';
  resize();
  if (is3d) {
    if (tab.view) { camera.position.copy(tab.view.pos); controls.target.copy(tab.view.target); controls.update(); } else goHome(tab);
  }
  tab.onShow?.();
  loading.hidden = true;
}

let last = performance.now();
function frame(now) {
  requestAnimationFrame(frame);
  const dt = Math.min(0.1, (now - last) / 1000); last = now;
  if (!active || document.hidden) return;
  active.tick?.(dt);
  if (active.scene) { controls.update(); active.update?.(dt); renderer.render(active.scene, camera); }
}
requestAnimationFrame(frame);

// ------------------------------------------------------------------ shared scene pieces
const pitCentre = (M) => { const c = centreOn(M); return { x: c.x, y: c.y, z: (c.z0 + c.z1) / 2 }; };
function centreOn(mine) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, z0 = Infinity, z1 = -Infinity;
  for (const r of mine.roads) for (let i = 0; i < r.pts.length; i += 3) {
    x0 = Math.min(x0, r.pts[i]); x1 = Math.max(x1, r.pts[i]); y0 = Math.min(y0, r.pts[i + 1]); y1 = Math.max(y1, r.pts[i + 1]);
    z0 = Math.min(z0, r.pts[i + 2]); z1 = Math.max(z1, r.pts[i + 2]);
  }
  return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, z0, z1, r: Math.hypot(x1 - x0, y1 - y0) / 2 };
}
const NODE_STYLE = { dump: '#b45309', workshop: '#0f766e', junction: '#64748b', loader: '#ca8a04' };
function siteLabels(nodes, { which = ['dump', 'workshop'], extra = [] } = {}) {
  const g = new THREE.Group();
  for (const [id, n] of Object.entries(nodes)) {
    if (!which.includes(n.kind)) continue;
    const p = V(n.p[0], n.p[1], n.p[2]);
    g.add(pin(p, NODE_STYLE[n.kind] || '#334155', 18));
    g.add(label(n.name || id, p.clone().add(new THREE.Vector3(0, 26, 0))));
  }
  for (const [txt, p] of extra) g.add(label(txt, p));
  return g;
}

// ------------------------------------------------------------------ tab 1: the mine
TABS.push({
  id: 'mine', n: 1, title: 'The mine', kind: '3d',
  async build(tab) {
    const M = await load('openpit'); tab.M = M;
    const c = centreOn(M); C = tab.C = pitCentre(M);
    const s = tab.scene = sceneFrame();
    tab.terrain = terrainMesh(M.terrain); s.add(tab.terrain);
    tab.roadsKind = roadMesh(M.roads, 'kind'); tab.roadsGrade = roadMesh(M.roads, 'grade'); tab.roadsGrade.visible = false;
    s.add(tab.roadsKind, tab.roadsGrade);
    const loaders = Object.entries(M.nodes).filter(([, n]) => n.kind === 'loader');
    tab.labels = siteLabels(M.nodes, { which: ['dump', 'workshop'] });
    for (const [id, n] of loaders) tab.labels.add(pin(V(n.p[0], n.p[1], n.p[2]), NODE_STYLE.loader, 12));
    for (const id of M.junctions) { const n = M.nodes[id]; if (n) tab.labels.add(pin(V(n.p[0], n.p[1], n.p[2]), NODE_STYLE.junction, 8)); }
    s.add(tab.labels);
    if (M.blocks) {
      const b = M.blocks, n = b.g.length, box = new THREE.BoxGeometry(b.size * 0.92, b.size * 0.92, b.size * 0.92);
      const im = new THREE.InstancedMesh(box, new THREE.MeshLambertMaterial(), n), mtx = new THREE.Matrix4(), col = new THREE.Color();
      const gmax = Math.max(...b.g), lo = new THREE.Color('#fde047'), hi = new THREE.Color('#b91c1c');
      for (let i = 0; i < n; i++) {
        mtx.makeTranslation(V(b.xyz[3 * i], b.xyz[3 * i + 1], b.xyz[3 * i + 2])); im.setMatrixAt(i, mtx);
        im.setColorAt(i, col.copy(lo).lerp(hi, Math.min(1, Math.log(b.g[i] / b.cutoff) / Math.log(gmax / b.cutoff))));
      }
      im.visible = false; tab.blocks = im; s.add(im);
    }
    tab.mode = 'kind';
    setHome(tab, new THREE.Vector3(0, 0, 0), c.r * 1.2);
  },
  legend() {
    const t = TABS[0];
    const roads = t.mode === 'grade' ? GRADE_BINS.map((b) => `<span><i style="background:${b[1]}"></i>${b[2]}</span>`).join('')
      : `<span><i style="background:${ROAD_KIND.haul[0]}"></i>Haul road</span><span><i style="background:${ROAD_KIND.pit[0]}"></i>In-pit ramp</span><span><i style="background:#78350f"></i>Dump ramp</span>`;
    const pins = `<span><i style="background:${NODE_STYLE.loader}"></i>Digging face</span><span><i style="background:${NODE_STYLE.junction}"></i>Junction</span>`;
    const blocks = t.blocks?.visible ? `<span><i style="background:linear-gradient(90deg,#fde047,#b91c1c)"></i>Ore blocks (${t.M.blocks.element} ${t.M.blocks.unit}, low to high)</span>` : '';
    return roads + pins + blocks;
  },
  controls() {
    const t = this;
    return [
      choice('Roads', [['kind', 'By type'], ['grade', 'By grade']], t.mode, (v) => { t.mode = v; t.roadsKind.visible = v === 'kind'; t.roadsGrade.visible = v === 'grade'; legend.innerHTML = t.legend(); }),
      group('', toggle('Ore blocks', t.blocks?.visible, (v) => {
        t.blocks.visible = v; t.terrain.material.opacity = v ? 0.28 : 1; t.terrain.material.transparent = v; t.terrain.material.depthWrite = !v;
        t.terrain.material.needsUpdate = true; legend.innerHTML = t.legend();
      }), toggle('Labels', true, (v) => { t.labels.visible = v; })),
    ];
  },
  text() {
    const M = this.M, s = M.stats, d = M.design;
    const routes = Object.entries(M.routes).map(([n, r]) => `<tr><td>${esc(n)}</td><td>${esc(r.loader)} &rarr; ${esc(s.dumps[r.dump] || r.dump)}</td>
      <td class="num">${fmt(r.distLoadedM)} m</td><td class="num">${fmt(r.cycleMin, 1)} min</td><td class="num">${fmt(r.needed, 1)}</td></tr>`).join('');
    return `<h2>The mine and its road network</h2>
      <p>This is the open-pit stage of the <b>Demo Mine</b>, a synthetic mine that ships with GeoOperate (no real data).
      The pit is mined in ${d.stages.length} pushbacks (${d.stages.map((x) => `${esc(x.name)} to RL ${fmt(x.floorRL)}`).join(', ')})
      in ${fmt(d.benchHeight)} m benches. Haul roads lead from the digging faces to a crusher, a waste dump and a workshop with a fuel bay.</p>
      <div class="kpis">${kpi(`${fmt(s.roadKm, 1)} km`, 'of road in the network')}${kpi(s.junctions, 'junctions (stop signs)')}
      ${kpi(s.loadingPoints, 'digging faces with a road')}${kpi(`${s.trucks} &times; ${s.payloadT.join('/')} t`, 'haul trucks')}
      ${kpi(Object.keys(s.diggers).length, `diggers (${Object.values(s.diggers).map((x) => `${fmt(x.bucketM3)} m&sup3;`).join(', ')} buckets)`)}
      ${kpi(`${fmt(s.maxGradePct, 1)} %`, 'steepest 20 m of road')}</div>
      <p>Drag to turn the model, pinch or use + / &minus; to zoom, &#8634; to go back. Colour the roads <b>by grade</b> to see
      the ramps: speed on each stretch depends on its grade, the truck's power and its load.
      <b>Ore blocks</b> shows the synthetic block model above the ${fmt(M.blocks?.cutoff, 2)} ${esc(M.blocks?.unit || '')} cut-off.</p>
      <h3>Routes in the first shift</h3>
      <table class="t"><tr><th>Route</th><th>From &rarr; to</th><th class="num">Haul</th><th class="num">Cycle, no traffic</th><th class="num">Trucks to keep the digger busy</th></tr>${routes}</table>
      <p class="note">Cycle with no traffic and trucks needed: GeoOperate's own estimate from the road profile and the truck's speed on grade, before any queueing.
      The mining plan has ${s.blocks} blocks over ${s.planDays} days (${fmt(s.planOreT / 1e6, 2)} Mt ore, ${fmt(s.planWasteT / 1e6, 2)} Mt waste).</p>
      <h3>How a site like this is made</h3>
      <p>A ground surface and a filled Excel template are enough: <code>geooperate new-site</code> routes the haul roads on the
      surface at the grade limit, cuts them in and lists every value it had to assume; <code>geooperate check</code> reports
      grades, bends and connections. Underground, the tunnels come from the survey's as-built solid.</p>`;
  },
});

// ------------------------------------------------------------------ tab 2: one haul cycle
TABS.push({
  id: 'cycle', n: 2, title: 'One haul cycle', kind: '3d',
  async build(tab) {
    const [M, CY] = await Promise.all([load('openpit'), load('cycle')]); tab.M = M; tab.CY = CY;
    C = tab.C = pitCentre(M);
    const s = tab.scene = sceneFrame();
    s.add(terrainMesh(M.terrain), roadMesh(M.roads, 'kind', { color: '#94a3b8', r: 3.5 }));
    s.add(siteLabels(M.nodes, { which: ['dump'] }));
    tab.paths = {};
    for (const [rt, c] of Object.entries(CY)) {
      const k = c.example.k, flat = []; for (let i = 0; i < k.length; i += 4) flat.push(k[i + 1], k[i + 2], k[i + 3]);
      const tb = new TubeBuilder(6); tb.add(flat, 5.5, 2, () => '#f59e0b', 1.6);
      const m = tb.mesh({ transparent: true, opacity: 0.85 }); m.visible = false; s.add(m); tab.paths[rt] = m;
    }
    tab.truck = truckMesh(3); s.add(tab.truck);
    tab.digger = diggerMesh(3); s.add(tab.digger);
    tab.route = Object.keys(CY)[0]; tab.t = 0; tab.speed = 10;
    const c = centreOn(M);
    setHome(tab, new THREE.Vector3(0, 0, 0), c.r * 1.2);
    tab.useRoute = (rt) => {
      tab.route = rt; tab.t = 0;
      for (const [k, m] of Object.entries(tab.paths)) m.visible = k === rt;
      const ex = CY[rt].example;
      // the digger stands where the truck loads (the truck position during Loading)
      const ld = ex.states.find((x) => x[2] === 'Loading'), p = new THREE.Vector3();
      lerpTrack(ex.k, ld ? ld[0] : 0, p);
      tab.digger.position.copy(V(p.x + 10, p.y + 6, p.z + 0.5));
      tab.place(0);
    };
    const tmp = new THREE.Vector3(), tmp2 = new THREE.Vector3();
    tab.place = (t) => {
      const ex = CY[tab.route].example;
      lerpTrack(ex.k, t, tmp); lerpTrack(ex.k, t + 4, tmp2);
      if (Math.hypot(tmp2.x - tmp.x, tmp2.y - tmp.y) > 0.4) tab.heading = Math.atan2(tmp2.y - tmp.y, tmp2.x - tmp.x);
      tab.truck.position.copy(V(tmp.x, tmp.y, tmp.z + 1.5)); tab.truck.rotation.y = tab.heading || 0;
      const seg = ex.states.find((x) => t >= x[0] && t < x[1]) || (t < ex.states[0][0] ? ex.states[0] : ex.states[ex.states.length - 1]);
      const code = STATES.indexOf(seg[2]);
      tab.truck.userData.body.material.color.set(GROUPS[GROUP_OF[code] ?? 4].color);
      const loadedPart = ['Travel Loaded', 'Queue Dump', 'Spotting Dump', 'Dumping'].includes(seg[2]) || (seg[2] === 'Loading' && t > (seg[0] + seg[1]) / 2);
      tab.truck.userData.load.visible = loadedPart;
      tab.digger.userData.lamp.material.color.set(seg[2] === 'Loading' ? '#16a34a' : '#f59e0b');
      tab.now = seg;
      const cur = $('#cyc-cursor'); if (cur) cur.style.left = `calc(${(t / ex.totalS) * 100}% - 1px)`;
      const st = $('#cyc-state'); if (st) st.innerHTML = `<b>${mmss(t)}</b> &nbsp;${esc(PART_NAMES[seg[2]] || seg[2])}`;
      document.querySelectorAll('.parts [data-p]').forEach((el) => el.classList.toggle('now', el.dataset.p === seg[2]));
      hud.innerHTML = `<span class="chip">${esc(ex.truck)} on ${esc(tab.route)}</span><span class="chip"><b>${mmss(t)}</b> / ${mmss(ex.totalS)}</span>`;
    };
    tab.useRoute(tab.route);
  },
  legend: () => LEGEND_TRUCKS,
  controls() {
    const t = this, ex = () => t.CY[t.route].example;
    const out = [choice('Route', Object.keys(t.CY).map((r) => [r, r]), t.route, (v) => { t.useRoute(v); text.innerHTML = t.text(); bar.input.max = ex().totalS; bar.set(0); })];
    const play = button('&#9654; Play', { cls: 'primary' });
    const setPlay = (v) => { playing = v; play.innerHTML = v ? '&#10074;&#10074; Pause' : '&#9654; Play'; };
    play.addEventListener('click', () => { if (t.t >= ex().totalS - 0.5) t.t = 0; setPlay(!playing); });
    const bar = slider('Time', 0, ex().totalS, 1, t.t, (v) => { t.t = v; t.place(v); }, (v) => mmss(v));
    out.push(group('', play), choice('Speed', [['5', '5&times;'], ['10', '10&times;'], ['30', '30&times;']], String(t.speed), (v) => { t.speed = +v; }), bar.el);
    t.tick = (dt) => {
      if (!playing) return;
      t.t = Math.min(ex().totalS, t.t + dt * t.speed); bar.set(t.t); t.place(t.t);
      if (t.t >= ex().totalS) setPlay(false);
    };
    return out;
  },
  onShow() { this.place(this.t); },
  text() {
    const c = this.CY[this.route], ex = c.example, tot = ex.totalS;
    const bar = ex.states.map(([a, b, st]) => `<span style="width:${((b - a) / tot) * 100}%;background:${PART_COLORS[st]}" title="${esc(PART_NAMES[st])}"></span>`).join('');
    const parts = (obj, total) => Object.entries(obj).sort((a, b) => STATES.indexOf(a[0]) - STATES.indexOf(b[0])).map(([p, v]) => `
      <i class="sw" style="background:${PART_COLORS[p]}"></i><span data-p="${esc(p)}">${esc(PART_NAMES[p] || p)}</span><span class="num">${mmss(v)}</span><span class="num">${fmt(v / total * 100, 0)} %</span>`).join('');
    const exParts = {}; for (const [a, b, st] of ex.states) exParts[st] = (exParts[st] || 0) + (b - a);
    return `<h2>One haul cycle</h2>
      <p>A truck's day is a loop: drive empty to the digger, queue, spot under the bucket, load, haul up the ramp loaded,
      tip at the dump or crusher, and drive back. This is one real cycle from the simulated shift: truck <b>${esc(ex.truck)}</b>
      on <b>${esc(this.route)}</b>, starting at ${esc(ex.startClock)}, carrying ${fmt(ex.tons, 1)} t of ${esc(ex.material.toLowerCase())}.</p>
      <div id="cyc-state" class="note"></div>
      <div class="bar">${bar}<span class="cursor" id="cyc-cursor"></span></div>
      <div class="parts">${parts(exParts, tot)}<b></b><b>Total</b><b class="num">${mmss(tot)}</b><b></b></div>
      <h3>Average over the shift</h3>
      <p>${fmt(c.n)} cycles on this route: mean <b>${fmt(c.meanTotalS / 60, 1)} min</b> (P10 ${fmt(c.p10S / 60, 1)}, P90 ${fmt(c.p90S / 60, 1)} min).
      With no traffic at all GeoOperate estimates <b>${fmt(c.est.cycleMin, 1)} min</b> for the same road (${fmt(c.est.distLoadedM)} m haul,
      ${fmt(c.est.passes)} bucket passes): the difference is time spent waiting at the digger, behind other trucks, and at breaks.</p>
      <div class="parts">${parts(c.meanS, c.meanTotalS)}</div>
      <p class="note">Travel times come from the truck's speed on each grade (power, payload, rolling resistance, speed limits,
      acceleration and braking); loading time from bucket size, fill and pass time, with random variation turned on.</p>`;
  },
});

// ------------------------------------------------------------------ tab 3: queues and match factor
TABS.push({
  id: 'match', n: 3, title: 'Queues and match factor', kind: 'chart',
  async build(tab) { tab.D = await load('match'); tab.n = tab.D.rows.find((r) => r.perDigger === 4) ? 4 : tab.D.rows[0].perDigger; },
  onResize() { this.draw?.(); },
  onShow() { this.draw(); },
  controls() {
    const t = this, rows = t.D.rows;
    const sl = slider('Trucks per digger', rows[0].perDigger, rows[rows.length - 1].perDigger, 1, t.n, (v) => { t.n = v; t.draw(); text.innerHTML = t.text(); });
    return [sl.el];
  },
  draw() {
    const D = this.D, rows = D.rows, el = chart, W = Math.max(300, el.clientWidth - 24), H = Math.max(240, el.clientHeight - 16);
    const two = W < 560, m = { l: 50, r: 40, t: two ? 52 : 34, b: 50 }, w = W - m.l - m.r, h = H - m.t - m.b;
    const tmax = Math.max(...rows.map((r) => r.tons)) * 1.1, qmax = Math.max(1, ...rows.map((r) => r.queueLoadMin)) * 1.15;
    const x = (i) => m.l + (i + 0.5) * (w / rows.length), bw = (w / rows.length) * 0.62;
    const yT = (v) => m.t + h - (v / tmax) * h, yQ = (v) => m.t + h - (v / qmax) * h;
    const P = pal();
    let s = svgEl(W, H);
    for (const v of niceTicks(0, tmax, 5)) s += `<line x1="${m.l}" x2="${m.l + w}" y1="${yT(v)}" y2="${yT(v)}" stroke="${P.grid}"/><text x="${m.l - 6}" y="${yT(v) + 4}" font-size="11" text-anchor="end" fill="${P.muted}">${fmt(v / 1000)}k</text>`;
    for (const v of niceTicks(0, qmax, 4)) s += `<text x="${m.l + w + 6}" y="${yQ(v) + 4}" font-size="11" fill="${P.queue}">${fmt(v, v < 2 ? 1 : 0)}</text>`;
    rows.forEach((r, i) => {
      const on = r.perDigger === this.n;
      s += `<rect x="${x(i) - bw / 2}" y="${yT(r.tons)}" width="${bw}" height="${m.t + h - yT(r.tons)}" rx="3" fill="${on ? P.bar : P.barOff}"/>`;
      s += `<text x="${x(i)}" y="${m.t + h + 16}" font-size="12" text-anchor="middle" fill="${P.ink}" font-weight="${on ? 700 : 400}">${r.perDigger}</text>`;
      if (on) s += `<text x="${x(i)}" y="${yT(r.tons) - 6}" font-size="12" text-anchor="middle" font-weight="700" fill="${P.barText}">${fmt(r.tons)} t</text>`;
    });
    s += `<polyline fill="none" stroke="${P.queue}" stroke-width="2.5" points="${rows.map((r, i) => `${x(i)},${yQ(r.queueLoadMin)}`).join(' ')}"/>`;
    rows.forEach((r, i) => { s += `<circle cx="${x(i)}" cy="${yQ(r.queueLoadMin)}" r="${r.perDigger === this.n ? 6 : 4}" fill="${P.queue}" stroke="${P.halo}" stroke-width="1.5"/>`; });
    s += `<text x="${m.l + w / 2}" y="${m.t + h + 36}" font-size="12" text-anchor="middle" fill="${P.muted}">Trucks per digger (both diggers)</text>`;
    s += `<text x="4" y="16" font-size="12.5" fill="${P.barText}" font-weight="700">&#9632; Tonnes per shift (bars, left)</text>`;
    s += `<text x="${two ? 4 : W - 4}" y="${two ? 34 : 16}" font-size="12.5" fill="${P.queue}" font-weight="700" text-anchor="${two ? 'start' : 'end'}">&#9679; Queue at the digger, min per load (line, right)</text>`;
    el.innerHTML = s + '</svg>';
  },
  text() {
    const D = this.D, rows = D.rows, r = rows.find((x) => x.perDigger === this.n), prev = rows.find((x) => x.perDigger === this.n - 1);
    const add = prev ? r.tons - prev.tons : null;
    const mf = Object.entries(r.match).map(([rt, v]) => `${esc(rt)} ${fmt(v, 2)}`).join(', ');
    const best = rows.reduce((a, b) => (b.costPerT < a.costPerT ? b : a));
    return `<h2>Queues and match factor</h2>
      <p>How many trucks does a digger need? Too few and the digger stands idle between trucks; too many and the trucks queue
      at the digger. Move the slider: each step is a full 12-hour shift of the open pit run in GeoOperate with that many
      trucks on each of the two diggers (mean of ${D.seeds.length} runs with different random seeds).</p>
      <div class="kpis">${kpi(`${fmt(r.tons)} t`, `per shift with ${r.trucks} trucks`)}${kpi(`${fmt(r.tPerH)} t/h`, 'over the measured hours')}
      ${kpi(`${fmt(r.queueLoadMin, 1)} min`, 'queue at the digger per load')}${kpi(`${fmt(r.diggerUtilPct, 0)} %`, 'digger time spent loading')}
      ${kpi(`${fmt(r.cycleMin, 1)} min`, 'mean truck cycle')}${kpi(`$${fmt(r.costPerT, 2)}`, 'cost per tonne (demo rates)')}</div>
      <p>${add != null ? `Going from ${this.n - 1} to ${this.n} trucks per digger adds <b>${fmt(add)} t</b> per shift (${fmt(add / prev.tons * 100, 0)} %).` : 'One truck per digger leaves each digger idle most of the time.'}
      Match factor (trucks &divide; trucks needed to keep the digger busy): ${mf}.</p>
      <h3>What the match factor says</h3>
      <p>GeoOperate estimates the trucks a digger needs from the cycle time with no traffic divided by the loading time
      (${Object.entries(D.needed).map(([rt, v]) => `${esc(rt)}: ${fmt(v, 1)}`).join(', ')}). Below a match of 1 the digger waits for trucks;
      above 1 the trucks wait for the digger, so each extra truck adds less. In these runs the lowest cost per tonne is at
      ${best.perDigger} trucks per digger.</p>
      <p>In the app the <b>fleet sizer</b> runs this sweep for your own site; <code>geooperate whatif</code> compares one change
      (a truck more or less, a digger down, a road closed) against the base case.</p>`;
  },
});

// ------------------------------------------------------------------ tab 4: shift replay
function replayText(R, title, intro) {
  const k = R.kpis;
  const dg = Object.entries(k.byLoader).map(([id, v]) => `<tr><td>${esc(id)}</td><td class="num">${fmt(v.loads)}</td><td class="num">${fmt(v.tons)}</td><td class="num">${fmt(v.utilPct, 0)} %</td></tr>`).join('');
  const dm = Object.values(k.byDump).filter((v) => v.loads).map((v) => `<tr><td>${esc(v.name)}</td><td class="num">${fmt(v.loads)}</td><td class="num">${fmt(v.tons)}</td><td></td></tr>`).join('');
  const st = Object.entries(k.stateHours).sort((a, b) => b[1] - a[1]).map(([s, h]) => `<i class="sw" style="background:${PART_COLORS[s]}"></i><span>${esc(PART_NAMES[s] || s)}</span><span class="num">${fmt(h, 1)} h</span><span></span>`).join('');
  return `<h2>${title}</h2>${intro}
    <div class="kpis">${kpi(`${fmt(k.tons)} t`, `moved in ${fmt(k.hours, 1)} measured hours`)}${kpi(`${fmt(k.tPerH)} t/h`, 'production rate')}
    ${kpi(fmt(k.trips), 'truck loads')}${kpi(`${fmt(k.truckAvailability, 1)} %`, 'truck availability')}
    ${kpi(`${fmt(k.litresPerT, 2)} L/t`, 'truck fuel per tonne')}${kpi(`$${fmt(k.costPerT, 2)}`, 'cost per tonne (demo rates)')}</div>
    <h3>Now in the replay</h3><ul class="events" id="rp-events"></ul>
    <h3>Diggers and dumps</h3>
    <table class="t"><tr><th></th><th class="num">Loads</th><th class="num">Tonnes</th><th class="num">Loading</th></tr>${dg}${dm}</table>
    <h3>Where the truck hours went</h3><div class="parts">${st}</div>
    <p class="note">The first ${fmt(R.warmS / 60)} minutes are a warm-up and are not counted in the totals. Breaks, shift change and
    blasting stop the trucks (grey); a breakdown sends the truck to the workshop.</p>`;
}
function replayHud(tab, R, t) {
  const si = lastBefore(R.series, t), s = R.series[Math.max(0, si)] || { tons: 0 };
  const wait = tab.rp.trucks.filter((x) => x.group === 2).length, moving = tab.rp.trucks.filter((x) => x.group <= 1).length;
  const win = R.windows.find((w) => t >= w.a && t < w.b);
  hud.innerHTML = `<span class="chip"><b>${clockOf(t, R.startClock)}</b></span><span class="chip"><b>${fmt(si >= 0 ? s.tons : 0)}</b> t moved</span>
    <span class="chip">${moving} driving &middot; ${wait} waiting</span>${win ? `<span class="chip">${win.kind === 'blast' ? 'Blasting' : win.kind === 'change' ? 'Shift change' : 'Crib break'}</span>` : ''}`;
  const ev = $('#rp-events');
  if (ev && (tab.lastEv == null || Math.abs(t - tab.lastEv) > 20)) {
    tab.lastEv = t;
    const i = lastBefore(R.log, t), items = R.log.slice(Math.max(0, i - 4), i + 1).reverse();
    const dg = tab.rp.diggers.map((d) => `<li><b>${esc(d.id)}</b>${esc(d.state)}${d.block ? ` &middot; block ${esc(d.block)}` : ''}</li>`).join('');
    ev.innerHTML = dg + (items.length ? items.map((e) => `<li><b>${e.clock}</b>${esc(e.msg)}</li>`).join('') : '<li>No events yet</li>');
  }
}
TABS.push({
  id: 'replay', n: 4, title: 'Shift replay', kind: '3d',
  async build(tab) {
    const [M, R] = await Promise.all([load('openpit'), load('replay_openpit')]); tab.M = M; tab.R = R;
    C = tab.C = pitCentre(M);
    const s = tab.scene = sceneFrame();
    s.add(terrainMesh(M.terrain), roadMesh(M.roads, 'kind', { color: '#8b95a3', r: 3.5 }));
    tab.labels = siteLabels(M.nodes, { which: ['dump', 'workshop'] }); s.add(tab.labels);
    tab.rp = makeReplay(s, R, { truckScale: 3.4, diggerScale: 3 });
    tab.t = tab.t ?? 3 * 3600;
    tab.rp.set(tab.t);
    setHome(tab, new THREE.Vector3(0, 0, 0), centreOn(M).r * 1.2);
  },
  legend: () => LEGEND_TRUCKS,
  controls() {
    const t = this;
    return [...playbar(t, t.R.durationS, [[60, '60&times;'], [240, '240&times;'], [900, '900&times;']], t.R.startClock, (v) => { t.rp.set(v); replayHud(t, t.R, v); }),
      group('', toggle('Labels', true, (v) => { t.labels.visible = v; }))];
  },
  onShow() { this.rp.set(this.t); this.lastEv = null; replayHud(this, this.R, this.t); },
  text() {
    const R = this.R;
    return replayText(R, 'Shift replay', `<p>A full ${fmt(R.durationS / 3600)}-hour day shift of the open pit, starting at ${clockOf(0, R.startClock)}:
      ${R.trucks.length} trucks on ${Object.keys(R.loaders).length} diggers, with random variation, breakdowns, a crib break,
      shift change and a blast. Press <b>Play</b> or drag the time slider. Every position, state and total below is the engine's
      own record of this run.</p>`);
  },
});

// ------------------------------------------------------------------ tab 5: underground
TABS.push({
  id: 'underground', n: 5, title: 'Underground', kind: '3d', below: true,
  async build(tab) {
    const U = await load('underground'); tab.U = U; const R = tab.R = U.replay;
    const c = centreOn(U);
    C = tab.C = { x: c.x, y: c.y, z: (c.z0 + c.z1) / 2 };   // the underground scene has its own centre
    const s = tab.scene = sceneFrame();
    tab.surface = terrainMesh(U.terrain, 0.3); s.add(tab.surface);
    s.add(roadMesh(U.roads, 'kind', { r: 3.2, ry: 3.2, lift: 0, kinds: ['decline', 'level', 'drawpoint'] }));
    s.add(roadMesh(U.roads, 'kind', { r: 3.2, ry: 1.2, lift: 1, kinds: ['haul', 'pit'], color: '#94a3b8' }));
    // stopes: boxes along strike, dipping
    tab.stopes = new THREE.Group();
    const lv = U.levels, cl = (z) => new THREE.Color().setHSL(0.08 + 0.5 * (lv.indexOf(Math.round(z)) / Math.max(1, lv.length - 1)), 0.6, 0.55);
    for (const st of U.stopes) {
      const az = THREE.MathUtils.degToRad(st.strike), dip = THREE.MathUtils.degToRad(st.dip), dd = az + Math.PI / 2;
      const S = new THREE.Vector3(Math.sin(az), 0, -Math.cos(az)), H = new THREE.Vector3(Math.sin(dd), 0, -Math.cos(dd));
      const D = H.multiplyScalar(Math.cos(dip)).add(new THREE.Vector3(0, -Math.sin(dip), 0)), U3 = D.clone().negate();
      const N = new THREE.Vector3().crossVectors(S, U3).normalize();
      const m = new THREE.Mesh(new THREE.BoxGeometry(st.length, st.height, st.width),
        new THREE.MeshLambertMaterial({ color: cl(st.z), transparent: true, opacity: 0.55 }));
      m.matrix.makeBasis(S, U3, N).setPosition(V(st.x, st.y, st.z)); m.matrixAutoUpdate = false;
      tab.stopes.add(m);
    }
    s.add(tab.stopes);
    // labels: portal, crusher, levels
    tab.labels = new THREE.Group();
    const lvl = {};
    for (const r of U.roads) { const m = /^L(\d+)/.exec(r.name); if (m && r.kind === 'level' && !lvl[m[1]]) lvl[m[1]] = r.pts.slice(0, 3); }
    for (const [n, p] of Object.entries(lvl)) tab.labels.add(label(`Level ${n} (RL ${fmt(p[2])})`, V(p[0], p[1], p[2] + 6), { size: 0.036 }));
    if (U.portal) tab.labels.add(label('Portal (pit floor)', V(U.portal[0], U.portal[1], U.portal[2] + 10), { size: 0.036 }));
    const cr = U.nodes.CR01; if (cr) tab.labels.add(label(cr.name, V(cr.p[0], cr.p[1], cr.p[2] + 14), { size: 0.036 }));
    s.add(tab.labels);
    tab.rp = makeReplay(s, R, { truckScale: 1.4, diggerScale: 1.4, lift: 0 });
    tab.t = tab.t ?? 3 * 3600; tab.rp.set(tab.t);
    const cu = centreOn({ roads: U.roads.filter((r) => ['decline', 'level', 'drawpoint'].includes(r.kind)) });
    setHome(tab, V(cu.x, cu.y, (cu.z0 + cu.z1) / 2), Math.max(cu.r, (cu.z1 - cu.z0) / 2) * 1.35, [0.85, 0.3, 0.75]);
  },
  legend: () => `<span><i style="background:${ROAD_KIND.decline[0]}"></i>Decline</span><span><i style="background:${ROAD_KIND.level[0]}"></i>Level drive</span><span><i style="background:${ROAD_KIND.drawpoint[0]}"></i>Draw point</span>${LEGEND_TRUCKS}`,
  controls() {
    const t = this;
    return [...playbar(t, t.R.durationS, [[60, '60&times;'], [240, '240&times;'], [900, '900&times;']], t.R.startClock, (v) => { t.rp.set(v); replayHud(t, t.R, v); }),
      group('', toggle('Surface', true, (v) => { t.surface.visible = v; }), toggle('Stopes', true, (v) => { t.stopes.visible = v; }),
        toggle('Labels', true, (v) => { t.labels.visible = v; }))];
  },
  onShow() { this.rp.set(this.t); this.lastEv = null; replayHud(this, this.R, this.t); },
  text() {
    const U = this.U, s = U.stats, R = this.R, k = R.kpis, cy = U.cycles;
    const intro = `<p>The next stage of the Demo Mine: a decline from the pit floor at ${fmt(U.declineGradePct)} % to ${U.levels.length} levels
      ${fmt(U.levelInterval)} m apart, ${s.stopes} stopes and two LHDs loading ${s.trucks} &times; ${s.payloadT.join('/')} t trucks, which haul up the
      decline and the pit ramps to the crusher. Decline ${fmt(s.km.Decline, 2)} km, level drives ${fmt(s.km['Level drives'], 2)} km.
      ${s.oneLane ? 'The decline is single-lane with passing bays: loaded trucks have priority, empty trucks wait in a bay.' : ''}</p>
      <p>Mean cycle: ${Object.entries(cy).map(([rt, c]) => `${esc(rt)} <b>${fmt(c.meanTotalS / 60, 1)} min</b> (no-traffic estimate ${fmt(c.est.cycleMin, 1)} min)`).join('; ')}.
      Trucks spent <b>${fmt(k.stateHours.Blocked || 0, 1)} truck-hours</b> waiting for the single-lane decline to clear.
      Turn the surface off and drag to look from below.</p>`;
    return replayText(R, 'Underground: decline, levels and LHDs', intro);
  },
  update() {},
});

// ------------------------------------------------------------------ tab 6: uncertainty
TABS.push({
  id: 'uncertainty', n: 6, title: 'Uncertainty P10/P50/P90', kind: 'chart',
  async build(tab) { tab.D = await load('uncertainty'); tab.key = 'tons'; },
  onResize() { this.draw?.(); },
  onShow() { this.draw(); },
  controls() {
    const t = this;
    return [choice('Show', Object.entries(t.D.labels).map(([k, l]) => [k, l.replace(' (USD)', '').replace('Fuel, litres per tonne', 'Fuel L/t')]), t.key, (v) => { t.key = v; t.draw(); text.innerHTML = t.text(); })];
  },
  draw() {
    const D = this.D, key = this.key, v = D.runs[key].slice().sort((a, b) => a - b), q = D.q[key];
    const W = Math.max(300, chart.clientWidth - 24), H = Math.max(240, chart.clientHeight - 16), m = { l: 20, r: 20, t: 46, b: 56 };
    const w = W - m.l - m.r, h = H - m.t - m.b;
    let lo = v[0], hi = v[v.length - 1]; const pad = (hi - lo || Math.abs(hi) * 0.01 || 1) * 0.12; lo -= pad; hi += pad;
    const x = (u) => m.l + ((u - lo) / (hi - lo)) * w;
    const nb = 24, bins = {}, cnt = {};
    for (const u of v) { const b = Math.min(nb - 1, Math.floor(((u - lo) / (hi - lo)) * nb)); cnt[b] = (cnt[b] || 0) + 1; }
    const r = Math.max(2, Math.min(9, w / nb / 2.4, h / (2.1 * Math.max(...Object.values(cnt)) + 1)));
    const P = pal();
    let s = svgEl(W, H);
    for (const tk of niceTicks(lo, hi, 6)) s += `<line x1="${x(tk)}" x2="${x(tk)}" y1="${m.t}" y2="${m.t + h}" stroke="${P.grid}"/><text x="${x(tk)}" y="${m.t + h + 18}" font-size="11" text-anchor="middle" fill="${P.muted}">${fmt(tk, Math.abs(tk) < 10 ? 2 : 0)}</text>`;
    for (const u of v) {
      const b = Math.min(nb - 1, Math.floor(((u - lo) / (hi - lo)) * nb)); bins[b] = (bins[b] || 0) + 1;
      const cy = m.t + h - r - (bins[b] - 1) * r * 2.1;
      s += `<circle cx="${m.l + (b + 0.5) * (w / nb)}" cy="${Math.max(m.t + r, cy)}" r="${r}" fill="${P.dot}" fill-opacity="0.75"/>`;
    }
    for (const [p, col] of [['p10', P.pq], ['p50', P.p50], ['p90', P.pq]]) {
      const near = p !== 'p50' && Math.abs(x(q[p]) - x(q.p50)) < 36, ly = near ? m.t - 28 : m.t - 12;
      s += `<line x1="${x(q[p])}" x2="${x(q[p])}" y1="${ly + 4}" y2="${m.t + h}" stroke="${col}" stroke-width="2" stroke-dasharray="5 4"/>`;
      s += `<text x="${x(q[p])}" y="${ly}" font-size="12" text-anchor="middle" font-weight="700" fill="${col}">${p.toUpperCase()}</text>`;
    }
    s += `<text x="${m.l + w / 2}" y="${m.t + h + 40}" font-size="12" text-anchor="middle" fill="${P.muted}">${esc(D.labels[key])} - one dot per simulated shift (${D.n} shifts)</text>`;
    chart.innerHTML = s + '</svg>';
  },
  text() {
    const D = this.D, q = D.q;
    const dp = (k) => (k === 'tons' || k === 'tPerH' ? 0 : k === 'truckAvailability' ? 1 : k === 'costPerT' ? 3 : 3);
    const rows = Object.entries(D.labels).map(([k, l]) => `<tr${k === this.key ? ' style="font-weight:700"' : ''}><td>${esc(l)}</td><td class="num">${fmt(q[k].p10, dp(k))}</td><td class="num">${fmt(q[k].p50, dp(k))}</td><td class="num">${fmt(q[k].p90, dp(k))}</td></tr>`).join('');
    const vr = D.variability || {}, bd = D.breakdowns || {};
    return `<h2>Uncertainty: P10 / P50 / P90</h2>
      <p>One run is one possible shift. GeoOperate repeats the same shift with different random seeds, so loading times,
      spotting, tipping, speeds and breakdowns come out differently each time, and reports the spread. Here the open-pit shift
      was run <b>${D.n} times</b>.</p>
      <table class="t"><tr><th></th><th class="num">P10</th><th class="num">P50</th><th class="num">P90</th></tr>${rows}
      <tr><td>Mean truck cycle, min</td><td class="num">${fmt(D.cycleMin.p10, 2)}</td><td class="num">${fmt(D.cycleMin.p50, 2)}</td><td class="num">${fmt(D.cycleMin.p90, 2)}</td></tr></table>
      <p><b>P10</b> is the value that 10 % of the runs came out below, <b>P50</b> the middle run and <b>P90</b> the value 90 % stayed below.
      A plan that needs the P90 tonnes is likely to fall short; P10 is a cautious figure for a commitment.</p>
      <h3>What varies</h3>
      <ul><li>Loading time CV ${fmt((vr.loadCV || 0) * 100)} %, spotting ${fmt((vr.spotCV || 0) * 100)} %, tipping ${fmt((vr.dumpCV || 0) * 100)} %, speed ${fmt((vr.speedCV || 0) * 100)} % (log-normal)</li>
      <li>Breakdowns: ${Object.entries(bd).map(([k, b]) => `${esc(k)} every ${fmt(b.mtbfH)} h on average, ${fmt(b.mttrH)} h to repair`).join('; ')}</li></ul>
      <p class="note">Command line: <code>geooperate run site.json --replications ${D.n}</code>. The same seed always gives the same result.</p>`;
  },
});

// ------------------------------------------------------------------ tab 7: how to use it
TABS.push({
  id: 'use', n: 7, title: 'How to use it', kind: 'text',
  async build(tab) { tab.meta = await load('meta'); },
  text() {
    const gh = 'https://github.com/herawantomy/geooperate/blob/main/';
    const app = (f) => `app/?site=${encodeURIComponent(`../../examples/${f}`)}`;
    return `<h2>How to use GeoOperate</h2>
      <h3>Try the full app here</h3>
      <p>The complete GeoOperate app runs in this browser, with nothing to install: the same files as <code>geooperate app</code>,
      on the two synthetic demo sites. Edit the fleet, diggers, dumps and roads, run a shift or a whole mining plan,
      replay it, look at the results and download them (CSV, JSON, shift brief, project file).</p>
      <p><a class="appbtn" href="${app('demo_open_pit.json')}">Open the full app: open pit</a>
      <a class="appbtn" href="${app('demo_underground.json')}">Underground</a></p>
      <p class="note">The app is made for a computer screen (a tablet works; a phone is small for it). Your own site file
      opens with <b>Open site file</b> and stays in this browser only; nothing is uploaded. Changes are kept in this browser.</p>
      <h3>On your own computer</h3>
      <p>GeoOperate runs on any computer with Python 3.11 or newer and a browser, with no internet connection needed:
      the 3D library ships with the package.</p>
      <h3>Install and open the demos</h3>
      <pre class="cmd">pip install geooperate
pip install "geooperate[run]"   <span class="c"># + engine for runs without the browser</span>
geooperate demo open-pit        <span class="c"># the open pit on this page, in the app</span>
geooperate demo underground     <span class="c"># the underground stage</span></pre>
      <h3>Your own mine in five steps</h3>
      <pre class="cmd">geooperate template -o my_site.xlsx --example-surface demo.asc
<span class="c"># fill in my_site.xlsx: fleet, diggers, dumps, routes, roster, sequence</span>
geooperate new-site --surface ground.asc --template my_site.xlsx -o my_site.json
geooperate check my_site.json
geooperate app --site my_site.json</pre>
      <h3>Without the browser</h3>
      <pre class="cmd">geooperate run my_site.json --hours 12 -o results.json --report report.xlsx
geooperate run my_site.json --replications 40           <span class="c"># P10 / P50 / P90</span>
geooperate whatif my_site.json --scenario digger-down:EX01:4
geooperate brief my_site.json -o brief.html             <span class="c"># one-page shift brief</span></pre>
      <pre class="cmd">from geooperate.runner import run
res = run("my_site.json", hours=12)
print(res["kpis"]["tPerH"], res["kpis"]["byRoute"])</pre>
      <h3>Tutorials and reference</h3>
      <ul>
        <li><a href="${gh}docs/tutorial_open_pit.md">Tutorial 1: your open pit</a></li>
        <li><a href="${gh}docs/tutorial_underground.md">Tutorial 2: your underground mine</a></li>
        <li><a href="${gh}docs/tutorial_actual_data.md">Tutorial 3: calibrate and validate with actual data</a></li>
        <li><a href="${gh}docs/daily_use.md">Every day: today's fleet, what-if, shift brief, run history</a></li>
        <li><a href="${gh}docs/new_site.md">Building a site</a> &middot; <a href="${gh}docs/config_schema.md">every configuration field</a> &middot; <a href="${gh}docs/underground.md">underground networks</a></li>
        <li><a href="${gh}README.md">README</a> &middot; <a href="${gh}CHANGELOG.md">changelog</a> &middot; <a href="https://github.com/herawantomy/geooperate/issues">questions and issues</a></li>
      </ul>
      <h3>About this page</h3>
      <p class="note">Built ${esc(this.meta.built)} from GeoOperate ${esc(this.meta.version)} (engine run with ${esc(this.meta.engine)}).
      Data: ${esc(this.meta.data)}. Rebuild with <code>python tools/build_site.py</code>; the page is static files only.
      MIT licence; three.js is bundled under its MIT licence.</p>`;
  },
});

// ------------------------------------------------------------------ theme switch
function applyTheme() {
  const P = pal(), dark = isDark();
  renderer.setClearColor(P.scene);
  for (const sc of themed.scenes) sc.background.set(P.scene);
  for (const m of themed.terrains) m.color.set(P.terrain);
  for (const paint of themed.labels) paint();
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark ? '#0d131a' : '#f6f7f5');
  const b = $('#themebtn');
  if (b) { const l = `Switch to ${dark ? 'light' : 'dark'} theme`; b.setAttribute('aria-label', l); b.title = l; }
  if (active?.kind === 'chart') active.draw?.();
}
$('#themebtn')?.addEventListener('click', () => {
  root.dataset.theme = isDark() ? 'light' : 'dark';
  try { localStorage.setItem('geooperate.theme', root.dataset.theme); } catch { /* storage off */ }
  applyTheme();
});
applyTheme();

// ------------------------------------------------------------------ start
const nav = $('#tabs');
for (const t of TABS) {
  const b = document.createElement('button');
  b.type = 'button'; b.setAttribute('role', 'tab'); b.dataset.id = t.id; b.innerHTML = `<span class="n">${t.n}</span>${esc(t.title)}`;
  b.addEventListener('click', () => show(t.id));
  nav.append(b);
}
const _show = show;
window.addEventListener('hashchange', () => { const id = location.hash.slice(1); if (id && id !== activeId) _show(id); });
load('meta').then((m) => { $('#built').textContent = ` Built ${m.built} with GeoOperate ${m.version}.`; }).catch(() => {});
_show(location.hash.slice(1) || 'mine');
