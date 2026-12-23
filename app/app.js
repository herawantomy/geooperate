// GeoOperate app: layout wiring, 3D scene, live insights, inspector and analysis tools.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { Simulation, defaultConfig, buildNetwork, pointAt, terrainZ, siteTerrain, legBetween, travel, estimateCycles,
  validateNetwork, runHeadless, runReplications, STATES, STATE_COLORS, STATUS_COLORS, truckStatus, isWasteMaterial } from './sim.js?v=20261223163342';
import { createBlockLayer } from './blocks.js?v=20261223163342';
import { openWhatIf, openFleetStatus, openBrief } from './ops.js?v=20261223163342';

import { $, $$, fmt, hhmm, dhm, p2, download, csv } from './util.js?v=20261223163342';
import { siteStore, recentSites, saveRecent, addRecent, dropRecent, siteRef, DEMO_SITES } from './sites.js?v=20261223163342';
// calendar of a mining plan: sim hour h -> date (plan.startDate at the shift start clock + h); UTC so no daylight saving
function planDate(h) {
  const d0 = cfg.plan?.startDate ? Date.parse(`${cfg.plan.startDate}T00:00:00Z`) : NaN;
  return isNaN(d0) ? null : new Date(d0 + ((cfg.startClock || 0) + h * 3600) * 1000);
}
function whenH(h, time = true) {
  if (h === null || h === undefined) return '-';
  const d = planDate(h);
  if (!d) return time ? `${fmt(h, 1)} h` : `day ${Math.floor(h / 24) + 1}`;
  return `${p2(d.getUTCDate())}/${p2(d.getUTCMonth() + 1)}/${d.getUTCFullYear()}${time ? ` ${p2(d.getUTCHours())}:${p2(d.getUTCMinutes())}` : ''}`;
}

// ================================================================== state
// a site file (terrain + roads + configuration) replaces the built-in sample: index.html?site=<url>
// or index.html?site=local:<key> for a site opened from disk (kept in this browser's IndexedDB)
// open a site.json from disk: keep it in IndexedDB, then restart the app on ?site=local:<key>
async function openSiteFile(file) {
  if (!file) return;
  let j;
  try { j = JSON.parse(await file.text()); } catch (e) { modal('Open site', `<p class="note">${file.name} is not a JSON file (${e.message}).</p>`); return; }
  if (!j || typeof j !== 'object' || !(j.terrain || j.network)) {
    modal('Open site', `<p class="note">${file.name} is not a site file: a site has <code>terrain</code> and <code>network</code>. A project saved with Save project opens with Open project.</p>`); return;
  }
  const name = j.name || file.name.replace(/\.json$/i, '');
  const key = `${name}|${file.name}`.replace(/[^\w.|-]+/g, '_').slice(0, 120);
  try { await siteStore.put(key, JSON.stringify(j)); } catch (e) { modal('Open site', `<p class="note">The browser could not store the site (${e.message || e}).</p>`); return; }
  addRecent(name, `local:${key}`);
  location.search = siteRef(`local:${key}`);
}
function pickSiteFile() { const i = document.createElement('input'); i.type = 'file'; i.accept = '.json,application/json'; i.onchange = () => openSiteFile(i.files[0]); i.click(); }

// tell `geooperate app` this tab is open, so the server stops by itself once every app tab is closed. The pings run
// in a worker (not slowed down in a background tab); a plain file server answers 404 and the pings stop.
(async () => {
  try { if (!(await fetch('/__alive', { cache: 'no-store' })).ok) return; } catch { return; }
  const src = `setInterval(() => fetch('${location.origin}/__alive', { cache: 'no-store' }).catch(() => {}), 3000);`;
  try { new Worker(URL.createObjectURL(new Blob([src], { type: 'text/javascript' }))); }
  catch { setInterval(() => fetch('/__alive', { cache: 'no-store' }).catch(() => {}), 3000); }
  addEventListener('pagehide', () => navigator.sendBeacon('/__bye', ''));
})();

const SITE_URL = new URLSearchParams(location.search).get('site');
let site = null, siteError = '';
if (SITE_URL?.startsWith('local:')) {
  try {
    const text = await siteStore.get(SITE_URL.slice(6));
    if (text) site = JSON.parse(text); else { siteError = 'This site is no longer stored in this browser. Open the site file again (Open site).'; dropRecent(SITE_URL); }
  } catch (e) { siteError = `The stored site could not be read (${e.message || e}).`; console.warn('site not loaded', SITE_URL, e); }
} else if (SITE_URL) {
  try { site = await fetch(SITE_URL).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }); }
  catch (e) { siteError = `The site ${SITE_URL} could not be loaded (${e.message || e}).`; console.warn('site not loaded', SITE_URL, e); }
}
if (site && SITE_URL) addRecent(site.name || SITE_URL.split('/').pop(), SITE_URL);
const CFG_VERSION = 3, CFG_KEY = `geooperate.cfg.${site?.name || 'sample'}`;
// fingerprint of the site's own configuration: a saved copy made from another build of the site is dropped
const hashText = (s) => { let h = 2166136261; for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619); return (h >>> 0).toString(36); };
const SITE_CFG_HASH = hashText(JSON.stringify(site?.config ? site.config : defaultConfig()));
const baseConfig = () => ({ ...(site?.config ? structuredClone(site.config) : defaultConfig()), version: CFG_VERSION, siteHash: SITE_CFG_HASH });
let cfgDropped = false;
let cfg = loadLocalConfig() || baseConfig();
let net = buildNetwork(site);
let sim = new Simulation(cfg, net);
const ORIGIN = net.origin || [0, 0];
let running = true, runSpeed = 4, selected = { kind: 'project', id: null }, colorMode = 'status', camMode = 'free';
let scenarios = [], insightTab = 'production', legendOn = true, extraRoutes = [];
// legend / minimap minimised (remembered; on a narrow screen both start minimised)
const ovMin = (k) => { const v = localStorage.getItem(`geooperate.${k}Min`); return v === null ? innerWidth <= 720 : v === '1'; };
let legendMin = ovMin('legend'), minimapMin = ovMin('minimap');
let planWeek = null, ffToken = 0, planRun = null;      // week of the plan the live run started from; background-run guard
// truck status colours: the engine's four plus Down (red-brown) and Standby (grey)
const STATUS_X = { ...STATUS_COLORS, down: '#8b3a1e', standby: '#6b7280' };
const statusOf = (t) => (t.state === 'Down' ? 'down' : t.state === 'Standby' ? 'standby' : truckStatus(t));
const DEFAULT_CV = { loadCV: 0.1, spotCV: 0.15, dumpCV: 0.15, speedCV: 0.05 };
const DISPLAY = Object.assign({ labels: true, contours: true, berms: true, shadows: true, terrain: 'elevation' },
  JSON.parse(localStorage.getItem('geooperate.display') || '{}'));

function loadLocalConfig() {
  try {
    const c = JSON.parse(localStorage.getItem(CFG_KEY) || 'null');
    if (!c || c.version !== CFG_VERSION) return null;
    if (c.siteHash !== SITE_CFG_HASH) { cfgDropped = true; localStorage.removeItem(CFG_KEY); return null; }   // site file changed
    return c;
  } catch { return null; }
}
// undo / redo: every saved configuration change is one step
const HIST = { list: [], at: -1 };
function pushHistory() {
  const s = JSON.stringify(cfg);
  if (HIST.list[HIST.at] === s) return;
  HIST.list.splice(HIST.at + 1); HIST.list.push(s); if (HIST.list.length > 60) HIST.list.shift(); HIST.at = HIST.list.length - 1;
  syncUndoButtons();
}
function syncUndoButtons() {
  const u = document.querySelector('[data-cmd="undo"]'), r = document.querySelector('[data-cmd="redo"]');
  if (u) u.disabled = HIST.at <= 0; if (r) r.disabled = HIST.at >= HIST.list.length - 1;
}
function stepHistory(d) {
  const i = HIST.at + d; if (i < 0 || i >= HIST.list.length) return;
  HIST.at = i; cfg = JSON.parse(HIST.list[i]);
  try { localStorage.setItem(CFG_KEY, HIST.list[i]); } catch { /* storage off */ }
  syncUndoButtons(); resetSim();
}
function saveLocalConfig() { cfg.siteHash = SITE_CFG_HASH; try { localStorage.setItem(CFG_KEY, JSON.stringify(cfg)); } catch { /* storage off */ } pushHistory(); }

// ================================================================== 3D scene
const vp = $('#viewport');
const renderer = new THREE.WebGLRenderer({ antialias: true });
const DPR = Math.min(1.5, window.devicePixelRatio || 1);
renderer.setPixelRatio(DPR);
renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.outputColorSpace = THREE.SRGBColorSpace; renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.05;
vp.appendChild(renderer.domElement);
const scene = new THREE.Scene();
scene.background = new THREE.Color('#c9d3db');
scene.fog = new THREE.Fog('#c9d3db', 1600, 3600);
const camera = new THREE.PerspectiveCamera(45, 1, 1, 8000);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true; controls.maxPolarAngle = Math.PI * 0.495;
const hemi = new THREE.HemisphereLight('#eef4ff', '#7a5f45', 1.0); scene.add(hemi);
const sun = new THREE.DirectionalLight('#fff4e0', 2.0); sun.position.set(-500, 700, 350); sun.castShadow = true;
sun.shadow.mapSize.set(4096, 4096); Object.assign(sun.shadow.camera, { left: -900, right: 900, top: 900, bottom: -900, near: 10, far: 2500 });
sun.shadow.bias = -0.0004; sun.shadow.normalBias = 0.6; scene.add(sun, sun.target);
function applySceneTheme() {
  const dark = document.documentElement.dataset.theme === 'dark', bg = dark ? '#1b2430' : '#c9d3db';
  scene.background.set(bg); scene.fog.color.set(bg); hemi.intensity = dark ? 0.85 : 0.95;
}
applySceneTheme();
// scene frame: centre and size of the road network; heights shown relative to ZREF
const NODES = Object.values(net.nodes);
const CX = NODES.reduce((a, n) => a + n.p[0], 0) / NODES.length, CY = NODES.reduce((a, n) => a + n.p[1], 0) / NODES.length;
const RADIUS = Math.max(400, ...NODES.map((n) => Math.hypot(n.p[0] - CX, n.p[1] - CY))) + 150;
const ZREF = Math.round(NODES.reduce((a, n) => a + n.p[2], 0) / NODES.length);
scene.fog.near = RADIUS * 2.5; scene.fog.far = RADIUS * 6; camera.far = RADIUS * 12; camera.updateProjectionMatrix();
Object.assign(sun.shadow.camera, { left: -RADIUS * 1.3, right: RADIUS * 1.3, top: RADIUS * 1.3, bottom: -RADIUS * 1.3, near: 10, far: RADIUS * 6 });
sun.target.position.set(CX, 0, -CY); sun.position.set(CX - RADIUS * 0.7, RADIUS * 1.1, -CY + RADIUS * 0.5);
const w3 = (x, y, z) => new THREE.Vector3(x, z - ZREF, -y);       // local (E,N,Z) -> three (x, up, -north)
const hash = (x, y) => { const s = Math.sin(x * 12.9898 + y * 78.233) * 43758.5453; return s - Math.floor(s); };

const TERR = siteTerrain(site);
const TZ = TERR.fn;
function terrainGrid() {
  if (TERR.grid) return TERR.grid;
  const nx = 321, ny = 321, cell = 2200 / 320, x0 = -900, y0 = -1100, z = new Float32Array(nx * ny);
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) z[j * nx + i] = terrainZ(x0 + i * cell, y0 + j * cell);
  return { x0, y0, cell, nx, ny, z };
}
const GRID = terrainGrid();
let ZMIN = Infinity, ZMAX = -Infinity;
for (const v of GRID.z) { if (v < ZMIN) ZMIN = v; if (v > ZMAX) ZMAX = v; }
const ELEV = ['#3f7273', '#4f8a7c', '#6e9a72', '#9aa66d', '#c2b27f', '#e2d4ad'].map((c) => new THREE.Color(c));
function elevColor(t) {
  t = Math.max(0, Math.min(0.9999, t)) * (ELEV.length - 1); const i = Math.floor(t);
  return ELEV[i].clone().lerp(ELEV[i + 1], t - i);
}
// relief shading is baked into the vertex colours from the sun direction, so the terrain does not need to cast
// shadows (that would draw millions of triangles a second time every frame); trucks and diggers still cast them
const SUN_DIR = new THREE.Vector3(-0.7, 1.1, 0.5).normalize();
function terrainColors(geo) {
  const pos = geo.attributes.position, nrm = geo.attributes.normal, road = geo.userData.road, off = geo.userData.offset || new THREE.Vector3();
  const colors = new Float32Array(pos.count * 3);
  const cFloor = new THREE.Color('#8a7560'), cBench = new THREE.Color('#b39a78'), cFace = new THREE.Color('#7d5d45'), cNatural = new THREE.Color('#c4a983');
  const cRoad = new THREE.Color(DISPLAY.terrain === 'elevation' ? '#bfbab0' : '#b9a684');
  const zTop = ZMIN + (ZMAX - ZMIN) * 0.62, c = new THREE.Color();
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i) + off.x, y = -(pos.getZ(i) + off.z), z = pos.getY(i) + off.y + ZREF;
    const ny_ = nrm.getY(i), slope = 1 - ny_;
    if (road && road[i]) c.copy(cRoad);
    else if (DISPLAY.terrain === 'elevation') {
      c.copy(elevColor((z - ZMIN) / (ZMAX - ZMIN || 1)));
      if (slope > 0.25) c.offsetHSL(0, -0.04, -Math.min(0.1, (slope - 0.25) * 0.3));
    } else {
      c.copy(z > zTop ? cNatural : z < ZMIN + 8 ? cFloor : cBench);
      if (slope > 0.25) c.lerp(cFace, Math.min(1, (slope - 0.25) * 2.2));
    }
    c.offsetHSL(0, 0, (hash(Math.round(x / 3), Math.round(y / 3)) - 0.5) * 0.03);
    const lam = Math.max(0, nrm.getX(i) * SUN_DIR.x + ny_ * SUN_DIR.y + nrm.getZ(i) * SUN_DIR.z);
    c.multiplyScalar(0.5 + 0.55 * lam);
    colors[i * 3] = c.r; colors[i * 3 + 1] = c.g; colors[i * 3 + 2] = c.b;
  }
  geo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
}
const DETAIL = TERR.detail;
const inDetail = (x, y, pad = 0) => DETAIL && x > DETAIL.x0 + pad && y > DETAIL.y0 + pad
  && x < DETAIL.x0 + (DETAIL.nx - 1) * DETAIL.cell - pad && y < DETAIL.y0 + (DETAIL.ny - 1) * DETAIL.cell - pad;
// terrain in tiles; each tile has a full-resolution level and a 4x coarser level for far away (THREE.LOD), and tiles
// outside the view are not drawn (frustum culling per tile)
const TILE = 128, tileMeshes = [], terrainGroup = new THREE.Group(); scene.add(terrainGroup);
const MAT_T = new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide });
function tileGeometry(G, i0, j0, i1, j1, step, skip) {
  const xs = [], ys = [];
  for (let i = i0; i < i1; i += step) xs.push(i); xs.push(i1);
  for (let j = j0; j < j1; j += step) ys.push(j); ys.push(j1);
  const nx = xs.length, ny = ys.length, pos = new Float32Array(nx * ny * 3), road = G.road ? new Uint8Array(nx * ny) : null;
  const c = w3(G.x0 + (i0 + i1) / 2 * G.cell, G.y0 + (j0 + j1) / 2 * G.cell, ZREF);
  for (let b = 0; b < ny; b++) for (let a = 0; a < nx; a++) {
    const k = ys[b] * G.nx + xs[a], v = w3(G.x0 + xs[a] * G.cell, G.y0 + ys[b] * G.cell, G.z[k]), q = b * nx + a;
    pos[q * 3] = v.x - c.x; pos[q * 3 + 1] = v.y - c.y; pos[q * 3 + 2] = v.z - c.z;
    if (road) road[q] = G.road[k];
  }
  const idx = new Uint32Array((nx - 1) * (ny - 1) * 6); let n = 0;
  for (let b = 0; b < ny - 1; b++) for (let a = 0; a < nx - 1; a++) {
    if (skip && skip(G.x0 + (xs[a] + xs[a + 1]) / 2 * G.cell, G.y0 + (ys[b] + ys[b + 1]) / 2 * G.cell)) continue;
    const k = b * nx + a; idx[n++] = k; idx[n++] = k + 1; idx[n++] = k + nx; idx[n++] = k + 1; idx[n++] = k + nx + 1; idx[n++] = k + nx;
  }
  if (!n) return null;
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setIndex(new THREE.BufferAttribute(idx.subarray(0, n), 1)); g.computeVertexNormals();
  g.userData.road = road; g.userData.offset = c; terrainColors(g); g.computeBoundingSphere();
  return { g, c };
}
function addTiled(G, skip, farM) {
  for (let j0 = 0; j0 < G.ny - 1; j0 += TILE) for (let i0 = 0; i0 < G.nx - 1; i0 += TILE) {
    const i1 = Math.min(i0 + TILE, G.nx - 1), j1 = Math.min(j0 + TILE, G.ny - 1);
    const lod = new THREE.LOD(); let any = false;
    for (const [step, dist] of [[1, 0], [4, farM]]) {
      const t = tileGeometry(G, i0, j0, i1, j1, step, skip); if (!t) continue;
      const m = new THREE.Mesh(t.g, MAT_T); m.receiveShadow = true; m.name = 'terrain';
      tileMeshes.push(m); lod.addLevel(m, dist); lod.position.copy(t.c); any = true;
    }
    if (any) terrainGroup.add(lod);
  }
}
function buildTerrain() {
  addTiled(GRID, DETAIL ? (x, y) => inDetail(x, y, GRID.cell) : null, GRID.cell * TILE * 3);
  if (DETAIL) addTiled(DETAIL, null, 650);
  return terrainGroup;
}
const terrainMeshes = () => tileMeshes;
// contour lines by marching squares on the terrain grid (minor and index contours)
const contourGroup = new THREE.Group(); scene.add(contourGroup);
function buildContours() {
  contourGroup.clear();
  contoursFor(GRID, DETAIL ? (x, y) => inDetail(x, y, 0) : null, 1);
  if (DETAIL) contoursFor(DETAIL, null, 2);                       // 2 m sampling is enough for 5 m contours
  contourGroup.visible = DISPLAY.contours;
}
function subGrid(G, st) {
  const nx = Math.floor((G.nx - 1) / st) + 1, ny = Math.floor((G.ny - 1) / st) + 1, z = new Float32Array(nx * ny);
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) z[j * nx + i] = G.z[j * st * G.nx + i * st];
  return { x0: G.x0, y0: G.y0, cell: G.cell * st, nx, ny, z };
}
function contoursFor(G0, skip, st = 1) {
  const G = st === 1 ? G0 : subGrid(G0, st);
  const { x0, y0, cell, nx, ny, z } = G, relief = ZMAX - ZMIN;
  const iv = relief > 250 ? 10 : 5, major = iv * 5, minorPts = [], majorPts = [];
  const P = (i, j, zz) => w3(x0 + i * cell, y0 + j * cell, zz + 0.35);
  for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
    if (skip && skip(x0 + (i + 0.5) * cell, y0 + (j + 0.5) * cell)) continue;
    const a = z[j * nx + i], b = z[j * nx + i + 1], c = z[(j + 1) * nx + i + 1], d = z[(j + 1) * nx + i];
    const lo = Math.min(a, b, c, d), hi = Math.max(a, b, c, d);
    for (let L = Math.ceil(lo / iv) * iv; L <= hi; L += iv) {
      if (L === lo || L === hi) continue;
      const pts = [];
      const e = (za, zb, ia, ja, ib, jb) => { if ((za < L) !== (zb < L)) { const t = (L - za) / (zb - za); pts.push(P(ia + (ib - ia) * t, ja + (jb - ja) * t, L)); } };
      e(a, b, i, j, i + 1, j); e(b, c, i + 1, j, i + 1, j + 1); e(c, d, i + 1, j + 1, i, j + 1); e(d, a, i, j + 1, i, j);
      const out = L % major === 0 ? majorPts : minorPts;
      for (let k = 0; k + 1 < pts.length; k += 2) out.push(pts[k], pts[k + 1]);
    }
  }
  const dark = document.documentElement.dataset.theme === 'dark';
  for (const [pts, op] of [[minorPts, 0.22], [majorPts, 0.5]]) {
    const g = new THREE.BufferGeometry().setFromPoints(pts);
    contourGroup.add(new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: dark ? '#0b1218' : '#2b2a24', transparent: true, opacity: op })));
  }
}
const terrain = buildTerrain(); buildContours();
// underground: half-transparent ground with its contours, so the topography and the workings below show together
const UG_GROUND = 0.5;
if (site?.underground) { MAT_T.opacity = DISPLAY.groundOpacity ?? UG_GROUND; MAT_T.transparent = true; MAT_T.depthWrite = false; MAT_T.needsUpdate = true; }

function ribbon(pts, width, color, lift = 0.35) {
  const verts = [], idx = [];
  for (let i = 0; i < pts.length; i++) {
    const a = pts[Math.max(0, i - 1)], b = pts[Math.min(pts.length - 1, i + 1)];
    const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1, nx = -dy / L * width / 2, ny = dx / L * width / 2;
    const p = pts[i];
    verts.push(...w3(p[0] + nx, p[1] + ny, p[2] + lift).toArray(), ...w3(p[0] - nx, p[1] - ny, p[2] + lift).toArray());
    if (i < pts.length - 1) { const k = i * 2; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); }
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(verts, 3)); g.setIndex(idx); g.computeVertexNormals();
  const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color, roughness: 0.95, side: THREE.DoubleSide })); m.receiveShadow = true; return m;
}
// safety berm: triangular windrow offset from the road centre line
function berm(pts, off, base = 1.4, height = 0.9, color = '#a88f6f') {
  // safety windrow beside the road, laid on the ground at its own position; left out where the ground beside the
  // road is more than 1.5 m off the road level (pit crest, fill batter), so it never hangs in the air
  const verts = [], idx = [], ok = [];
  for (let i = 0; i < pts.length; i++) {
    const a = pts[Math.max(0, i - 1)], b = pts[Math.min(pts.length - 1, i + 1)];
    const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1, nx = -dy / L, ny = dx / L, p = pts[i];
    const gz = TZ(p[0] + nx * off, p[1] + ny * off);
    ok.push(Math.abs(gz - p[2]) < 1.5);
    for (const [o, h] of [[off - base, 0], [off, height], [off + base, 0]]) {
      const x = p[0] + nx * o, y = p[1] + ny * o;
      verts.push(...w3(x, y, TZ(x, y) + h + 0.15).toArray());
    }
  }
  for (let i = 0; i < pts.length - 1; i++) {
    if (!ok[i] || !ok[i + 1]) continue;
    const k = i * 3; idx.push(k, k + 3, k + 1, k + 1, k + 3, k + 4, k + 1, k + 4, k + 2, k + 2, k + 4, k + 5);
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(verts, 3)); g.setIndex(idx); g.computeVertexNormals();
  const m = new THREE.Mesh(g, new THREE.MeshLambertMaterial({ color, side: THREE.DoubleSide })); m.castShadow = false; m.receiveShadow = true; return m;
}
const roadGroup = new THREE.Group(); scene.add(roadGroup);
// underground site (site.underground): the ground is see-through, roads are tunnels drawn as tubes
const UG = !!site?.underground;
const TUNNEL = { decline: '#c2703d', drive: '#8a8f98', access: '#b59b6a', surface: '#d8d2c4' };
// one material per tunnel colour, so the transparency sliders (Display) change every tunnel at once
const TMAT = {};
function tunnelMat(color) {
  if (!TMAT[color]) { TMAT[color] = new THREE.MeshLambertMaterial({ color, emissive: color, emissiveIntensity: 0.35, side: THREE.DoubleSide }); setUgOpacity(DISPLAY.ugOpacity ?? 0.45, [TMAT[color]]); }
  return TMAT[color];
}
function setUgOpacity(op, mats = Object.values(TMAT)) {
  for (const m of mats) { m.transparent = op < 0.99; m.opacity = op; m.depthWrite = op >= 0.99; m.needsUpdate = true; }
}
function setGroundOpacity(op) { MAT_T.transparent = op < 0.99; MAT_T.opacity = op; MAT_T.depthWrite = op >= 0.99; MAT_T.needsUpdate = true; }
function tunnel(pts, width, color) {
  const path = new THREE.CurvePath();
  for (let i = 0; i < pts.length - 1; i++) path.add(new THREE.LineCurve3(w3(...pts[i]).add(new THREE.Vector3(0, width / 2, 0)), w3(...pts[i + 1]).add(new THREE.Vector3(0, width / 2, 0))));
  const g = new THREE.TubeGeometry(path, Math.max(2, pts.length - 1), width / 2, 8, false);
  return new THREE.Mesh(g, tunnelMat(color));    // the see-through ground is drawn over the tunnels
}
function buildRoads() {
  roadGroup.clear();
  if (UG) {
    for (const e of Object.values(net.edges)) {
      if (e.class === 'surface') roadGroup.add(ribbon(e.pts, e.width || 10, TUNNEL.surface, 0.3));
      else roadGroup.add(tunnel(e.pts, e.width || 5, TUNNEL[e.class] || TUNNEL.drive));
    }
    return;
  }
  for (const e of Object.values(net.edges)) {
    const elev = DISPLAY.terrain === 'elevation', wide = e.width || 20;
    if (TERR.grid?.road) { if (DISPLAY.berms && wide >= 20) { roadGroup.add(berm(e.pts, wide / 2 + 1.2)); roadGroup.add(berm(e.pts, -wide / 2 - 1.2)); } continue; }
    roadGroup.add(ribbon(e.pts, wide, elev ? '#dcd8cc' : '#c7b08c', 0.25));
    if (wide >= 15) roadGroup.add(ribbon(e.pts, 2.5, elev ? '#b9b4a6' : '#b09a78', 0.3));             // centre line wear
    if (DISPLAY.berms && wide >= 12) { roadGroup.add(berm(e.pts, wide / 2 + 1.2)); roadGroup.add(berm(e.pts, -wide / 2 - 1.2)); }
  }
  for (const r of extraRoutes) roadGroup.add(ribbon(r.pts, 18, '#38bdf8', 0.5));
}
buildRoads();

// sites: loaders, dumps, junction stop signs
const siteGroup = new THREE.Group(); scene.add(siteGroup);
const pickables = [], loaderMeshes = {};
const MAT = {
  yellow: new THREE.MeshStandardMaterial({ color: '#f2b705', roughness: 0.55, metalness: 0.15 }),
  dark: new THREE.MeshStandardMaterial({ color: '#25272a', roughness: 0.85 }),
  steel: new THREE.MeshStandardMaterial({ color: '#6b7078', roughness: 0.5, metalness: 0.6 }),
  glass: new THREE.MeshStandardMaterial({ color: '#1e3a4c', roughness: 0.15, metalness: 0.4 }),
  tyre: new THREE.MeshStandardMaterial({ color: '#1b1b1b', roughness: 0.95 }),
};
function part(parent, geo, mat, x, y, z, rx = 0, ry = 0, rz = 0) {
  const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.rotation.set(rx, ry, rz); m.castShadow = true; m.receiveShadow = true; parent.add(m); return m;
}
function excavator() {
  const g = new THREE.Group(), Y = MAT.yellow, D = MAT.dark, S = MAT.steel;
  // undercarriage: two tracks with rounded ends
  for (const z of [-3.2, 3.2]) {
    part(g, new THREE.BoxGeometry(9, 2.2, 1.9), D, 0, 1.1, z);
    for (const x of [-4.5, 4.5]) part(g, new THREE.CylinderGeometry(1.1, 1.1, 1.9, 16), D, x, 1.1, z, Math.PI / 2);
  }
  part(g, new THREE.BoxGeometry(5, 1.2, 4.6), D, 0, 2.4, 0);
  // upper works (swings)
  const up = new THREE.Group(); up.position.y = 3; g.add(up);
  part(up, new THREE.BoxGeometry(8, 3.4, 5.6), Y, -0.8, 1.9, 0);
  part(up, new THREE.BoxGeometry(2.2, 2.8, 5.6), D, -5.6, 1.7, 0);                         // counterweight
  part(up, new THREE.BoxGeometry(2.6, 2.6, 2.4), Y, 2.4, 4.6, 1.7);                         // cab
  part(up, new THREE.BoxGeometry(0.1, 1.4, 2.1), MAT.glass, 3.72, 4.9, 1.7);
  part(up, new THREE.BoxGeometry(5, 0.4, 0.3), S, -1, 3.75, -2.9);                          // handrail
  const boom = new THREE.Group(); boom.position.set(2.6, 3.2, -0.6); up.add(boom);
  part(boom, new THREE.BoxGeometry(11, 1.6, 1.4), Y, 5, 2.4, 0, 0, 0, 0.5);
  const stick = new THREE.Group(); stick.position.set(9.6, 5, 0); boom.add(stick);
  part(stick, new THREE.BoxGeometry(1.2, 8, 1.2), Y, 0.8, -3.6, 0, 0, 0, 0.25);
  part(stick, new THREE.BoxGeometry(3.2, 2.6, 3.4), S, 2.2, -7.6, 0);                       // bucket
  part(boom, new THREE.CylinderGeometry(0.3, 0.3, 6, 8), S, 3.4, 1.2, 0, 0, 0, 1.0);        // hydraulic ram
  g.userData.upper = up; g.userData.stick = stick;
  return g;
}
// underground loader (LHD): low articulated body, bucket at the front (+x); bucket rises while loading a truck
function lhd() {
  const g = new THREE.Group(), Y = MAT.yellow, D = MAT.dark, S = MAT.steel;
  part(g, new THREE.BoxGeometry(4.2, 1.5, 2.6), Y, -2.4, 1.3, 0);                          // rear frame / engine
  part(g, new THREE.BoxGeometry(3.4, 1.2, 2.6), Y, 1.6, 1.2, 0);                           // front frame
  part(g, new THREE.BoxGeometry(1.4, 1.1, 1.2), D, -0.4, 2.3, -0.9);                       // low cab
  for (const x of [-2.6, 1.6]) for (const z of [-1.4, 1.4]) part(g, new THREE.CylinderGeometry(0.8, 0.8, 0.7, 14), MAT.tyre, x, 0.8, z, Math.PI / 2);
  const arm = new THREE.Group(); arm.position.set(2.6, 1.6, 0); g.add(arm);
  part(arm, new THREE.BoxGeometry(2.2, 0.35, 0.35), Y, 1.0, 0, -1.0); part(arm, new THREE.BoxGeometry(2.2, 0.35, 0.35), Y, 1.0, 0, 1.0);
  part(arm, new THREE.BoxGeometry(1.4, 1.2, 3.0), S, 2.3, -0.4, 0);                        // bucket
  g.userData.upper = new THREE.Group(); g.userData.stick = arm; g.add(g.userData.upper);
  return g;
}
function octagonPad(p, r, color) {
  const s = new THREE.Shape();
  for (let i = 0; i <= 8; i++) { const a = i / 8 * Math.PI * 2 + Math.PI / 8; const x = Math.cos(a) * r, y = Math.sin(a) * r; i ? s.lineTo(x, y) : s.moveTo(x, y); }
  const m = new THREE.Mesh(new THREE.ExtrudeGeometry(s, { depth: 0.6, bevelEnabled: false }), new THREE.MeshStandardMaterial({ color, transparent: true, opacity: 0.55, roughness: 0.8 }));
  m.rotation.x = -Math.PI / 2; m.position.copy(w3(p[0], p[1], p[2] + 0.5)); return m;
}
// tipped material: a flat-topped mound under the dump marker
function dumpMound(p, r, h, color) {
  const g = new THREE.Group();
  const m = part(g, new THREE.CylinderGeometry(r, r + h * 1.6, h, 24, 1), new THREE.MeshStandardMaterial({ color, roughness: 1 }), 0, -h / 2 + 0.25, 0);
  m.castShadow = false;
  for (let i = 0; i < 14; i++) {                                     // dumped truck-loads along the tip edge
    const a = i / 14 * Math.PI * 1.2 - 0.3, rr = r * 0.82;
    part(g, new THREE.ConeGeometry(4.2, 3.2, 9), new THREE.MeshStandardMaterial({ color, roughness: 1 }), Math.cos(a) * rr, 1.6, Math.sin(a) * rr);
  }
  g.position.copy(w3(p[0], p[1], p[2])); return g;
}
function stopSign(p) {
  const g = new THREE.Group();
  const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.25, 6), new THREE.MeshLambertMaterial({ color: '#555' })); pole.position.y = 3; g.add(pole);
  const sign = new THREE.Mesh(new THREE.CircleGeometry(2.2, 8), new THREE.MeshBasicMaterial({ color: '#dc2626', side: THREE.DoubleSide })); sign.position.y = 6.5; g.add(sign);
  g.position.copy(w3(p[0], p[1], p[2])); return g;
}
function crusher(p) {
  const g = new THREE.Group(), C = new THREE.MeshStandardMaterial({ color: '#9aa3ab', roughness: 0.8 }), S = MAT.steel;
  part(g, new THREE.BoxGeometry(16, 9, 12), C, 0, 4.5, 0);
  part(g, new THREE.CylinderGeometry(7, 3, 6, 4, 1, true), S, -12, 9, 0, 0, Math.PI / 4);
  part(g, new THREE.BoxGeometry(14, 2, 7), C, -12, 5, 0);
  part(g, new THREE.BoxGeometry(38, 0.8, 1.6), S, 24, 9, 0, 0, 0, 0.32);
  part(g, new THREE.ConeGeometry(11, 9, 16), new THREE.MeshStandardMaterial({ color: '#8a6d55', roughness: 1 }), 44, 4.5, 0);
  g.position.copy(w3(p[0] + 26, p[1] + 18, p[2])); return g;
}
function workshop(p) {
  const g = new THREE.Group();
  part(g, new THREE.BoxGeometry(34, 11, 20), new THREE.MeshStandardMaterial({ color: '#cbd5e1', roughness: 0.7 }), 0, 5.5, 0);
  part(g, new THREE.BoxGeometry(36, 1, 22), new THREE.MeshStandardMaterial({ color: '#0f766e', roughness: 0.6 }), 0, 11.5, 0);
  for (const z of [-5, 5]) part(g, new THREE.CylinderGeometry(2.2, 2.2, 10, 18), new THREE.MeshStandardMaterial({ color: '#f8fafc', roughness: 0.5 }), 26, 2.4, z, 0, 0, Math.PI / 2);
  part(g, new THREE.BoxGeometry(6, 4.5, 3), MAT.yellow, 26, 2.3, -14);
  g.position.copy(w3(p[0] + 30, p[1] - 22, p[2])); return g;
}
// digger stand: on the bench floor beside the truck spot (the loader node), never inside the wall or on the
// haul road. The bucket reaches about 14 m, so the digger stands 14 m from the truck; it faces the truck and
// swings its upper works to the face side (the side where the ground rises) to dig.
const diggerSpots = {};
function distToRoads(x, y, skip) {
  let d = Infinity;
  for (const [eid, e] of Object.entries(net.edges)) {
    if (eid === skip) continue;
    const P = e.pts;
    for (let i = 0; i < P.length - 1; i++) {
      const ax = P[i][0], ay = P[i][1], bx = P[i + 1][0], by = P[i + 1][1], dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy || 1;
      const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / L2));
      d = Math.min(d, Math.hypot(x - ax - t * dx, y - ay - t * dy));
    }
  }
  return d;
}
function diggerSpot(id, n, sc = 1) {
  const z0 = n.p[2], R = 14 * sc, out = [];
  // the access road's last stretch: the truck backs in along it, the digger stands to one side of it
  const inc = Object.values(net.edges).find((e) => e.from === id || e.to === id);
  let hx = 0, hy = 0;
  if (inc) { const P = inc.from === id ? inc.pts : [...inc.pts].reverse(); const q = P[Math.min(P.length - 1, 4)]; hx = q[0] - n.p[0]; hy = q[1] - n.p[1]; const L = Math.hypot(hx, hy) || 1; hx /= L; hy /= L; }
  for (let k = 0; k < 36; k++) {
    const a = k / 36 * Math.PI * 2, ca = Math.cos(a), sa = Math.sin(a), x = n.p[0] + ca * R, y = n.p[1] + sa * R;
    let rough = 0;                                                        // the track footprint must be level ground
    for (const [ox, oy] of [[0, 0], [5 * sc, 0], [-5 * sc, 0], [0, 4 * sc], [0, -4 * sc]]) rough = Math.max(rough, Math.abs(TZ(x + ox, y + oy) - z0));
    const along = ca * hx + sa * hy;                                      // 1 = on the road the truck came in on
    out.push({ x, y, a, s: rough * 3 + Math.max(0, along) * 6 + (distToRoads(x, y) < 4 + 5 * sc ? 4 : 0) });
  }
  out.sort((p, q) => p.s - q.s);
  const b = out[0], toTruck = b.a + Math.PI;                              // heading from the digger to the truck
  // face side: the side (+/-100 deg from the truck) where the ground rises most
  const rise = (s) => { const a = toTruck + s * 1.75; return TZ(b.x + Math.cos(a) * 18 * sc, b.y + Math.sin(a) * 18 * sc) - z0; };
  const face = rise(1) >= rise(-1) ? 1.75 : -1.75;
  return { x: b.x, y: b.y, z: TZ(b.x, b.y), yaw: toTruck, face };
}
// a digger stands at its own node (config.loaders.<id>.node, default the id); with a mining sequence the engine moves
// it to the node of its current block (sim.loaders[id].node), so always look it up through these
function loaderNodeId(id) { return sim?.loaders?.[id]?.node || cfg.loaders[id]?.node || id; }
function loaderNode(id) { return net.nodes[loaderNodeId(id)]; }
function removeDigger(id) {
  const ex = loaderMeshes[id]; if (!ex) return;
  siteGroup.remove(ex); if (ex.userData.stub) siteGroup.remove(ex.userData.stub);
  const i = pickables.indexOf(ex); if (i >= 0) pickables.splice(i, 1);
  delete loaderMeshes[id]; delete diggerSpots[id];
}
function placeDigger(id) {
  removeDigger(id);
  const l = cfg.loaders[id], nid = loaderNodeId(id), n = net.nodes[nid]; if (!l || !n) return;
  let ex;
  if (UG) {                                     // LHD in the drive end beyond the truck, facing it
    const inc = Object.values(net.edges).find((e) => e.from === nid || e.to === nid);
    const P = inc ? (inc.from === nid ? inc.pts : [...inc.pts].reverse()) : [n.p, n.p];
    const q = P[Math.min(P.length - 1, 3)], dx = n.p[0] - q[0], dy = n.p[1] - q[1], L = Math.hypot(dx, dy) || 1;
    const s = diggerSpots[id] = { x: n.p[0] + dx / L * 9, y: n.p[1] + dy / L * 9, z: n.p[2], yaw: Math.atan2(-dy, -dx), face: 0 };
    ex = lhd(); ex.position.copy(w3(s.x, s.y, s.z)); ex.rotation.y = s.yaw;
    // the drive carries on into the stope brow, so the LHD stands inside a tunnel and not in the rock
    const stub = tunnel([n.p, [n.p[0] + dx / L * 16, n.p[1] + dy / L * 16, n.p[2]]], 4.5, TUNNEL.access);
    siteGroup.add(stub); ex.userData.stub = stub;
  } else {
    const sc = Math.min(1.3, Math.max(0.5, Math.cbrt((l.bucketM3 || 15) / 15)));   // model is a 15 m3 class digger; sized to its bucket as trucks are to payload
    const s = diggerSpots[id] = diggerSpot(nid, n, sc);
    ex = excavator(); ex.scale.setScalar(sc); ex.position.copy(w3(s.x, s.y, s.z)); ex.rotation.y = s.yaw;
    ex.userData.upper.rotation.y = s.face;
  }
  ex.userData = { ...ex.userData, kind: 'loader', id, node: nid }; siteGroup.add(ex); pickables.push(ex); loaderMeshes[id] = ex;
}
function buildSites() {
  siteGroup.clear(); pickables.length = 0; for (const k of Object.keys(loaderMeshes)) delete loaderMeshes[k];
  for (const id of Object.keys(cfg.loaders)) placeDigger(id);
  for (const [id, d] of Object.entries(cfg.dumps)) {
    const n = net.nodes[id]; if (!n) continue;
    if (d.kind === 'crusher') { const c = crusher(n.p); c.userData = { kind: 'dump', id }; siteGroup.add(c); pickables.push(c); }
    const pad = octagonPad(n.p, d.kind === 'crusher' ? 22 : 30, d.kind === 'crusher' ? '#f59e0b' : '#facc15');
    pad.userData = { kind: 'dump', id }; siteGroup.add(pad); pickables.push(pad);
    if (d.kind !== 'crusher') for (let i = 0; i < 12; i++) {
      const a = i / 12 * Math.PI * 2, x = n.p[0] + Math.cos(a) * 36, y = n.p[1] + Math.sin(a) * 36;
      const c = part(siteGroup, new THREE.ConeGeometry(3.6, 2.8, 9), new THREE.MeshStandardMaterial({ color: '#a08a70', roughness: 1 }), ...w3(x, y, TZ(x, y) + 1.2).toArray());
      c.castShadow = false;
    }
  }
  const ws = cfg.workshop && net.nodes[cfg.workshop];
  if (ws) { const w = workshop(ws.p); w.userData = { kind: 'workshop', id: cfg.workshop }; siteGroup.add(w); pickables.push(w); }
  for (const jid of net.junctions) {
    const j = net.nodes[jid]; if (!j?.stop || UG) continue;
    for (const [dx, dy] of [[-18, 14], [18, -14]]) siteGroup.add(stopSign([j.p[0] + dx, j.p[1] + dy, TZ(j.p[0] + dx, j.p[1] + dy)]));
  }
}
buildSites();

// trucks
const truckMeshes = {};
// rigid-body haul truck (~90 t class), front = +x; the bed pivots at the rear axle to tip
const tyreGeo = new THREE.CylinderGeometry(1.75, 1.75, 1.15, 22), rimGeo = new THREE.CylinderGeometry(0.85, 0.85, 1.2, 12);
function truckMesh() {
  const g = new THREE.Group(), body = MAT.yellow.clone(), D = MAT.dark, S = MAT.steel;
  part(g, new THREE.BoxGeometry(10.5, 1.1, 2.8), D, -0.2, 2.1, 0);                         // main frame
  part(g, new THREE.BoxGeometry(2.6, 2.4, 3.8), body, 4.1, 3.4, 0);                         // engine hood
  part(g, new THREE.BoxGeometry(0.25, 1.9, 3.0), S, 5.45, 3.3, 0);                          // radiator grille
  part(g, new THREE.BoxGeometry(0.6, 0.5, 6.4), D, 5.4, 2.1, 0);                            // front bumper
  part(g, new THREE.BoxGeometry(2.9, 0.25, 6.4), body, 4.0, 4.75, 0);                       // upper deck
  part(g, new THREE.BoxGeometry(2.0, 1.9, 2.0), body, 4.0, 5.85, 2.0);                      // cab
  part(g, new THREE.BoxGeometry(0.08, 1.0, 1.8), MAT.glass, 5.02, 6.15, 2.0);
  part(g, new THREE.BoxGeometry(1.8, 1.0, 0.08), MAT.glass, 4.0, 6.15, 3.02);
  part(g, new THREE.BoxGeometry(0.15, 2.6, 0.15), S, 5.3, 3.4, -3.0, 0.5);                  // access ladder
  const bed = new THREE.Group(); bed.position.set(-5.0, 3.0, 0); g.add(bed);               // pivot at rear
  part(bed, new THREE.BoxGeometry(8.2, 0.35, 6.4), body, 4.1, 0.6, 0);                      // floor
  for (const z of [-3.1, 3.1]) part(bed, new THREE.BoxGeometry(8.2, 2.8, 0.3), body, 4.1, 2.0, z);   // sides
  part(bed, new THREE.BoxGeometry(0.3, 3.0, 6.4), body, 8.1, 2.1, 0);                       // headboard
  part(bed, new THREE.BoxGeometry(2.4, 0.3, 6.6), body, 9.3, 3.55, 0);                      // canopy over cab
  for (const x of [1.5, 4.1, 6.7]) for (const z of [-3.3, 3.3]) part(bed, new THREE.BoxGeometry(0.25, 2.6, 0.12), D, x, 1.9, z);  // side ribs
  const load = new THREE.Mesh(new THREE.SphereGeometry(1, 18, 8, 0, Math.PI * 2, 0, Math.PI / 2), new THREE.MeshStandardMaterial({ color: '#7a6a58', roughness: 1, flatShading: true }));
  load.scale.set(3.9, 1.9, 2.9); load.position.set(4.2, 2.9, 0); load.castShadow = true; bed.add(load);
  const wheels = [];
  for (const [x, z] of [[3.9, 2.75], [3.9, -2.75], [-3.4, 2.1], [-3.4, 3.35], [-3.4, -2.1], [-3.4, -3.35]]) {
    const w = new THREE.Group(); w.position.set(x, 1.75, z); w.rotation.x = Math.PI / 2; g.add(w);
    part(w, tyreGeo, MAT.tyre, 0, 0, 0); part(w, rimGeo, S, 0, 0, 0); wheels.push(w);
  }
  g.userData.body = body; g.userData.load = load; g.userData.bed = bed; g.userData.wheels = wheels;
  return g;
}
function syncTruckMeshes() {
  for (const k of Object.keys(truckMeshes)) if (!sim.trucks.find((t) => t.id === k)) { scene.remove(truckMeshes[k]); delete truckMeshes[k]; }
  for (const t of sim.trucks) if (!truckMeshes[t.id]) { const m = truckMesh(); m.userData.kind = 'truck'; m.userData.id = t.id; m.scale.setScalar(Math.cbrt((cfg.truckClasses[t.cls]?.payloadT || 91) / 91)); scene.add(m); truckMeshes[t.id] = m; }   // model sized to the payload class
}
syncTruckMeshes();
const ring = new THREE.Mesh(new THREE.TorusGeometry(9, 0.6, 8, 48), new THREE.MeshBasicMaterial({ color: '#14b8a6' }));
ring.rotation.x = Math.PI / 2; scene.add(ring);

// labels
const labelLayer = document.createElement('div'); labelLayer.style.cssText = 'position:absolute;inset:0;pointer-events:none;overflow:hidden'; $('#stage').appendChild(labelLayer);
const labels = {};
function label(id, html) {
  if (!labels[id]) {
    const d = document.createElement('div'); d.className = 'label3d'; labelLayer.appendChild(d); labels[id] = d;
    const [kind, key] = id.startsWith('L-') ? ['loader', id.slice(2)] : id.startsWith('D-') ? ['dump', id.slice(2)] : id === 'WS' ? ['workshop', cfg.workshop] : ['truck', id];
    // pointerup (touch and mouse) rather than click: a moving label on a phone may never get a 'click'
    d.addEventListener('pointerdown', (e) => e.stopPropagation());
    d.addEventListener('pointerup', (e) => { e.stopPropagation(); e.preventDefault(); pickSelect(kind, key); });
    d.addEventListener('click', (e) => e.stopPropagation());
    d.title = kind === 'truck' ? `${key}: click or tap to follow this truck (Select or a view button to leave)` : `Click or tap to go to ${key}`;
  }
  if (labels[id]._html !== html) { labels[id].innerHTML = html; labels[id]._html = html; }
  return labels[id];
}
function placeLabel(el, v3) {
  const p = v3.clone().project(camera);
  if (p.z > 1 || Math.abs(p.x) > 1.1 || Math.abs(p.y) > 1.1) { el.style.display = 'none'; return; }
  el.style.display = 'flex'; el.style.left = `${(p.x + 1) / 2 * vp.clientWidth}px`; el.style.top = `${(1 - p.y) / 2 * vp.clientHeight}px`;
}

// ================================================================== colour map
function truckColor(t) {
  const cls = cfg.truckClasses[t.cls];
  switch (colorMode) {
    case 'state': return STATE_COLORS[t.state] || '#f5b800';
    case 'speed': return heat(t.v * 3.6 / cls.vmaxEmpty);
    case 'payload': return heat(t.payloadT / cls.payloadT);
    case 'fuel': return heat(t.fuelRate / (cls.idleLph + cls.lphPerKW * cls.powerKW));
    case 'fleet': return fleetColor(t.fleet);
    case 'uniform': return '#f5b800';
    default: return STATUS_X[statusOf(t)];
  }
}
const FLEET_COLS = ['#0ea5e9', '#a855f7', '#22c55e', '#f43f5e', '#eab308', '#14b8a6'];
function fleetColor(f) { const names = [...new Set(cfg.fleet.map((x) => x.fleet))]; return FLEET_COLS[Math.max(0, names.indexOf(f)) % FLEET_COLS.length]; }
function heat(f) { f = Math.max(0, Math.min(1, f || 0)); const c = new THREE.Color(); c.setHSL(0.62 - 0.62 * f, 0.85, 0.5); return `#${c.getHexString()}`; }
function renderLegend() {
  const el = $('#legend'); if (!legendOn) { el.classList.add('hidden'); return; } el.classList.remove('hidden');
  if (colorMode === 'state') el.innerHTML = '<b>State</b><br>' + STATES.map((s) => `<i style="background:${STATE_COLORS[s]}"></i>${s}`).join('<br>');
  else if (colorMode === 'fleet') el.innerHTML = '<b>Fleet</b><br>' + [...new Set(cfg.fleet.map((x) => x.fleet))].map((f) => `<i style="background:${fleetColor(f)}"></i>${f}`).join('<br>');
  else if (colorMode === 'status') el.innerHTML = '<b>Haul trucks</b><br>' + [['empty', 'Truck empty'], ['loaded', 'Truck loaded'], ['blocked', 'Truck blocked'], ['idle', 'Truck idle'], ['standby', 'Standby (break, blast, shift change)'], ['down', 'Down (repair)']].map(([k, n]) => `<i style="background:${STATUS_X[k]}"></i>${n}`).join('<br>');
  else if (colorMode === 'uniform') el.innerHTML = '<b>Haul trucks</b><br><i style="background:#f5b800"></i>Truck<br><i style="background:#facc15"></i>Dump<br><i style="background:#e0a96d"></i>ROM pad<br><i style="background:#dc2626"></i>Stop sign';
  else el.innerHTML = `<b>${{ speed: 'Speed (km/h)', payload: 'Payload (%)', fuel: 'Fuel rate' }[colorMode]}</b><br><div style="width:120px;height:10px;background:linear-gradient(90deg,${heat(0)},${heat(.5)},${heat(1)})"></div><span style="font-size:10px">low &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; high</span>`;
  const title = el.querySelector('b'), lb = document.createElement('div'); lb.className = 'lgbody';
  while (title && title.nextSibling) lb.appendChild(title.nextSibling);
  el.append(lb);
  el.insertAdjacentHTML('afterbegin', `<button class="ovmin" data-cmd="min-legend" title="${legendMin ? 'Show the legend' : 'Minimise the legend'}">${legendMin ? '+' : '&minus;'}</button>`);
  el.classList.toggle('min', legendMin);
}

// ================================================================== camera views
function pitCenter() { return w3(CX, CY, ZREF); }
function setView(mode) {
  camMode = mode; $$('[data-cmd^="view-"]').forEach((b) => b.classList.toggle('active', b.dataset.cmd === `view-${mode}`));
  const c = pitCenter();
  const D = RADIUS * 1.15;
  if (mode === 'top') { camera.position.set(c.x, c.y + D * 2.3, c.z + 1); controls.target.copy(c); }
  else if (mode === 'north') { camera.position.set(c.x, c.y + D * 0.6, c.z - D * 1.9); controls.target.copy(c); }
  else if (mode === 'east') { camera.position.set(c.x + D * 1.9, c.y + D * 0.6, c.z); controls.target.copy(c); }
  else if (mode === 'iso') { camera.position.set(c.x + D, c.y + D * 0.95, c.z + D); controls.target.copy(c); }
  controls.update();
}
function fitAll() { setView('iso'); }
setView('iso');

// ================================================================== picking & cursor coordinates
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
function pickAt(ev) {
  const r = renderer.domElement.getBoundingClientRect();
  mouse.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
  ray.setFromCamera(mouse, camera);
}
renderer.domElement.addEventListener('mousemove', (ev) => {
  pickAt(ev); const hit = ray.intersectObject(terrainGroup, true)[0];
  if (hit) { const p = hit.point; $('#sb-cursor').textContent = `E ${fmt(p.x + ORIGIN[0], 1)}  N ${fmt(-p.z + ORIGIN[1], 1)}  Z ${fmt(p.y + ZREF, 1)}`; }
});
function selectObj(kind, id) {
  selected = { kind, id }; renderInspector();
  if (kind === 'truck' && camMode === 'camera') followSelected(0, true);
}
// a tap or click on the 3D view (pointer events, so it works on touch screens too, where the orbit controls
// can swallow the 'click'): a short press that did not move = pick what is under it
const tap = { x: 0, y: 0, t: 0, id: null };
renderer.domElement.addEventListener('pointerdown', (ev) => { Object.assign(tap, { x: ev.clientX, y: ev.clientY, t: performance.now(), id: ev.pointerId }); }, true);
renderer.domElement.addEventListener('pointerup', (ev) => {
  if (ev.pointerId !== tap.id || ev.button > 0) return;
  if (Math.hypot(ev.clientX - tap.x, ev.clientY - tap.y) > (ev.pointerType === 'mouse' ? 4 : 12) || performance.now() - tap.t > 600) return;
  pickTap(ev);
}, true);
function pickTap(ev) {
  const touch = ev.pointerType && ev.pointerType !== 'mouse';
  pickAt(ev);
  const objs = [...Object.values(truckMeshes), ...pickables];
  let hit = ray.intersectObjects(objs, true)[0];
  if (!hit) {
    const r = renderer.domElement.getBoundingClientRect(), v = new THREE.Vector3(); let best = null, bd = touch ? 44 : 20;   // finger: wider
    const cands = [...sim.trucks.filter((t) => t.pos).map((t) => ({ kind: 'truck', id: t.id, p: [t.pos.x, t.pos.y, t.pos.z + 3] })),
      ...Object.keys(cfg.loaders).filter((id) => loaderNode(id)).map((id) => ({ kind: 'loader', id, p: loaderNode(id).p })),
      ...Object.keys(cfg.dumps).filter((id) => net.nodes[id]).map((id) => ({ kind: 'dump', id, p: net.nodes[id].p })),
      ...(cfg.workshop && net.nodes[cfg.workshop] ? [{ kind: 'workshop', id: cfg.workshop, p: net.nodes[cfg.workshop].p }] : [])];
    for (const c of cands) {
      v.copy(w3(...c.p)).project(camera); if (v.z > 1) continue;
      const d = Math.hypot((v.x + 1) / 2 * r.width - (ev.clientX - r.left), (1 - v.y) / 2 * r.height - (ev.clientY - r.top));
      if (d < bd) { bd = d; best = c; }
    }
    if (best) { pickSelect(best.kind, best.id); return; }
    selected = { kind: 'project', id: null }; renderInspector(); return;
  }
  let o = hit.object; while (o && !o.userData.kind) o = o.parent;
  if (o) pickSelect(o.userData.kind, o.userData.id);
}
// a truck picked in the 3D view or by its label: ride along with it (camera view); anything else: select it
// a loader, dump, crusher or workshop: select it and fly the camera to it (orbit around it from there)
function pickSelect(kind, id) {
  selectObj(kind, id);
  if (innerWidth <= 720 && !$('#rightpanel').classList.contains('collapsed')) { $('#rightpanel').classList.add('collapsed'); layoutPanels(); }
  if (kind !== 'truck') { camMode = 'free'; $$('[data-cmd^="view-"]').forEach((b) => b.classList.toggle('active', false)); }
  zoomSelected();
}

// ================================================================== main loop
let last = performance.now(), uiTimer = 0, simAcc = 0;
function frame(now) {
  const realDt = Math.min(0.5, (now - last) / 1000); last = now;        // tolerate slow or throttled frames
  if (running && !sim.done) {
    simAcc += realDt * runSpeed;              // carry the remainder so slow run speeds still advance
    let n = 0;
    while (simAcc >= cfg.dt && n < 4000) { sim.step(); simAcc -= cfg.dt; n++; }
    if (n >= 4000) simAcc = 0;
  }
  updateScene();
  if (camMode === 'camera') followSelected(realDt);
  controls.update(); renderer.render(scene, camera);
  uiTimer += realDt;
  if (uiTimer > 0.25) { uiTimer = 0; renderInsights(); renderInspector(); renderStatus(); drawMinimap(); renderDock(); }
  requestAnimationFrame(frame);
}
function updateScene() {
  for (const t of sim.trucks) {
    const m = truckMeshes[t.id]; if (!m || !t.pos) continue;
    m.position.copy(w3(t.pos.x, t.pos.y, t.pos.z + 0.4));
    const back = t.state === 'Queue Load' || t.state === 'Spotting' || t.state === 'Loading';
    m.rotation.y = t.pos.heading + (back ? Math.PI : 0);
    m.rotation.z = Math.atan(t.pos.grade) * (back ? -1 : 1);
    const u = m.userData;
    u.body.color.set(truckColor(t));
    const cls = cfg.truckClasses[t.cls];
    const fill = t.state === 'Loading' ? Math.max(0.15, (t.payloadT || 0) / cls.payloadT) : (t.loaded ? 1 : 0);
    u.load.visible = fill > 0; u.load.scale.y = 1.9 * fill; u.load.material.color.set('#7a6a58').lerp(new THREE.Color(t.material && cfg.materials[t.material]?.color || '#7a6a58'), 0.35);   // rock tinted by material
    const tip = t.state === 'Dumping' ? 0.95 : 0;                                    // bed raises while tipping
    u.bed.rotation.z += (tip - u.bed.rotation.z) * 0.15;
    if (t.state === 'Dumping' && u.bed.rotation.z > 0.6) u.load.visible = false;
    const spin = (t.v || 0) * 0.016 * runSpeed / 1.75;
    for (const w of u.wheels) w.rotation.y -= running ? spin : 0;
    const lbl = label(t.id, `<i style="background:${STATUS_X[statusOf(t)]}"></i>${t.id}`);
    placeLabel(lbl, m.position.clone().add(new THREE.Vector3(0, 11, 0)));
  }
  for (const [id, l] of Object.entries(cfg.loaders)) {
    if (loaderMeshes[id] && loaderMeshes[id].userData.node !== loaderNodeId(id)) placeDigger(id);   // moved to its next block
    const n = loaderNode(id); if (!n) continue;
    const L = sim.loaders[id], ex = loaderMeshes[id];
    const sp = diggerSpots[id];
    if (ex && sp) {                                   // one pass: dig at the face, swing to the truck, dump, swing back
      const loading = L.serving && L.serving.state === 'Loading';
      const ph = loading ? (1 - Math.cos(sim.t * 2 * Math.PI / (l.passS || 30))) / 2 : 0;   // 0 = at face, 1 = over truck
      const target = sp.face * (1 - ph);
      ex.userData.upper.rotation.y += (target - ex.userData.upper.rotation.y) * 0.2;
      ex.userData.stick.rotation.z = loading ? 0.25 * (1 - ph) : 0.25;                       // bucket down at the face, up over the bed
    }
    const lbl = label(`L-${id}`, `<i style="background:${L.serving ? '#16a34a' : '#f59e0b'}"></i>${l.name && l.name !== id ? l.name : id} · ${l.face}`);
    // label over the back of the digger (away from the truck) and higher than truck labels, so the two never overlap
    const sc = loaderMeshes[id]?.scale.x || 1, bx = sp ? sp.x - Math.cos(sp.yaw) * 8 * sc : 0, by = sp ? sp.y - Math.sin(sp.yaw) * 8 * sc : 0;
    placeLabel(lbl, sp ? w3(bx, by, sp.z + 14 + 10 * sc) : w3(n.p[0], n.p[1], n.p[2] + 20));
  }
  for (const id of Object.keys(cfg.dumps)) {
    const n = net.nodes[id]; if (!n) continue;
    const d = label(`D-${id}`, cfg.dumps[id].name); d.classList.add('site');
    placeLabel(d, w3(n.p[0], n.p[1], n.p[2] + 14));
  }
  const wsn = cfg.workshop && net.nodes[cfg.workshop];
  if (wsn) { const d = label('WS', wsn.name || 'Workshop & Fuel'); d.classList.add('site'); placeLabel(d, w3(wsn.p[0] + 30, wsn.p[1] - 22, wsn.p[2] + 18)); }
  labelLayer.style.visibility = DISPLAY.labels ? '' : 'hidden';
  const s = selectedObject();
  if (s && selected.kind === 'truck') { ring.visible = true; ring.position.copy(w3(s.pos.x, s.pos.y, s.pos.z + 0.8)); }
  else if (selected.kind === 'loader' && loaderNode(selected.id)) { ring.visible = true; const ln = loaderNode(selected.id); const p = diggerSpots[selected.id] || { x: ln.p[0], y: ln.p[1], z: ln.p[2] }; ring.position.copy(w3(p.x, p.y, p.z + 0.8)); }
  else ring.visible = false;
  // scale bar: metres per 60 px at the target
  const dist = camera.position.distanceTo(controls.target);
  const mPerPx = 2 * dist * Math.tan(camera.fov * Math.PI / 360) / vp.clientHeight;
  const nice = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((v) => v / mPerPx >= 50) || 1000;
  $('#scaleline').style.width = `${nice / mPerPx}px`; $('#scaletext').textContent = nice >= 1000 ? `${nice / 1000} km` : `${nice} m`;
  // axis marker: world E (x), N (-z) and up (y) seen from the camera, so it turns with the view
  const inv = camera.quaternion.clone().invert();
  for (const [id, v] of [['ax-e', new THREE.Vector3(1, 0, 0)], ['ax-n', new THREE.Vector3(0, 0, -1)], ['ax-z', new THREE.Vector3(0, 1, 0)]]) {
    const d = v.applyQuaternion(inv), el = document.getElementById(id), tl = document.getElementById(id + 't');
    if (el) { el.setAttribute('x2', 22 + d.x * 16); el.setAttribute('y2', 22 - d.y * 16); el.style.opacity = d.z > 0.2 ? 0.45 : 1; }
    if (tl) { tl.setAttribute('x', 22 + d.x * 19 - 3); tl.setAttribute('y', 22 - d.y * 19 + 3); }
  }
  const az = Math.atan2(camera.position.x - controls.target.x, camera.position.z - controls.target.z);
  $('#compass').style.transform = `rotate(${az}rad)`;
}
function selectedObject() { return selected.kind === 'truck' ? sim.trucks.find((t) => t.id === selected.id) : null; }
let followDist = 75;
function followSelected(dt = 1 / 60, snap = false) {
  const t = selectedObject(); if (!t || !t.pos) return;
  const target = w3(t.pos.x, t.pos.y, t.pos.z + 3);
  if (snap) {                                    // once: behind the truck, looking down the road
    const behind = new THREE.Vector3(-Math.cos(t.pos.heading), 0.55, Math.sin(t.pos.heading)).multiplyScalar(followDist);
    controls.target.copy(target); camera.position.copy(target.clone().add(behind)); return;
  }
  // then move with the truck and keep whatever angle / distance the user has set (orbit and zoom still work)
  const a = 1 - Math.exp(-dt * 8), d = target.sub(controls.target).multiplyScalar(a);
  controls.target.add(d); camera.position.add(d);
}
function nearestTruckToView() {
  const v = new THREE.Vector3(); let best = null, bd = Infinity;
  for (const t of sim.trucks) { if (!t.pos) continue; v.copy(w3(t.pos.x, t.pos.y, t.pos.z)).project(camera);
    const d = v.z < 1 ? Math.hypot(v.x, v.y) : 99; if (d < bd) { bd = d; best = t; } }
  return best;
}
function zoomSelected() {
  if (selected.kind === 'truck') {
    camMode = 'camera'; $$('[data-cmd^="view-"]').forEach((b) => b.classList.toggle('active', false));
    $('#btnCamera')?.classList.add('active'); followSelected(0, true); return;
  }
  const n = selected.kind === 'loader' ? loaderNode(selected.id) : net.nodes[selected.id]; if (!n) return;
  const p = w3(n.p[0], n.p[1], n.p[2]); controls.target.copy(p); camera.position.copy(p.clone().add(new THREE.Vector3(80, 60, 80)));
}
controls.addEventListener('start', () => { if (DPR > 1) { renderer.setPixelRatio(1); resize(); } });
controls.addEventListener('end', () => { if (DPR > 1) { renderer.setPixelRatio(DPR); resize(); } });
function resize() { const w = vp.clientWidth, h = vp.clientHeight; renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix(); }
new ResizeObserver(resize).observe(vp); resize();

// ================================================================== charts (plain canvas)
function chart(el, series, { color = '#0e7490', yLabel = '', xLabel = 'h', xDiv = 3600, yAuto = false, fill = false, multi = null } = {}) {
  const c = typeof el === 'string' ? $(el) : el; if (!c) return;
  const W = c.width = c.clientWidth * 2, H = c.height = c.clientHeight * 2, g = c.getContext('2d');
  g.scale(2, 2); const w = W / 2, h = H / 2, pad = { l: 30, r: 6, t: 10, b: 16 };
  g.clearRect(0, 0, w, h);
  const all = multi ? multi.flatMap((m) => m.data) : series;
  if (!all.length) return;
  const xs = all.map((p) => p[0]), ys = all.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs) || 1, yMin = Math.min(...ys), yMax = Math.max(...ys);
  const y0 = yAuto ? yMin - (yMax - yMin) * 0.05 - 1 : 0, y1 = yAuto ? yMax + (yMax - yMin) * 0.08 + 1 : Math.max(1, yMax) * 1.1;
  const X = (x) => pad.l + (x - x0) / ((x1 - x0) || 1) * (w - pad.l - pad.r), Y = (y) => h - pad.b - (y - y0) / (y1 - y0) * (h - pad.t - pad.b);
  const css = getComputedStyle(document.documentElement); g.strokeStyle = css.getPropertyValue('--line').trim() || '#e3e6ea'; g.fillStyle = css.getPropertyValue('--muted').trim() || '#8a95a1'; g.font = '9px Segoe UI'; g.lineWidth = 1;
  for (let k = 0; k <= 2; k++) { const yv = y0 + (y1 - y0) * k / 2; g.beginPath(); g.moveTo(pad.l, Y(yv)); g.lineTo(w - pad.r, Y(yv)); g.stroke(); g.fillText(fmt(yv), 2, Y(yv) + 3); }
  g.fillText(`${(x0 / xDiv).toFixed(1)}`, pad.l, h - 3); g.fillText(`${(x1 / xDiv).toFixed(1)} ${xLabel}`, w - 40, h - 3);
  if (yLabel) g.fillText(yLabel, pad.l + 2, pad.t);
  const draw = (data, col) => {
    g.strokeStyle = col; g.lineWidth = 1.6; g.beginPath(); data.forEach((p, i) => (i ? g.lineTo(X(p[0]), Y(p[1])) : g.moveTo(X(p[0]), Y(p[1])))); g.stroke();
    if (fill) { g.lineTo(X(data[data.length - 1][0]), Y(0)); g.lineTo(X(data[0][0]), Y(0)); g.fillStyle = col + '22'; g.fill(); }
  };
  if (multi) multi.forEach((m) => draw(m.data, m.color)); else draw(series, color);
}
// spread of repeat runs: one row per result, values as % of its P50; bar P10-P90, line P50, dots = single runs
function spreadChart(c, rows) {
  if (!c) return;
  const W = c.width = c.clientWidth * 2, H = c.height = c.clientHeight * 2, g = c.getContext('2d'); g.scale(2, 2);
  const w = W / 2, h = H / 2, L = 130, R = 12;
  const rel = (r, v) => (r.p50 ? v / r.p50 * 100 : 100);
  const all = rows.flatMap((r) => [...r.vals.map((v) => rel(r, v)), rel(r, r.p10), rel(r, r.p90)]);
  const lo = Math.min(95, ...all) - 1, hi = Math.max(105, ...all) + 1, X = (v) => L + (v - lo) / (hi - lo) * (w - L - R);
  const css = getComputedStyle(document.documentElement), text = css.getPropertyValue('--text').trim() || '#222', line = css.getPropertyValue('--line').trim() || '#ddd', muted = css.getPropertyValue('--muted').trim() || '#888';
  g.font = '10px Segoe UI'; g.textBaseline = 'middle';
  const step = hi - lo > 60 ? 20 : hi - lo > 25 ? 10 : 5;
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) { g.strokeStyle = line; g.beginPath(); g.moveTo(X(v), 12); g.lineTo(X(v), h - 2); g.stroke(); g.fillStyle = muted; g.fillText(`${v} %`, X(v) - 10, 6); }
  rows.forEach((r, i) => {
    const y = 22 + i * 26;
    g.fillStyle = text; g.fillText(r.name, 4, y);
    g.fillStyle = '#0e749055'; g.fillRect(X(rel(r, r.p10)), y - 7, Math.max(2, X(rel(r, r.p90)) - X(rel(r, r.p10))), 14);
    g.strokeStyle = '#0e7490'; g.lineWidth = 2; g.beginPath(); g.moveTo(X(100), y - 9); g.lineTo(X(100), y + 9); g.stroke();
    g.fillStyle = '#f59e0b'; for (const v of r.vals) { g.beginPath(); g.arc(X(rel(r, v)), y, 2.2, 0, 7); g.fill(); }
  });
}

// ================================================================== live insights
function kpi(v, label) { return `<div class="kpi"><b>${v}</b><small>${label}</small></div>`; }
function bar(name, frac, right) { return `<div class="bar"><div class="row"><span>${name}</span><b>${right ?? fmt(frac * 100, 1) + ' %'}</b></div><div class="track"><div class="fill" style="width:${Math.min(100, frac * 100)}%"></div></div></div>`; }
function renderInsights() {
  if ($('#insights').classList.contains('hidden')) { renderTree(); return; }
  const k = sim.kpis(), S = sim.series, el = $('#insights');
  if (!sim.measuring() && insightTab !== 'assignments') {
    el.innerHTML = `<p class="note" style="font-size:12px">Warming up. Results count from ${hhmm(cfg.startClock + sim.warm)}.</p>`; return;
  }
  const wasteBcm = k.byMaterial.Waste?.bcm || 0, oreBcm = k.byMaterial.Ore?.bcm || 0;
  let h = '';
  switch (insightTab) {
    case 'production': {
      const maxR = Math.max(1, ...Object.values(k.byRoute).map((r) => r.tph || 0));
      const st = k.stateTot, stAll = Object.values(st).reduce((a, b) => a + b, 0) || 1;
      const maxD = Math.max(1, ...Object.values(k.byDump).map((d) => d.tons));
      h = `<div class="kpis">${kpi(fmt(k.tPerH), 't/h production')}${kpi(fmt(k.tons), 't moved')}${kpi(fmt(k.trips), 'truck trips')}${kpi(fmt(k.litresPerT, 3), 'L/t truck fuel')}</div>
        <div class="sec">Assignments, t/h</div>${Object.entries(k.byRoute).map(([r, v]) => bar(r, (v.tph || 0) / maxR, `${fmt(v.tph)} t/h`)).join('')}
        <div class="sec">Material moved, t</div><canvas class="mini" id="c1"></canvas>
        <div class="sec">Truck states</div><div class="stackbar">${STATES.filter((x) => st[x] > 0).map((x) => `<span title="${x}" style="width:${st[x] / stAll * 100}%;background:${STATE_COLORS[x]}"></span>`).join('')}</div>
        <table class="tbl states">${STATES.filter((x) => st[x] > 0).map((x) => `<tr><td><i style="background:${STATE_COLORS[x]}"></i>${x}</td><td>${fmt(st[x] / stAll * 100, 1)} %</td></tr>`).join('')}</table>
        <div class="sec">Digger utilisation</div>${Object.values(k.byLoader).map((l) => bar(l.id, l.utilisation)).join('')}
        <div class="sec">Dumped at</div>${Object.values(k.byDump).map((d) => bar(d.name, d.tons / maxD, `${fmt(d.tons)} t`)).join('')}
        <div class="sec">Moved per truck</div>${Object.values(k.byTruck).map((t) => bar(t.id, t.tons / Math.max(1, ...Object.values(k.byTruck).map((x) => x.tons)), `${fmt(t.tons)} t`)).join('')}`;
      el.innerHTML = h;
      chart('#c1', [], { multi: [{ data: S.filter((p) => p.t >= sim.warm).map((p) => [p.t, p.tons]), color: '#2dd4bf' }], yLabel: 't', fill: true });
      return;
    }
    case 'assignments':
      h = `<div class="sec">Routes</div><table class="tbl"><tr><th>Route</th><th>Trucks</th><th>Loads</th><th>Cycle min</th></tr>
        ${Object.entries(sim.routes).map(([r]) => `<tr><td>${r}</td><td>${sim.trucks.filter((t) => t.route === r).length}</td><td>${k.byRoute[r]?.loads || 0}</td><td>${fmt(k.byRoute[r]?.avgCycleMin, 1)}</td></tr>`).join('')}</table>
        <div class="sec">Trucks</div><table class="tbl"><tr><th>Truck</th><th>Route</th><th>State</th></tr>
        ${sim.trucks.map((t) => `<tr><td>${t.id}</td><td>${t.route}</td><td style="color:${STATE_COLORS[t.state]}">${t.state}</td></tr>`).join('')}</table>`;
      break;
    case 'lasthour': {
      const lh = sim.lastHour();
      h = `<div class="kpis">${kpi(fmt(lh.bcm), 'bcm last hour')}${kpi(fmt(lh.trips), 'trips last hour')}${kpi(fmt(lh.tons), 't last hour')}${kpi(fmt(lh.byMaterial.Ore || 0), 'ore bcm')}</div>
        <div class="sec">Production rate</div><canvas class="mini" id="c1"></canvas>
        <div class="sec">Trips per truck (last hour)</div>${sim.trucks.map((t) => bar(t.id, (lh.byTruck[t.id] || 0) / Math.max(1, ...Object.values(lh.byTruck)), `${lh.byTruck[t.id] || 0}`)).join('')}`;
      el.innerHTML = h; chart('#c1', S.map((p) => [p.t, p.rate]), { yLabel: 'bcm/h' }); return;
    }
    case 'material':
      h = `<table class="tbl"><tr><th>Material</th><th>Loads</th><th>t</th><th>bcm</th></tr>${Object.entries(k.byMaterial).map(([m, v]) => `<tr><td><i style="display:inline-block;width:8px;height:8px;background:${cfg.materials[m].color}"></i> ${m}</td><td>${v.loads}</td><td>${fmt(v.tons)}</td><td>${fmt(v.bcm)}</td></tr>`).join('')}
        <tr><td><b>Total</b></td><td><b>${k.trips}</b></td><td><b>${fmt(k.tons)}</b></td><td><b>${fmt(k.bcm)}</b></td></tr></table>
        <div class="sec">By destination</div><table class="tbl"><tr><th>Dump</th><th>Loads</th><th>t</th><th>Queue</th><th>Grade</th></tr>${Object.values(k.byDump).map((d) => `<tr><td>${d.name}</td><td>${d.loads}</td><td>${fmt(d.tons)}</td><td>${d.queue}</td><td>${Object.entries(d.grades || {}).map(([g, v]) => `${g.replace('_gpt', ' g/t').replace('_pct', ' %').replace('_ppm', ' ppm')} ${fmt(v, 2)}`).join(', ')}</td></tr>`).join('')}</table>
        <div class="sec">Cumulative</div><canvas class="mini" id="c1"></canvas>`;
      el.innerHTML = h; chart('#c1', S.map((p) => [p.t, p.bcm]), { yLabel: 'bcm', fill: true }); return;
    case 'performance':
      h = `<div class="kpis">${kpi(fmt(k.tPerH), 't/h')}${kpi(fmt(k.bcmPerH), 'bcm/h')}${kpi(fmt(k.distKm, 0), 'km travelled')}${kpi(fmt(k.trips / Math.max(1, sim.trucks.length), 1), 'trips/truck')}</div>
        <div class="sec">Truck utilisation</div>${Object.values(k.byTruck).map((t) => bar(t.id, t.utilisation)).join('')}
        <div class="sec">Avg cycle (min)</div>${Object.entries(k.byRoute).map(([r, v]) => bar(r, v.avgCycleMin / 40, fmt(v.avgCycleMin, 1))).join('')}`;
      break;
    case 'states': {
      const tot = {}; for (const st of STATES) tot[st] = Object.values(k.byTruck).reduce((a, t) => a + t.stateS[st], 0);
      const all = Object.values(tot).reduce((a, b) => a + b, 0) || 1;
      h = `<div class="sec">Fleet time by state</div>${STATES.map((st) => `<div class="bar"><div class="row"><span><i style="display:inline-block;width:8px;height:8px;background:${STATE_COLORS[st]}"></i> ${st}</span><b>${fmt(tot[st] / all * 100, 1)} %</b></div><div class="track"><div class="fill" style="width:${tot[st] / all * 100}%;background:${STATE_COLORS[st]}"></div></div></div>`).join('')}
        <div class="sec">Now</div><table class="tbl">${STATES.map((st) => `<tr><td>${st}</td><td>${sim.trucks.filter((t) => t.state === st).length}</td></tr>`).join('')}</table>`;
      break;
    }
    case 'fuel':
      h = `<div class="kpis">${kpi(fmt(k.fuelL), 'L diesel used')}${kpi(fmt(k.fuelL / k.hours), 'L/h fleet')}${kpi(fmt(k.bcm ? k.fuelL / k.bcm : 0, 3), 'L/bcm')}${kpi(fmt(k.tons ? k.fuelL / k.tons : 0, 3), 'L/t')}</div>
        <div class="sec">Fuel burn</div><canvas class="mini" id="c1"></canvas>
        <div class="sec">By truck (L)</div>${Object.values(k.byTruck).map((t) => bar(t.id, t.fuelL / Math.max(1, ...Object.values(k.byTruck).map((x) => x.fuelL)), `${fmt(t.fuelL)} L`)).join('')}
        <div class="sec">Diggers (L)</div>${Object.values(k.byLoader).map((l) => bar(l.id, l.fuelL / Math.max(1, k.fuelL), `${fmt(l.fuelL)} L`)).join('')}`;
      el.innerHTML = h; chart('#c1', S.map((p) => [p.t, p.fuel]), { color: '#d97706', yLabel: 'L', fill: true }); return;
    case 'electricity':
      h = `<div class="kpis">${kpi(fmt(k.kwh), 'kWh trolley')}${kpi(cfg.roads.trolleyOnRamp ? 'On' : 'Off', 'trolley assist (ramp)')}</div>
        <p class="note">Trolley assist powers loaded trucks up the main ramp from overhead lines. Turn it on in Config to compare diesel and electricity use.</p>
        ${Object.values(k.byTruck).map((t) => bar(t.id, t.kwh / Math.max(1, ...Object.values(k.byTruck).map((x) => x.kwh)), `${fmt(t.kwh)} kWh`)).join('')}`;
      break;
    case 'costs': {
      const c = k.costs;
      h = `<div class="kpis">${kpi(fmt(c.total), `${cfg.costs.currency} total`)}${kpi(fmt(c.perBcm, 2), `${cfg.costs.currency}/bcm`)}${kpi(fmt(c.perT, 2), `${cfg.costs.currency}/t`)}${kpi(fmt(c.perH), `${cfg.costs.currency}/h`)}</div>
        <div class="sec">Breakdown</div>${[['Diesel', c.fuel], ['Electricity', c.electricity], ['Trucks (ex fuel)', c.trucks], ['Diggers', c.loaders]].map(([n, v]) => bar(n, v / Math.max(1, c.total), fmt(v))).join('')}`;
      break;
    }
  }
  el.innerHTML = h;
}
$$('#insightTabs button').forEach((b) => b.onclick = () => { insightTab = b.dataset.itab; $$('#insightTabs button').forEach((x) => x.classList.toggle('active', x === b)); renderInsights(); });
$$('[data-ltab]').forEach((b) => b.onclick = () => {
  $$('[data-ltab]').forEach((x) => x.classList.toggle('active', x === b));
  const tree = b.dataset.ltab === 'tree';
  $('#insights').classList.toggle('hidden', tree); $('#insightTabs').classList.toggle('hidden', tree); $('#tree').classList.toggle('hidden', !tree);
  renderInsights();
});

function renderTree() {
  const item = (kind, id, text) => `<div class="irow" style="cursor:pointer" data-sel="${kind}:${id}"><span>${text}</span></div>`;
  $('#tree').innerHTML = `<div class="sec">${cfg.project}</div>
    <div class="isec">Surfaces</div><div class="irow"><span>Pit topography</span><span>2.2 × 2.2 km</span></div>
    <div class="isec">Roads</div>${Object.values(net.edges).map((e) => `<div class="irow"><span>${e.name}</span><span>${fmt(e.len)} m</span></div>`).join('')}
    <div class="isec">Diggers</div>${Object.entries(cfg.loaders).map(([id, l]) => item('loader', id, `${l.name || id} · ${l.face}`)).join('')}
    <div class="isec">Dumps</div>${Object.entries(cfg.dumps).map(([id, d]) => item('dump', id, d.name)).join('')}
    <div class="isec">Fleet</div>${sim.trucks.map((t) => item('truck', t.id, `${t.id} · ${t.fleet}`)).join('')}
    <div class="isec">Scenarios</div>${scenarios.length ? scenarios.map((s) => `<div class="irow"><span>${s.name}</span><span>${fmt(s.k.bcmPerH)} bcm/h</span></div>`).join('') : '<div class="note">None saved</div>'}`;
  $$('#tree [data-sel]').forEach((d) => d.onclick = () => { const [kind, id] = d.dataset.sel.split(':'); selected = { kind, id }; renderInspector(); if (camMode === 'camera' || kind !== 'truck') zoomSelected(); });
}

// ================================================================== inspector
function row(a, b) { return `<div class="irow"><span>${a}</span><span>${b}</span></div>`; }
// ---- data status: what the inputs rest on (actual / plan / assumed), from the site builder and the Sources sheet
const DS_COL = { actual: '#16a34a', plan: '#2563eb', assumed: '#d97706' };
const DS_NAME = { surface: 'Ground surface', survey: 'Underground survey', roads: 'Roads / tunnels', positions: 'Positions',
  fleet: 'Fleet', truck_speeds: 'Truck speeds', times: 'Load / spot / tip times', availability: 'Availability', diggers: 'Diggers / loading points',
  dumps: 'Dumps', materials: 'Materials', roster: 'Roster', sequence: 'Sequence / plan', costs: 'Costs' };
function dsBadge(st) { return `<span style="display:inline-block;padding:1px 7px;border-radius:9px;font-size:11px;color:#fff;background:${DS_COL[st] || '#6b7280'}">${st}</span>`; }
function dataStatusHtml(short = false) {
  const ds = cfg.dataStatus; if (!ds) return '';
  const n = { actual: 0, plan: 0, assumed: 0 }; for (const i of ds.items) n[i.status] = (n[i.status] || 0) + 1;
  const rows = ds.items.map((i) => `<tr><td style="text-align:left">${DS_NAME[i.item] || i.item}</td><td>${dsBadge(i.status)}</td>${short ? '' : `<td style="text-align:left">${i.source || ''}</td><td style="text-align:left;color:var(--muted)">${i.by || ''}</td>`}</tr>`).join('');
  return `<div class="isec">Data status</div>
    <p class="note" style="margin:2px 0 6px">${dsBadge('actual')} ${n.actual} &nbsp; ${dsBadge('plan')} ${n.plan} &nbsp; ${dsBadge('assumed')} ${n.assumed} groups, plus ${ds.assumed.length} values filled by defaults</p>
    <table class="tbl"><tr><th style="text-align:left">Input</th><th>Status</th>${short ? '' : '<th style="text-align:left">Source</th><th style="text-align:left">Set by</th>'}</tr>${rows}</table>
    ${short ? '<button class="btn ghost" data-cmd="data-status" style="margin-top:6px">All details and assumed values</button>' : ''}`;
}
function dataStatusMarkdown() {
  const ds = cfg.dataStatus || { items: [], assumed: [] };
  return [`# Data status - ${cfg.project}`, '', '| Input | Status | Source | Set by |', '|---|---|---|---|',
    ...ds.items.map((i) => `| ${DS_NAME[i.item] || i.item} | ${i.status} | ${i.source || ''} | ${i.by || ''} |`), '',
    '## Values filled by defaults (assumed)', '', ...ds.assumed.map((a) => `- ${a}`), ''].join('\n');
}
function renderInspector() {
  const el = $('#inspector'); if (!el) return;
  if (selected.kind === 'project') {
    if ($('#sitepick') && document.activeElement === $('#sitepick')) return;
    const roadKm = Object.values(net.edges).reduce((a, e) => a + e.len, 0) / 1000;
    el.innerHTML = `<div class="ihead"><b>${net.name || cfg.project}</b><div>${site ? site.source || '' : 'Synthetic sample data, not a real mine'}</div></div>
      ${row('Terrain layers', 1)}${row('Terrain cell', `${fmt(GRID.cell, 1)} m`)}${row('Road length', `${fmt(roadKm, 2)} km`)}${row('Road segments', Object.keys(net.edges).length)}
      ${row('Nodes', Object.keys(net.nodes).length)}${row('Junctions', net.junctions.length)}${row('Diggers', Object.keys(cfg.loaders).length)}${row('Dumps', Object.keys(cfg.dumps).length)}${row('Trucks', sim.trucks.length)}
      ${site?.crs ? row('Coordinates', site.crs) : ''}
      <p class="note">Select an object in the scene or the Project Tree to inspect it. Left-drag rotates, right-drag pans, the wheel zooms.</p>
      <div class="isec">Site</div><select id="sitepick" style="width:100%"><option value="">Sample Pit A (built-in)</option></select>
      ${dataStatusHtml(true) || (cfg.notes ? `<p class="note">${Array.isArray(cfg.notes) ? cfg.notes.join('; ') : cfg.notes}</p>` : '')}`;
    fillSitePicker(); return;
  }
  if (selected.kind === 'workshop') {
    const n = net.nodes[selected.id] || {};
    el.innerHTML = `<div class="ihead"><b>${n.name || 'Workshop & Fuel'}</b><div>Workshop and fuel bay</div></div>
      ${row('Refuelling now', sim.trucks.filter((t) => t.state === 'Refuelling').map((t) => t.id).join(', ') || '-')}
      ${row('On the way', sim.trucks.filter((t) => t.toFuel && t.state !== 'Refuelling').map((t) => t.id).join(', ') || '-')}
      ${row('Refuels this shift', sim.refuels)}${row('Refuel below', `${cfg.refuel?.belowPct ?? '-'} %`)}${row('Refuel time', `${cfg.refuel?.minutes ?? '-'} min`)}`;
    return;
  }
  if (selected.kind === 'truck') {
    const t = selectedObject(); if (!t) { el.innerHTML = '<div class="note">Click a truck, digger or dump</div>'; return; }
    const cls = cfg.truckClasses[t.cls], route = sim.routes[t.route] || cfg.routes[t.route];
    const dumpName = (cfg.dumps[t.dest || route.dump] || cfg.dumps[route.dump])?.name || t.dest || route.dump;
    const dest = t.toRepair || t.toFuel ? (net.nodes[cfg.workshop]?.name || 'Workshop') : t.loaded ? dumpName : `${cfg.loaders[route.loader]?.face || route.loader}`;
    const hours = Math.max(1 / 3600, (sim.t - sim.warm) / 3600);
    const totS = Object.values(t.stateS).reduce((a, b) => a + b, 0), avail = totS ? 1 - t.downS / totS : 1;
    let stTxt = t.state;
    if (t.state === 'Down') stTxt = `Down — repair${t.timer > 0 ? `, ${fmt(t.timer / 60)} min left` : ''}${t.atWorkshop ? ' (workshop)' : ''}`;
    else if (t.state === 'Standby') stTxt = `Standby — ${standbyReason()}`;
    else if (t.toRepair) stTxt += ' — broken down, to the workshop';
    el.innerHTML = `<div class="ihead"><b>${t.id}</b><div>Hauler · ${t.fleet} · ${t.cls}</div></div>
      <div class="isec">Status</div>${row('State', `<span style="color:${t.state === 'Down' ? STATUS_X.down : t.state === 'Standby' ? STATUS_X.standby : STATE_COLORS[t.state]}">${stTxt}</span>`)}
      ${row('Payload', t.payloadT ? `${fmt(t.payloadT, 1)} t · ${t.material}` : 'Empty')}${row('Heading to', t.state.startsWith('Queue') || t.state.includes('Spot') || t.state === 'Loading' || t.state === 'Dumping' ? `At ${t.loaded || t.state.includes('Dump') ? dumpName : route.loader}` : dest)}
      ${row('Assignment', t.route)}${sim.pendingAssign[t.id] ? row('Next assignment', sim.pendingAssign[t.id]) : ''}
      ${row('Availability', `${fmt(avail * 100, 1)} %`)}${row('Time down', `${fmt(t.downS / 60, 1)} min`)}${row('Time on standby', `${fmt((t.stateS.Standby || 0) / 60, 1)} min`)}
      ${cls.mtbfH ? row('MTBF / MTTR', `${fmt(cls.mtbfH)} h / ${fmt(cls.mttrH || 1, 1)} h`) : ''}
      <div class="isec">Position</div>${row('X coordinate', fmt(t.pos.x + ORIGIN[0], 2))}${row('Y coordinate', fmt(t.pos.y + ORIGIN[1], 2))}${row('Z coordinate', fmt(t.pos.z, 2))}
      ${row('Speed', `${fmt(t.v * 3.6, 1)} km/h`)}${row('Grade', `${fmt(t.pos.grade * 100, 1)} %`)}${row('Distance travelled', `${fmt(t.distKm, 2)} km`)}
      <div class="isec">Energy</div>${row('Fuel level', `${fmt(t.energyPct, 1)} %`)}${row('Current fuel rate', `${fmt(t.fuelRate, 1)} L/h`)}
      ${row('Fuel used', `${fmt(t.fuelL, 1)} L`)}${row('Refuels', t.refuels)}${row('Average fuel rate', `${fmt(t.fuelL / hours, 1)} L/h`)}
      ${row('Trolley to wheels', `${fmt(t.trolleyKW || 0, 0)} kW`)}${row('Trolley energy', `${fmt(t.kwhTrolley, 1)} kWh`)}${row('Battery to wheels', '0.0 kWh')}
      <div class="isec">Production</div>${row('Trips', t.trips)}${row('Tonnes moved', fmt(t.tons))}${row('bcm moved', fmt(t.bcm))}${row('Time blocked', `${fmt(t.blockedS / 60, 1)} min`)}
      <div class="isec">Specification</div>${row('Payload rating', `${cls.payloadT} t`)}${row('Empty mass', `${cls.emptyT} t`)}${row('Engine power', `${cls.powerKW} kW`)}`;
  } else if (selected.kind === 'loader') {
    const l = sim.loaders[selected.id], k = sim.kpis().byLoader[selected.id]; if (!l) return;
    const b = l.block, list = sim.seq?.[l.id] || [];
    const blastHere = (sim.wActive || []).some((w) => w.b > sim.t && w.kind === 'blast' && (!w.pit || w.pit === (b?.pit ?? l.pit)));
    const stopAll = (sim.wActive || []).some((w) => w.b > sim.t && w.kind !== 'blast');
    let st = l.serving ? `Loading ${l.serving.id}` : 'Waiting for trucks';
    if (sim.t < l.downUntil) st = `<span style="color:${STATUS_X.down}">Down — repair, ${fmt((l.downUntil - sim.t) / 60)} min left</span>`;
    else if (l.finished) st = 'Sequence finished';
    else if (sim.t < l.tramUntil) st = `Tramming to block ${b?.block ?? ''}`;
    else if (stopAll || blastHere) st = `<span style="color:${STATUS_X.standby}">Standby — ${standbyReason()}</span>`;
    else if (b && b.readyAt !== null && b.readyAt !== undefined && sim.t < b.readyAt * 3600) st = `Waiting — block ${b.block} ready ${whenH(b.readyAt)}`;
    else if (b?.after && list.length && !l.serving && Object.values(sim.seq).flat().some((x) => x.block === b.after && x.endT === null)) st = `Waiting — block ${b.after} first`;
    el.innerHTML = `<div class="ihead"><b>${l.id}</b><div>Digger · ${l.face}</div></div>
      <div class="isec">Status</div>${row('State', st)}${row('Queue', `${l.queue.length} trucks`)}${row('Material', l.material)}
      ${row('Availability', `${fmt(k.availability * 100, 1)} %`)}${l.mtbfH ? row('MTBF / MTTR', `${fmt(l.mtbfH)} h / ${fmt(l.mttrH || 1, 1)} h`) : ''}
      ${list.length ? `<div class="isec">Sequence</div>${row('Current block', b ? `${b.block}${b.pit ? ` · ${b.pit}` : ''}` : '-')}${b ? row('Mined', `${fmt(b.minedT)} / ${fmt(b.tonnes)} t (${fmt(b.minedT / b.tonnes * 100)} %)`) + row('To', cfg.dumps[b.dest]?.name || b.dest || '-') : ''}
        ${row('Blocks finished', `${list.filter((x) => x.endT !== null).length} of ${list.length}`)}${row('Finished', l.finished ? 'Yes' : 'No')}` : ''}
      <div class="isec">Production</div>${row('Loads', k.loads)}${row('Tonnes', fmt(k.tons))}${row('bcm', fmt(k.bcm))}${row('bcm/h', fmt(k.bcmPerH))}${row('Utilisation', `${fmt(k.utilisation * 100, 1)} %`)}
      <div class="isec">Specification</div>${row('Bucket', `${l.bucketM3} m³`)}${row('Fill factor', l.fill)}${row('Pass time', `${l.passS} s`)}${row('Fuel used', `${fmt(l.fuelL)} L`)}`;
  } else if (selected.kind === 'dump') {
    const d = sim.dumps[selected.id]; if (!d) return;
    el.innerHTML = `<div class="ihead"><b>${d.name}</b><div>Dump · ${d.spots} tipping spots</div></div>
      <div class="isec">Status</div>${row('Tipping now', d.active.map((t) => t.id).join(', ') || '-')}${row('Queue', `${d.queue.length} trucks`)}
      ${d.maxTph ? `<div class="isec">Crusher</div>${row('Max feed', `${fmt(d.maxTph)} t/h`)}${row('Bin full for', `${fmt(Math.max(0, d.binFreeAt - sim.t) / 60, 1)} min`)}${row('Trucks waited on bin', `${fmt(d.waitBinS / 60, 1)} min`)}` : ''}
      <div class="isec">Received</div>${row('Loads', d.loads)}${row('Tonnes', fmt(d.tons))}${row('bcm', fmt(d.bcm))}`;
  }
}
// why trucks / diggers stand: the shift windows (break, blast, shift change) active now
function standbyReason(s = sim) {
  const names = { break: 'break', blast: 'blast', change: 'shift change' };
  const w = (s.wActive || []).filter((x) => x.b > s.t && x.a <= s.t);
  return [...new Set(w.map((x) => `${names[x.kind] || x.kind}${x.kind === 'blast' && x.pit ? ` (${x.pit})` : ''} until ${hhmm(cfg.startClock + x.b)}`))].join(', ') || 'break / blast / shift change';
}

// ================================================================== status bar, minimap, activity
let lastPlaying = null;
function icons() { try { window.lucide?.createIcons(); } catch { /* icons are optional */ } }
function renderStatus() {
  $('#sb-state').innerHTML = `<i class="dot"></i>${sim.done ? 'Finished' : running ? 'Running' : 'Paused'}`;
  $('#sb-state').classList.toggle('paused', !running || sim.done);
  $('#sb-sim').textContent = planDate(0) ? whenH(sim.t / 3600) : hhmm(cfg.startClock + sim.t);
  $('#sb-elapsed').textContent = dhm(sim.t);
  $('#sb-warm').textContent = dhm(sim.warm);
  $('#sb-dur').textContent = planWeek !== null ? `plan ${fmt(sim.end / 86400)} d` : `${fmt(sim.end / 3600, 1)} h`;
  const playing = running && !sim.done;
  if (playing !== lastPlaying) { lastPlaying = playing; $('#btnPlay').innerHTML = playing ? '<i data-lucide="circle-pause"></i><span>Pause</span>' : '<i data-lucide="circle-play"></i><span>Play</span>'; icons(); }
}
function applyMinimapMin() {
  const w = $('#minimapwrap'), b = $('#mmmin'); if (!w || !b) return;
  w.classList.toggle('min', minimapMin); b.innerHTML = minimapMin ? 'Map +' : '&minus;';
  b.title = minimapMin ? 'Show the minimap' : 'Minimise the minimap'; if (!minimapMin) drawMinimap();
}
function drawMinimap() {
  const c = $('#minimap'), W = c.clientWidth, H = c.clientHeight;
  if (!W || !H) return;                                   // minimised or hidden
  if (c.width !== W * 2) { c.width = W * 2; c.height = H * 2; }
  const g = c.getContext('2d'); g.setTransform(2, 0, 0, 2, 0, 0); g.clearRect(0, 0, W, H);
  const pts = Object.values(net.edges).flatMap((e) => e.pts);
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const x0 = Math.min(...xs) - 40, x1 = Math.max(...xs) + 40, y0 = Math.min(...ys) - 40, y1 = Math.max(...ys) + 40;
  const sc = Math.min(W / (x1 - x0), H / (y1 - y0));
  const X = (x) => (x - x0) * sc + (W - (x1 - x0) * sc) / 2, Y = (y) => H - ((y - y0) * sc + (H - (y1 - y0) * sc) / 2);
  g.lineWidth = 2.2; g.strokeStyle = '#334155';
  for (const e of Object.values(net.edges)) { g.beginPath(); e.pts.forEach((p, i) => (i ? g.lineTo(X(p[0]), Y(p[1])) : g.moveTo(X(p[0]), Y(p[1])))); g.stroke(); }
  if (cfg.workshop && net.nodes[cfg.workshop]) { const p = net.nodes[cfg.workshop].p; g.fillStyle = '#64748b'; g.fillRect(X(p[0]) - 4, Y(p[1]) - 4, 8, 8); }
  for (const id of Object.keys(cfg.dumps)) { if (!net.nodes[id]) continue; const p = net.nodes[id].p; g.fillStyle = '#eab308'; g.beginPath(); g.arc(X(p[0]), Y(p[1]), 5, 0, 7); g.fill(); }
  for (const id of Object.keys(cfg.loaders)) { const n = loaderNode(id); if (!n) continue; const p = n.p; g.fillStyle = '#f97316'; g.fillRect(X(p[0]) - 4, Y(p[1]) - 4, 8, 8); }
  for (const t of sim.trucks) { if (!t.pos) continue; g.fillStyle = t.id === selected.id ? '#14b8a6' : '#2563eb'; g.beginPath(); g.arc(X(t.pos.x), Y(t.pos.y), t.id === selected.id ? 4.5 : 3, 0, 7); g.fill(); }
  // camera footprint arrow
  const tx = controls.target.x, ty = -controls.target.z;
  g.strokeStyle = '#14b8a6'; g.beginPath(); g.arc(X(tx), Y(ty), 7, 0, 7); g.stroke();
}
let lastLog = 0, dockTab = 'log', dockTimer = 0;
function renderDock() {
  if ($('#dock').classList.contains('collapsed')) return;
  const el = $('#dockbody');
  if (dockTab === 'log') {
    if (sim.log.length === lastLog) return; lastLog = sim.log.length;
    el.innerHTML = '<div class="log">' + sim.log.slice(-200).reverse().map((l) => `<div><span>sim ${hhmm(cfg.startClock + l.t)}</span>${l.msg}</div>`).join('') + '</div>';
    return;
  }
  if (performance.now() - dockTimer < 2000) return; dockTimer = performance.now();
  const css = getComputedStyle(document.documentElement);
  if (dockTab === 'cycle') {
    const est = estimateCycles(cfg, net, sim);
    el.innerHTML = `<table class="tbl"><tr><th>Route</th><th>Haul km</th><th>Return km</th><th>Passes</th><th>Load min</th><th>Haul min</th><th>Return min</th><th>Cycle min</th><th>Simulated min</th><th>Trucks</th><th>Trucks to match digger</th><th>Match factor</th><th>t/h (no queues)</th></tr>
      ${Object.entries(est).map(([r, e]) => e.error ? `<tr><td>${r}</td><td colspan=12>${e.error}</td></tr>` : `<tr><td>${r}</td><td>${fmt(e.distLoadedM / 1000, 2)}</td><td>${fmt(e.distEmptyM / 1000, 2)}</td><td>${e.passes}</td><td>${fmt((e.parts.spot + e.parts.load) / 60, 1)}</td><td>${fmt(e.parts.haul / 60, 1)}</td><td>${fmt(e.parts.ret / 60, 1)}</td><td><b>${fmt(e.cycleMin, 1)}</b></td><td>${e.simCycleMin ? fmt(e.simCycleMin, 1) : '-'}</td><td>${e.trucks}</td><td>${fmt(e.needed, 1)}</td><td style="color:${e.match < 0.85 ? 'var(--accent2)' : e.match > 1.15 ? 'var(--danger)' : 'var(--ok)'}">${fmt(e.match, 2)}</td><td>${fmt(e.tph)}</td></tr>`).join('')}</table>
      <p class="note">Cycle from the road profile and truck rimpull, without queues. Match factor = trucks / trucks needed to keep the digger busy: below 1 the digger waits, above 1 trucks queue.</p>`;
  } else if (dockTab === 'timeline') {
    el.innerHTML = '<canvas id="dtl" style="width:100%;height:' + (16 + sim.trucks.length * 14) + 'px"></canvas>';
    const c = $('#dtl'), W = c.width = c.clientWidth * 2, H = c.height = c.clientHeight * 2, g = c.getContext('2d'); g.scale(2, 2);
    const w = W / 2, t1 = Math.max(sim.t, 60), t0 = Math.max(0, t1 - 3 * 3600), X = (t) => 52 + (t - t0) / (t1 - t0) * (w - 58);
    g.font = '10px Segoe UI';
    sim.trucks.forEach((tr, i) => {
      const y = 4 + i * 14; g.fillStyle = css.getPropertyValue('--text'); g.fillText(tr.id, 2, y + 9);
      const ev = sim.events.filter((e) => e.truck === tr.id && e.t >= t0); let cur = ev.length ? ev[0].from : tr.state, ts = t0;
      for (const e of ev) { g.fillStyle = STATE_COLORS[cur]; g.fillRect(X(ts), y, Math.max(0.5, X(e.t) - X(ts)), 10); cur = e.to; ts = e.t; }
      g.fillStyle = STATE_COLORS[cur]; g.fillRect(X(ts), y, Math.max(0.5, X(t1) - X(ts)), 10);
    });
  } else if (dockTab === 'plan') {
    if (!cfg.sequence?.length || !sim.seq) { el.innerHTML = noSequenceNote(); return; }
    el.innerHTML = `${planSummary(sim)}<canvas id="dgantt" class="gantt"></canvas>${seqTable(sim)}`;
    gantt($('#dgantt'), sim, ganttHorizon(sim));
  } else if (dockTab === 'validation') {
    const rows = validateNetwork(cfg, net), icon = { ok: '&#10003;', warn: '!', error: '&#10005;' };
    el.innerHTML = `<table class="tbl valid"><tr><th></th><th>Item</th><th style="text-align:left">Check</th></tr>${rows.map((r) => `<tr class="${r.level}"><td>${icon[r.level]}</td><td>${r.item}</td><td style="text-align:left">${r.msg}</td></tr>`).join('')}</table>
      <p class="note">${rows.filter((r) => r.level === 'error').length} errors, ${rows.filter((r) => r.level === 'warn').length} warnings. Checks: grade over 20 m, bend radius, every route connected, workshop access, dead ends.</p>`;
  }
}
// ================================================================== mining sequence: Gantt, block table, week table
function noSequenceNote() {
  return `<p class="note">This site has no mining sequence, so diggers dig one face all shift. To plan by blocks, fill the
    <b>Sequence</b> sheet of the Excel site template (seq, digger, block, pit, material, tonnes, dest, optional readyAt / due / after / x / y)
    and the plan dates (start date, shifts per day, days), then rebuild the site with <code>geooperate new-site</code>.
    The fields are listed in <code>docs/config_schema.md</code> (section Mining sequence).</p>`;
}
// one row per block: planned (ready / due) and simulated (finished from blockLog, in progress from the digger's block)
function seqRows(s) {
  const out = [], nowH = s.t / 3600;
  for (const [dg, list] of Object.entries(s.seq || {})) {
    for (const b of list) {
      const log = s.blockLog.find((x) => x.digger === dg && x.block === b.block);
      const startH = log ? log.startH : b.startT === null ? null : b.startT / 3600, endH = log ? log.endH : null;
      const due = b.due ?? null, ref = endH ?? (due !== null && nowH > due ? nowH : null);
      out.push({ digger: dg, block: b.block, pit: b.pit, material: b.material, dest: b.dest, tonnes: b.tonnes, minedT: log ? log.tonnes : b.minedT,
        startH, endH, running: startH !== null && endH === null, readyAt: b.readyAt ?? null, due, after: b.after || null,
        late: due !== null && ref !== null ? ref - due : null });
    }
  }
  return out;
}
const ganttHorizon = (s) => Math.max(s.t / 3600, ...seqRows(s).flatMap((r) => [r.due ?? 0, r.readyAt ?? 0, r.endH ?? 0]), 1) * 1.04;
function planSummary(s) {
  const rows = seqRows(s), done = rows.filter((r) => r.endH !== null).length, late = rows.filter((r) => r.late > 0).length;
  return `<div class="note">Now ${whenH(s.t / 3600)} · ${done} of ${rows.length} blocks finished · ${fmt(rows.reduce((a, r) => a + r.minedT, 0))} of ${fmt(rows.reduce((a, r) => a + r.tonnes, 0))} t mined${late ? ` · <span style="color:var(--danger)">${late} late</span>` : ''}</div>`;
}
function seqTable(s) {
  const rows = seqRows(s);
  return `<table class="tbl"><tr><th>Block</th><th>Digger</th><th>Material</th><th>Tonnes</th><th>Mined</th><th>Start</th><th>Finish</th><th>Ready</th><th>Due</th><th>Late (h)</th></tr>
    ${rows.map((r) => `<tr><td>${r.block}</td><td>${r.digger}</td><td>${r.material || '-'}</td><td>${fmt(r.tonnes)}</td><td>${fmt(r.minedT)}${r.running ? ` (${fmt(r.minedT / r.tonnes * 100)} %)` : ''}</td>
      <td>${whenH(r.startH)}</td><td>${r.running ? 'in progress' : whenH(r.endH)}</td><td>${r.readyAt !== null ? whenH(r.readyAt) : r.after ? `after ${r.after}` : '-'}</td><td>${whenH(r.due)}</td>
      <td class="${r.late > 0 ? 'late' : r.late !== null ? 'early' : ''}">${r.late === null ? '-' : fmt(r.late, 1)}</td></tr>`).join('')}</table>`;
}
// Gantt per digger: top lane = plan (outline from ready to due, a tick where a block becomes ready),
// bottom lane = simulation (filled, coloured by material; lighter while in progress); red line = now
function gantt(c, s, horizonH) {
  if (!c) return;
  const rows = seqRows(s), diggers = [...new Set(rows.map((r) => r.digger))], laneH = 46;
  c.style.width = '100%'; c.style.height = `${30 + diggers.length * laneH}px`;
  const W = c.width = c.clientWidth * 2, H = c.height = c.clientHeight * 2, g = c.getContext('2d'); g.scale(2, 2);
  const w = W / 2, h = H / 2, L = 76, R = 8, X = (t) => L + Math.min(1, Math.max(0, t / horizonH)) * (w - L - R);
  const css = getComputedStyle(document.documentElement), text = css.getPropertyValue('--text').trim() || '#222', muted = css.getPropertyValue('--muted').trim() || '#888', line = css.getPropertyValue('--line').trim() || '#ddd';
  g.font = '10px Segoe UI'; g.textBaseline = 'middle';
  // time axis: a tick per day (per week for long horizons), labelled with the plan date
  const stepH = horizonH > 24 * 24 ? 168 : horizonH > 72 ? 24 : horizonH > 24 ? 6 : 2;
  for (let t = 0, i = 0; t <= horizonH; t += stepH, i++) {
    g.strokeStyle = line; g.beginPath(); g.moveTo(X(t), 14); g.lineTo(X(t), h - 2); g.stroke();
    const lab = stepH >= 24 ? whenH(t, false).slice(0, 5) : whenH(t).slice(-5);
    if (i % Math.max(1, Math.ceil((horizonH / stepH) / ((w - L) / 46))) === 0) { g.fillStyle = muted; g.fillText(lab, X(t) + 2, 7); }
  }
  diggers.forEach((dg, i) => {
    const y = 18 + i * laneH;
    g.font = 'bold 10px Segoe UI'; g.fillStyle = text; g.fillText(dg, 3, y + 17);
    g.font = '8px Segoe UI'; g.fillStyle = muted; g.textAlign = 'right'; g.fillText('plan', L - 3, y + 7); g.fillText('sim', L - 3, y + 27); g.textAlign = 'left'; g.font = '10px Segoe UI';
    let prevDue = 0;
    for (const r of rows.filter((x) => x.digger === dg)) {
      const col = cfg.materials[r.material]?.color || '#0e7490';
      // planned
      if (r.due !== null) {
        const a = r.readyAt ?? prevDue; prevDue = r.due;
        g.strokeStyle = col; g.lineWidth = 1.4; g.setLineDash([4, 2]); g.strokeRect(X(a), y, Math.max(2, X(r.due) - X(a)), 13); g.setLineDash([]);
        g.fillStyle = text; if (X(r.due) - X(a) > 24) g.fillText(r.block, X(a) + 3, y + 7);
      }
      if (r.readyAt !== null) {
        g.fillStyle = col; g.beginPath(); g.moveTo(X(r.readyAt), y + 14); g.lineTo(X(r.readyAt) - 4, y + 2); g.lineTo(X(r.readyAt) + 4, y + 2); g.fill();
        if (r.due === null) { g.fillStyle = muted; g.fillText(`${r.block} ready`, X(r.readyAt) + 6, y + 7); }
      }
      // simulated
      if (r.startH !== null) {
        const e = r.endH ?? s.t / 3600, x0 = X(r.startH), x1 = Math.max(x0 + 2, X(e)), yy = y + 19;
        g.globalAlpha = r.running ? 0.45 : 0.9; g.fillStyle = col; g.fillRect(x0, yy, x1 - x0, 16); g.globalAlpha = 1;
        if (r.late > 0) { g.strokeStyle = '#dc2626'; g.lineWidth = 1.6; g.strokeRect(x0, yy, x1 - x0, 16); }
        g.fillStyle = '#fff'; const lab = r.running ? `${r.block} ${fmt(r.minedT / r.tonnes * 100)} %` : r.block;
        if (x1 - x0 > g.measureText(lab).width + 6) g.fillText(lab, x0 + 3, yy + 8);
      }
    }
    g.strokeStyle = line; g.lineWidth = 1; g.beginPath(); g.moveTo(L, y + laneH - 6); g.lineTo(w - R, y + laneH - 6); g.stroke();
  });
  if (!s.done || s.t / 3600 < horizonH * 0.99) { g.strokeStyle = '#dc2626'; g.lineWidth = 1.2; g.beginPath(); g.moveTo(X(s.t / 3600), 14); g.lineTo(X(s.t / 3600), h - 2); g.stroke(); }
}
// tonnes by plan week from the cycles of a run, and blocks finished in the week
function weekTable(s) {
  const n = Math.max(1, Math.ceil(s.end / (168 * 3600))), wk = Array.from({ length: n }, () => ({ ore: 0, waste: 0, blocks: [] }));
  for (const c of s.cycles) { const w = wk[Math.min(n - 1, Math.floor(c.t / (168 * 3600)))]; if (isWasteMaterial(cfg, c.material)) w.waste += c.tons; else w.ore += c.tons; }
  for (const b of s.blockLog) wk[Math.min(n - 1, Math.floor(b.endH / 168))].blocks.push(b.block);
  return `<table class="tbl"><tr><th>Week</th><th>From</th><th>Ore t</th><th>Waste t</th><th>Total t</th><th>Blocks finished</th></tr>
    ${wk.map((w, i) => `<tr><td>Week ${i + 1}</td><td>${whenH(i * 168, false)}</td><td>${fmt(w.ore)}</td><td>${fmt(w.waste)}</td><td>${fmt(w.ore + w.waste)}</td><td>${w.blocks.length}${w.blocks.length ? ` (${w.blocks.join(', ')})` : ''}</td></tr>`).join('')}
    <tr><td><b>Total</b></td><td></td><td><b>${fmt(wk.reduce((a, w) => a + w.ore, 0))}</b></td><td><b>${fmt(wk.reduce((a, w) => a + w.waste, 0))}</b></td><td><b>${fmt(wk.reduce((a, w) => a + w.ore + w.waste, 0))}</b></td><td><b>${s.blockLog.length}</b></td></tr></table>`;
}
// step a simulation in the background in small chunks (the page stays responsive); a newer run cancels an older one
const runTokens = {};
function runChunked(s, untilT, progress, done, key = 'week') {
  const tok = key === 'week' ? ++ffToken : (runTokens[key] = (runTokens[key] || 0) + 1);
  const go = () => {
    if (tok !== (key === 'week' ? ffToken : runTokens[key])) return;
    const t0 = performance.now();
    while (!s.done && s.t < untilT && performance.now() - t0 < 50) for (let i = 0; i < 300 && !s.done && s.t < untilT; i++) s.step();
    progress?.(Math.min(1, s.t / Math.max(1, untilT)));
    if (s.done || s.t >= untilT) done(s); else setTimeout(go, 0);
  };
  setTimeout(go, 20);
}
const planConfig = () => { const c = structuredClone(cfg); c.durationH = (cfg.plan?.days || 7) * 24; c.dt = 1; return c; };
// week picker: restart on the plan calendar and fast-forward (headless, dt 1 s) to the start of the week, then run live
function fillWeekPicker() {
  const sel = $('#weekpick'); if (!sel) return;
  const days = cfg.plan?.days || 0;
  sel.classList.toggle('hidden', !days);
  if (!days) return;
  sel.innerHTML = `<option value="">Single shift (${fmt(cfg.durationH, 1)} h)</option>${Array.from({ length: Math.ceil(days / 7) }, (_, i) => `<option value="${i}">Week ${i + 1} (${whenH(i * 168, false)})</option>`).join('')}`;
  sel.value = planWeek === null ? '' : String(planWeek);
}
function jumpToWeek(w) {
  if (w === null) { resetSim(); return; }
  const c = planConfig(), n = buildNetwork(site), s = new Simulation(c, n), msg = $('#weekmsg');
  running = false; msg.textContent = 'Running… 0 %';
  runChunked(s, w * 168 * 3600, (f) => { msg.textContent = `Running… ${fmt(f * 100)} %`; }, () => {
    c.dt = cfg.dt; planWeek = w; net = n; sim = s; afterNewSim(); msg.textContent = '';
  });
}
$$('#dock [data-dtab]').forEach((b) => b.onclick = () => {
  dockTab = b.dataset.dtab; $$('#dock [data-dtab]').forEach((x) => x.classList.toggle('active', x === b));
  $('#dock').classList.remove('collapsed'); lastLog = -1; dockTimer = 0; renderDock();
});
async function fillSitePicker() {
  const sel = $('#sitepick'); if (!sel) return;
  if (!fillSitePicker.list) {
    try { fillSitePicker.list = await fetch('/Input/sites.json').then((r) => (r.ok ? r.json() : [])); } catch { fillSitePicker.list = []; }
  }
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const opts = (list) => list.map((s_) => `<option value="${esc(s_.ref)}">${esc(s_.name)}${s_.ref.startsWith('local:') ? ' (file)' : ''}</option>`).join('');
  const demoRefs = new Set(DEMO_SITES.map((d) => d.ref));
  const recent = recentSites().filter((r) => !demoRefs.has(r.ref)), server = (Array.isArray(fillSitePicker.list) ? fillSitePicker.list : []).map((s_) => ({ name: s_.name, ref: s_.url }));
  sel.insertAdjacentHTML('beforeend', `<optgroup label="Demos">${opts(DEMO_SITES)}</optgroup>`);
  if (recent.length) sel.insertAdjacentHTML('beforeend', `<optgroup label="Recent sites">${opts(recent)}</optgroup>`);
  if (server.length) sel.insertAdjacentHTML('beforeend', `<optgroup label="Server sites">${opts(server)}</optgroup>`);
  sel.insertAdjacentHTML('beforeend', '<option value="__open">Open site file…</option>');
  sel.value = SITE_URL || '';
  sel.onchange = () => {
    if (sel.value === '__open') { sel.value = SITE_URL || ''; pickSiteFile(); return; }
    location.search = sel.value ? siteRef(sel.value) : '';
  };
}
// drag a site.json onto the window to open it
let dragDepth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
window.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; document.body.classList.add('dropping'); });
window.addEventListener('dragleave', (e) => { if (!hasFiles(e)) return; if (--dragDepth <= 0) { dragDepth = 0; document.body.classList.remove('dropping'); } });
window.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener('drop', (e) => {
  if (!hasFiles(e)) return;
  dragDepth = 0; document.body.classList.remove('dropping');
  if (e.target.closest?.('input[type=file]')) return;          // a file field in a dialog takes its own drop
  e.preventDefault();
  const f = [...e.dataTransfer.files].find((x) => /\.json$/i.test(x.name));
  if (f) openSiteFile(f); else modal('Open site', '<p class="note">Drop a site file (<code>site.json</code>) to open it.</p>');
});
{ const b = document.getElementById('sitebadge');
  if (b) b.textContent = !site ? 'Sample' : DEMO_SITES.some((d) => d.ref === SITE_URL) ? 'Demo' : site.underground ? 'Underground' : 'Open pit'; }
if (siteError) setTimeout(() => modal('Open site', `<p class="note">${siteError} The built-in sample is shown instead.</p>`), 0);
else if (cfgDropped) setTimeout(() => modal('Site updated', '<p class="note">The site file has changed since you last opened it, so the settings saved in this browser for it were set aside and the site\'s own settings are used. To keep your own settings across site updates, use <b>Save project</b>.</p>'), 0);

// ================================================================== modal tools
function modal(title, html, after) { $('#mtitle').textContent = title; $('#mbody').innerHTML = html; $('#modal').classList.remove('hidden'); after?.(); }
$('#mclose').onclick = () => $('#modal').classList.add('hidden');
$('#modal').onclick = (e) => { if (e.target.id === 'modal') $('#modal').classList.add('hidden'); };

const tools = {
  timeline() {
    modal('Timeline - truck states', `<p class="note">Each bar is one truck; colours show its state over the measured period. Use the scroll to see the whole shift.</p>
      <canvas id="tl" style="width:100%;height:${40 + sim.trucks.length * 26}px"></canvas><div class="legend" style="position:static;display:inline-block;margin-top:6px">${STATES.map((s) => `<i style="background:${STATE_COLORS[s]}"></i>${s} &nbsp;`).join('')}</div>`, () => {
      const c = $('#tl'), W = c.width = c.clientWidth * 2, H = c.height = c.clientHeight * 2, g = c.getContext('2d'); g.scale(2, 2);
      const w = W / 2, t0 = sim.warm, t1 = Math.max(t0 + 60, sim.t), X = (t) => 60 + (t - t0) / (t1 - t0) * (w - 70);
      g.font = '11px Segoe UI'; g.fillStyle = '#555';
      sim.trucks.forEach((tr, i) => {
        const y = 20 + i * 26; g.fillStyle = '#333'; g.fillText(tr.id, 4, y + 13);
        const ev = sim.events.filter((e) => e.truck === tr.id); let cur = ev.length ? ev[0].from : tr.state, ts = t0;
        for (const e of ev) { g.fillStyle = STATE_COLORS[cur]; g.fillRect(X(ts), y, Math.max(0.5, X(e.t) - X(ts)), 18); cur = e.to; ts = e.t; }
        g.fillStyle = STATE_COLORS[cur]; g.fillRect(X(ts), y, Math.max(0.5, X(t1) - X(ts)), 18);
      });
      g.fillStyle = '#555'; g.fillText(hhmm(cfg.startClock + t0), 60, 12); g.fillText(hhmm(cfg.startClock + t1), w - 50, 12);
    });
  },
  sequence() {
    if (!cfg.sequence?.length || !sim.seq) { modal('Sequence - mining plan', noSequenceNote()); return; }
    const p = cfg.plan, planH = (p?.days || 7) * 24;
    const showRun = (s) => {
      $('#sqout').innerHTML = `<div class="sec">Whole plan: ${whenH(0, false)} to ${whenH(planH, false)} (${fmt(planH / 24)} days, headless run)</div>${planSummary(s)}
        <canvas id="sqgantt2" class="gantt"></canvas><div class="sec">By week</div>${weekTable(s)}<div class="sec">Blocks</div>${seqTable(s)}`;
      gantt($('#sqgantt2'), s, planH);
    };
    modal('Sequence - mining plan', `<p class="note">Plan lane: dashed outline from ready to due date, a triangle where a block becomes ready (blasted). Sim lane: blocks as the simulation mined them,
        coloured by material (lighter = in progress, red border = finished after its due date). The red line is now.${p ? ` Plan starts ${whenH(0)}, ${p.shiftsPerDay || 2} shifts a day, ${p.days} days.` : ''}</p>
      <div class="sec">Live run</div>${planSummary(sim)}<canvas id="sqgantt" class="gantt"></canvas>${seqTable(sim)}
      <button class="btn" id="sqrun">Run whole plan</button><span class="note" id="sqmsg"></span><div id="sqout"></div>`, () => {
      gantt($('#sqgantt'), sim, ganttHorizon(sim));
      if (planRun && planRun.cfgJson === JSON.stringify(cfg)) showRun(planRun.s);
      $('#sqrun').onclick = () => {
        $('#sqrun').disabled = true; $('#sqmsg').textContent = ' Running… 0 %';
        const c = planConfig(), s = new Simulation(c, buildNetwork(site)), key = JSON.stringify(cfg);
        runChunked(s, s.end, (f) => { if ($('#sqmsg')) $('#sqmsg').textContent = ` Running… ${fmt(f * 100)} %`; }, () => {
          planRun = { s, cfgJson: key };
          if (!$('#sqout')) return;
          $('#sqrun').disabled = false; $('#sqmsg').textContent = ''; showRun(s);
        }, 'plan');
      };
    });
  },
  monitor() {
    const k = sim.kpis();
    modal('Monitor - live status and alerts', `<div class="kpis" style="grid-template-columns:repeat(4,1fr)">${kpi(fmt(k.bcmPerH), 'bcm/h')}${kpi(k.blockedNow, 'trucks blocked now')}
      ${kpi(Object.values(sim.loaders).reduce((a, l) => a + l.queue.length, 0), 'trucks queuing at diggers')}${kpi(Object.values(sim.dumps).reduce((a, d) => a + d.queue.length, 0), 'trucks queuing at dumps')}</div>
      <div class="sec">Alerts</div><table class="tbl"><tr><th>Time</th><th>Level</th><th style="text-align:left">Message</th></tr>
      ${sim.alerts.slice(-60).reverse().map((a) => `<tr><td>${hhmm(cfg.startClock + a.t)}</td><td>${a.level}</td><td style="text-align:left">${a.msg}</td></tr>`).join('') || '<tr><td colspan=3>No alerts</td></tr>'}</table>`);
  },
  report() {
    const k = sim.kpis();
    const rowsT = Object.values(k.byTruck).map((t) => [t.id, t.fleet, t.route, t.trips, t.tons.toFixed(1), t.bcm.toFixed(1), (t.utilisation * 100).toFixed(1), (t.availability * 100).toFixed(1), t.fuelL.toFixed(1), t.kwh.toFixed(1), t.distKm.toFixed(2), (t.blockedS / 60).toFixed(1), ((t.stateS.Standby || 0) / 60).toFixed(1)]);
    const head = ['Truck', 'Fleet', 'Route', 'Trips', 't', 'bcm', 'Util %', 'Avail %', 'Fuel L', 'Trolley kWh', 'km', 'Blocked min', 'Standby min'];
    modal('Report - shift summary', `<div class="kpis" style="grid-template-columns:repeat(5,1fr)">${kpi(fmt(k.bcm), 'bcm moved')}${kpi(fmt(k.tons), 't moved')}${kpi(k.trips, 'trips')}${kpi(fmt(k.bcmPerH), 'bcm/h')}${kpi(fmt(k.costs.perBcm, 2), `${cfg.costs.currency}/bcm`)}</div>
      <p class="note">Measured period ${fmt(k.hours, 2)} h after a ${cfg.warmupH} h warm-up. Simulation results support planning; they are not a substitute for field time studies.</p>
      <div class="sec">Trucks</div><table class="tbl"><tr>${head.map((x) => `<th>${x}</th>`).join('')}</tr>${rowsT.map((r) => `<tr>${r.map((v) => `<td>${v}</td>`).join('')}</tr>`).join('')}</table>
      <div class="sec">Diggers</div><table class="tbl"><tr><th>Digger</th><th>Material</th><th>Loads</th><th>t</th><th>bcm</th><th>Util %</th><th>Avail %</th><th>Fuel L</th></tr>${Object.values(k.byLoader).map((l) => `<tr><td>${l.id}</td><td>${l.material}</td><td>${l.loads}</td><td>${fmt(l.tons)}</td><td>${fmt(l.bcm)}</td><td>${fmt(l.utilisation * 100, 1)}</td><td>${fmt(l.availability * 100, 1)}</td><td>${fmt(l.fuelL)}</td></tr>`).join('')}</table>
      <div class="sec">Costs</div><table class="tbl"><tr><th>Item</th><th>${cfg.costs.currency}</th></tr>${Object.entries(k.costs).map(([n, v]) => `<tr><td>${n}</td><td>${fmt(v, 2)}</td></tr>`).join('')}</table>
      <button class="btn" id="dlcsv">Download trucks CSV</button><button class="btn ghost" id="dljson">Download full results (JSON)</button><button class="btn ghost" id="dlcyc">Download cycles CSV</button><button class="btn ghost" id="dlmg" title="Rows for MineGeo's production movements table (date, shift, source, destination, material class, loads, tonnes)">MineGeo movements CSV</button>`, () => {
      $('#dlcsv').onclick = () => download('geooperate_trucks.csv', csv([head, ...rowsT]));
      $('#dljson').onclick = () => download('geooperate_results.json', JSON.stringify({ config: cfg, kpis: k, routes: sim.routes, blockLog: sim.blockLog, series: sim.series, cycles: sim.cycles }, null, 1), 'application/json');
      $('#dlmg').onclick = () => {                                     // same rows as geooperate.connectors.minegeo
        const day0 = planDate(0) ? cfg.plan.startDate : new Date().toISOString().slice(0, 10), fleetOf = Object.fromEntries(cfg.fleet.map((f) => [f.id, f.fleet])), g = {};
        for (const c of sim.cycles) {
          const r = sim.routes[c.route] || cfg.routes[c.route] || {}, lid = c.loader || r.loader, did = c.dest || r.dump;
          const L = cfg.loaders[lid] || {}, D = cfg.dumps[did] || {}, hr = ((cfg.startClock + c.t) / 3600) % 24;
          const dest = D.kind === 'crusher' ? 'Crusher' : D.kind === 'stockpile' ? 'Stockpile' : isWasteMaterial(cfg, c.material) ? 'Waste dump' : 'ROM pad';
          // a multi-day run (mining plan) moves on one day per 24 h; a night shift belongs to the day it started
          const clock = cfg.startClock + c.t, day = new Date(Date.parse(`${day0}T00:00:00Z`) + (Math.floor(clock / 86400) - (hr < 6 ? 1 : 0)) * 86400000);
          const key = [day.toISOString().slice(0, 10), hr >= 6 && hr < 18 ? 'Day' : 'Night', L.face || lid, dest, D.name || did, isWasteMaterial(cfg, c.material) ? 'Waste' : (cfg.materials[c.material]?.minegeoClass || 'HG'), fleetOf[c.truck] || c.truck].join('|');
          (g[key] ??= { n: 0, t: 0 }); g[key].n++; g[key].t += c.tons;
        }
        const head = ['date', 'shift', 'source_type', 'source_id', 'destination_type', 'destination_id', 'material_class', 'loads', 'tonnes_basis', 'tonnes_wet', 'moisture_pct', 'tonnes_dry', 'truck_id', 'comment'];
        const rows = Object.entries(g).map(([key, v]) => { const [day, sh, src, dt, di, mc, tr] = key.split('|'); return [day, sh, 'Bench', src, dt, di, mc, v.n, 'Truck factor', '', '', v.t.toFixed(1), tr, 'GeoOperate simulation']; });
        download('geooperate_minegeo_movements.csv', csv([head, ...rows]));
      };
      $('#dlcyc').onclick = () => download('geooperate_cycles.csv', csv([['time_h', 'truck', 'route', 'digger', 'dump', 'material', 't', 'bcm', 'cycle_min', ...STATES], ...sim.cycles.map((c) => [(c.t / 3600).toFixed(3), c.truck, c.route, c.loader || sim.routes[c.route]?.loader || '', c.dest || sim.routes[c.route]?.dump || '', c.material, c.tons.toFixed(1), c.bcm.toFixed(1), (c.total / 60).toFixed(2), ...STATES.map((s) => ((c.parts[s] || 0) / 60).toFixed(2))])]));
    });
  },
  cycle() {
    const byRoute = {};
    for (const c of sim.cycles) { byRoute[c.route] ??= { n: 0, parts: {} }; byRoute[c.route].n++; for (const s of STATES) byRoute[c.route].parts[s] = (byRoute[c.route].parts[s] || 0) + (c.parts[s] || 0); }
    const rowsHtml = Object.entries(byRoute).map(([r, v]) => { const tot = STATES.reduce((a, s) => a + v.parts[s], 0) / v.n;
      return `<tr><td>${r}</td><td>${v.n}</td>${STATES.map((s) => `<td>${fmt(v.parts[s] / v.n / 60, 2)}</td>`).join('')}<td><b>${fmt(tot / 60, 2)}</b></td></tr>
        <tr><td colspan="${STATES.length + 3}"><div style="display:flex;height:12px;border-radius:3px;overflow:hidden">${STATES.map((s) => `<div title="${s}" style="width:${v.parts[s] / v.n / tot * 100}%;background:${STATE_COLORS[s]}"></div>`).join('')}</div></td></tr>`; }).join('');
    modal('Cycle - average cycle time by component (min)', `<table class="tbl"><tr><th>Route</th><th>Cycles</th>${STATES.map((s) => `<th>${s}</th>`).join('')}<th>Total</th></tr>${rowsHtml || '<tr><td colspan=12>No completed cycles yet</td></tr>'}</table>`);
  },
  sizer() {
    modal('Sizer - trucks needed per route', `<p class="note">Runs the simulation in the background for each fleet size (2-hour runs) and shows production, digger utilisation and cost per bcm. Takes a few seconds.</p>
      <label>Route <select id="szroute">${Object.keys(cfg.routes).map((r) => `<option>${r}</option>`).join('')}</select></label>
      <label style="margin-left:10px">Trucks from <input id="szmin" type="number" value="1"> to <input id="szmax" type="number" value="8"></label>
      <button class="btn" id="szrun">Run</button><div id="szout"></div>`, () => {
      $('#szrun').onclick = () => {
        const route = $('#szroute').value, lo = +$('#szmin').value, hi = +$('#szmax').value, out = [];
        $('#szout').innerHTML = '<p class="note">Running...</p>';
        setTimeout(() => {
          for (let n = lo; n <= hi; n++) {
            const c = structuredClone(cfg); c.routes = { [route]: cfg.routes[route] };
            c.fleet = Array.from({ length: n }, (_, i) => ({ id: `T${i + 1}`, fleet: 'Sizer', route, cls: Object.keys(cfg.truckClasses)[0] }));
            c.warmupH = 0.25; const k = runHeadless(c, 2.25, net);
            out.push([n, k.bcmPerH, k.byLoader[cfg.routes[route].loader]?.utilisation || 0, k.costs.perBcm, Object.values(k.byTruck).reduce((a, t) => a + t.blockedS, 0) / 60]);
          }
          const best = out.reduce((a, b) => (b[3] < a[3] ? b : a));
          $('#szout').innerHTML = `<table class="tbl" style="margin-top:8px"><tr><th>Trucks</th><th>bcm/h</th><th>Digger util %</th><th>${cfg.costs.currency}/bcm</th><th>Blocked min</th></tr>${out.map((r) => `<tr style="${r === best ? 'font-weight:700;color:var(--accent)' : ''}"><td>${r[0]}</td><td>${fmt(r[1])}</td><td>${fmt(r[2] * 100, 1)}</td><td>${fmt(r[3], 2)}</td><td>${fmt(r[4], 1)}</td></tr>`).join('')}</table>
            <p class="note">Lowest cost per bcm: ${best[0]} trucks. Current fleet on this route: ${sim.trucks.filter((t) => t.route === route).length}.</p>`;
        }, 30);
      };
    });
  },
  planner() {
    const k = sim.kpis(), remainingH = Math.max(0, (sim.end - sim.t) / 3600);
    modal('Planner - shift targets', `<p class="note">Set the shift target per material; projection = moved so far + current rate × remaining time.</p>
      <table class="tbl"><tr><th>Material</th><th>Target bcm</th><th>Moved</th><th>Projected</th><th>%</th></tr>
      ${Object.keys(cfg.materials).map((m) => { cfg.targets ??= {}; const moved = k.byMaterial[m]?.bcm || 0, proj = moved + (moved / k.hours) * remainingH, tgt = cfg.targets[m] || Math.max(1, Math.round(proj / 100) * 100);
        return `<tr><td>${m}</td><td><input data-tgt="${m}" type="number" value="${tgt}"></td><td>${fmt(moved)}</td><td>${fmt(proj)}</td><td style="color:${proj >= tgt ? 'var(--ok)' : 'var(--danger)'}">${fmt(proj / tgt * 100, 0)}</td></tr>`; }).join('')}</table>
      <button class="btn" id="plsave">Save targets</button>`, () => { $('#plsave').onclick = () => { $$('[data-tgt]').forEach((i) => cfg.targets[i.dataset.tgt] = +i.value); saveLocalConfig(); tools.planner(); }; });
  },
  scenarios() {
    const drawTbl = () => `<table class="tbl"><tr><th>Scenario</th><th>Trucks</th><th>bcm/h</th><th>t/h</th><th>Fuel L/h</th><th>${cfg.costs.currency}/bcm</th><th>Blocked min</th><th></th></tr>
      ${scenarios.map((s, i) => `<tr><td>${s.name}</td><td>${s.trucks}</td><td>${fmt(s.k.bcmPerH)}</td><td>${fmt(s.k.tPerH)}</td><td>${fmt(s.k.fuelL / s.k.hours)}</td><td>${fmt(s.k.costs.perBcm, 2)}</td><td>${fmt(Object.values(s.k.byTruck).reduce((a, t) => a + t.blockedS, 0) / 60, 1)}</td><td><button class="btn ghost" data-load="${i}">Load</button></td></tr>`).join('') || '<tr><td colspan=8>No scenarios yet</td></tr>'}</table>`;
    modal('Scenarios - compare set-ups', `<div id="sctbl">${drawTbl()}</div>
      <div class="sec">New scenario (full ${cfg.durationH} h shift, background run)</div>
      <label>Name <input id="scname" value="Scenario ${scenarios.length + 1}" style="width:140px"></label>
      ${Object.keys(cfg.routes).map((r) => `<label style="margin-left:8px">${r} trucks <input type="number" data-route="${r}" value="${sim.trucks.filter((t) => t.route === r).length}"></label>`).join('')}
      <label style="margin-left:8px"><input type="checkbox" id="sctrolley" style="width:auto" ${cfg.roads.trolleyOnRamp ? 'checked' : ''}> trolley on ramp</label>
      <br><button class="btn" id="scrun">Run scenario</button><button class="btn ghost" id="sccur">Save current live run</button>
      <div class="sec">Repeat runs - P10 / P50 / P90</div>
      <p class="note">Runs the current set-up several times with different random seeds and shows the spread. P10 = 1 run in 10 is below, P90 = 1 in 10 is above.
        The spread comes from the variability (CVs) of loading, spotting, dumping and speed${cfg.variability ? ` (now: load ${cfg.variability.loadCV ?? 0}, spot ${cfg.variability.spotCV ?? 0}, dump ${cfg.variability.dumpCV ?? 0}, speed ${cfg.variability.speedCV ?? 0})` : ''} and from breakdowns.</p>
      <label>Runs <input id="rpn" type="number" value="10" min="2" max="200"></label>
      <label style="margin-left:8px">Hours <input id="rph" type="number" value="${cfg.durationH}" min="1" step="1"></label>
      ${cfg.variability ? '' : `<label style="margin-left:8px"><input type="checkbox" id="rpdef" style="width:auto" checked> no variability set: use default CVs (load 0.10, spot 0.15, dump 0.15, speed 0.05) for these runs</label>`}
      <br><button class="btn" id="rprun">Run repeats</button><span class="note" id="rpmsg"></span><div id="rpout"></div>`, () => {
      const wire = () => $$('[data-load]').forEach((b) => b.onclick = () => { cfg = structuredClone(scenarios[+b.dataset.load].cfg); resetSim(); $('#modal').classList.add('hidden'); });
      wire();
      $('#rprun').onclick = () => {
        const n = Math.max(2, Math.min(200, +$('#rpn').value || 10)), hours = Math.max(0.5, +$('#rph').value || cfg.durationH), c = structuredClone(cfg);
        const useDef = !c.variability && $('#rpdef')?.checked;
        if (useDef) c.variability = { ...DEFAULT_CV };
        $('#rprun').disabled = true; $('#rpmsg').textContent = ` Running ${n} runs of ${fmt(hours, 1)} h…`;
        setTimeout(() => {
          const t0 = performance.now(), rep = runReplications(c, n, net, hours), secs = (performance.now() - t0) / 1000;
          if (!$('#rpout')) return;
          $('#rprun').disabled = false; $('#rpmsg').textContent = ` ${n} runs in ${fmt(secs, 1)} s`;
          const cur = cfg.costs.currency, cyc = (k) => { const r = Object.values(k.byRoute).filter((x) => x.loads); return r.length ? r.reduce((a, x) => a + x.avgCycleMin * x.loads, 0) / r.reduce((a, x) => a + x.loads, 0) : 0; };
          const M = [['t/h', 'tPerH', (k) => k.tPerH, 0], ['Cycle min', 'cycleMin', cyc, 2], ['Truck fuel L/t', 'litresPerT', (k) => k.litresPerT, 3],
            [`Cost ${cur}/t`, 'costPerT', (k) => k.costs.perT, 2], ['Truck availability %', 'truckAvailability', (k) => k.truckAvailability * 100, 1]];
          const val = (m, q) => rep[m[1]][q] * (m[1] === 'truckAvailability' ? 100 : 1);
          $('#rpout').innerHTML = `<table class="tbl" style="margin-top:8px"><tr><th>Result</th><th>P10</th><th>P50</th><th>P90</th><th>Mean</th><th>P90 / P10</th></tr>
            ${M.map((m) => `<tr><td>${m[0]}</td>${['p10', 'p50', 'p90', 'mean'].map((q) => `<td>${fmt(val(m, q), m[3])}</td>`).join('')}<td>${val(m, 'p10') ? fmt(val(m, 'p90') / val(m, 'p10'), 2) : '-'}</td></tr>`).join('')}</table>
            <div class="sec">Spread of the runs (% of P50; bar = P10 to P90, line = P50, dots = runs)</div><canvas id="rpchart" style="width:100%;height:${24 + M.length * 26}px"></canvas>
            <p class="note">${n} runs of ${fmt(hours, 1)} h${useDef ? ', default CVs' : ''}. Saved to the scenario list as the run nearest the P50 t/h.</p>`;
          spreadChart($('#rpchart'), M.map((m) => ({ name: m[0], vals: rep.runs.map(m[2]), p10: val(m, 'p10'), p50: val(m, 'p50'), p90: val(m, 'p90') })));
          const mid = rep.runs.reduce((a, k) => (Math.abs(k.tPerH - rep.tPerH.p50) < Math.abs(a.tPerH - rep.tPerH.p50) ? k : a));
          const { runs, ...summary } = rep;
          scenarios.push({ name: `${$('#scname').value} (P50 of ${n})`, trucks: Object.keys(mid.byTruck).length, k: mid, cfg: c, rep: summary });
          $('#sctbl').innerHTML = drawTbl(); wire();
        }, 30);
      };
      $('#sccur').onclick = () => { scenarios.push({ name: `Live ${hhmm(cfg.startClock + sim.t)}`, trucks: sim.trucks.length, k: sim.kpis(), cfg: structuredClone(cfg) }); $('#sctbl').innerHTML = drawTbl(); wire(); };
      $('#scrun').onclick = () => {
        const c = structuredClone(cfg); c.fleet = []; let n = 0;
        $$('[data-route]').forEach((i) => { for (let k = 0; k < +i.value; k++) c.fleet.push({ id: `DT${String(201 + n++)}`, fleet: cfg.fleet.find((f) => f.route === i.dataset.route)?.fleet || 'Fleet A', route: i.dataset.route, cls: Object.keys(cfg.truckClasses)[0] }); });
        c.roads.trolleyOnRamp = $('#sctrolley').checked;
        $('#scrun').textContent = 'Running...';
        setTimeout(() => { const k = runHeadless(c, null, net); scenarios.push({ name: $('#scname').value, trucks: c.fleet.length, k, cfg: c }); $('#sctbl').innerHTML = drawTbl(); wire(); $('#scrun').textContent = 'Run scenario'; }, 30);
      };
    });
  },
  calibrate() {
    const k = sim.kpis(), r0 = Object.keys(k.byRoute)[0];
    modal('Calibrate - match observed cycle times', `<p class="note">Enter the average cycle time measured in the field (e.g. from dispatch or time studies). GeoOperate scales truck speeds so the simulated cycle matches, then restarts.</p>
      <table class="tbl"><tr><th>Route</th><th>Simulated (min)</th><th>Observed (min)</th></tr>
      ${Object.entries(k.byRoute).map(([r, v]) => `<tr><td>${r}</td><td>${fmt(v.avgCycleMin, 2)}</td><td><input data-obs="${r}" type="number" step="0.1" value="${fmt(v.avgCycleMin, 1)}"></td></tr>`).join('') || '<tr><td colspan=3>Run the simulation until cycles complete first</td></tr>'}</table>
      ${row('Current speed factor', fmt(cfg.calib.speedFactor, 3))}<button class="btn" id="calgo" ${r0 ? '' : 'disabled'}>Calibrate and restart</button>`, () => {
      $('#calgo')?.addEventListener('click', () => {
        // only the travel part of the cycle depends on speed: scale it so simulated travel = observed cycle minus
        // the simulated non-travel time (spot, load, queue, dump), weighted by the number of cycles on each route
        const part = {}; for (const c of sim.cycles) { const p = (part[c.route] ??= { n: 0, trav: 0 }); p.n++; p.trav += (c.parts['Travel Empty'] || 0) + (c.parts['Travel Loaded'] || 0); }
        let num = 0, den = 0;
        $$('[data-obs]').forEach((i) => {
          const sv = k.byRoute[i.dataset.obs], p = part[i.dataset.obs]; if (!sv || !p || !+i.value) return;
          const travSim = p.trav / p.n / 60, other = sv.avgCycleMin - travSim, travObs = Math.max(0.2, +i.value - other);
          num += travSim * p.n; den += travObs * p.n;
        });
        if (den) cfg.calib.speedFactor = Math.max(0.3, Math.min(2, cfg.calib.speedFactor * num / den));
        saveLocalConfig(); resetSim(); $('#modal').classList.add('hidden');
      });
    });
  },
  assign() {
    modal('Assign - trucks to routes', `<p class="note">A truck switches after its next dump. Use this to move trucks between diggers live.</p>
      <table class="tbl"><tr><th>Truck</th><th>Fleet</th><th>Current</th><th>New assignment</th></tr>
      ${sim.trucks.map((t) => `<tr><td>${t.id}</td><td>${t.fleet}</td><td>${t.route}</td><td><select data-as="${t.id}" style="width:160px">${Object.keys(sim.routes).map((r) => `<option ${r === (sim.pendingAssign[t.id] || t.route) ? 'selected' : ''}>${r}</option>`).join('')}</select></td></tr>`).join('')}</table>
      <button class="btn" id="asgo">Apply</button>`, () => {
      $('#asgo').onclick = () => { $$('[data-as]').forEach((s) => { const t = sim.trucks.find((x) => x.id === s.dataset.as); if (s.value !== t.route) sim.assign(t.id, s.value); const f = cfg.fleet.find((x) => x.id === t.id); if (f) f.route = s.value;
        if (!cfg.routes[s.value] && sim.routes[s.value]) cfg.routes[s.value] = structuredClone(sim.routes[s.value]);   // a route the sequence / dispatch added
      }); saveLocalConfig(); $('#modal').classList.add('hidden'); };
    });
  },
  config() {
    const tc = Object.entries(cfg.truckClasses)[0], cls = tc[1];
    const num = (path, v, step = 1) => `<input data-cfg="${path}" type="number" step="${step}" value="${v}">`;
    const opt = (path, v, step = 0.1) => `<input data-cfg="${path}" data-opt="1" type="number" step="${step}" min="0" placeholder="none" value="${v ?? ''}">`;
    const sh = cfg.shift || {}, va = cfg.variability || {}, clk = (v) => (typeof v === 'number' ? hhmm(v) : v);
    modal('Config - equipment, roads and costs', `<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px">
      <div><div class="sec">Truck class ${tc[0]}</div>${['payloadT', 'emptyT', 'powerKW', 'vmaxEmpty', 'vmaxLoaded', 'spotLoadS', 'spotDumpS', 'dumpS', 'idleLph', 'lphPerKW', 'tankL'].map((p) => row(p, num(`truckClasses.${tc[0]}.${p}`, cls[p], 0.01))).join('')}</div>
      <div><div class="sec">Diggers</div>${Object.entries(cfg.loaders).map(([id, l]) => row(`${id} bucket m³`, num(`loaders.${id}.bucketM3`, l.bucketM3, 0.5)) + row(`${id} pass s`, num(`loaders.${id}.passS`, l.passS))).join('')}
        <div class="sec">Dumps</div>${Object.entries(cfg.dumps).map(([id, d]) => row(`${d.name} spots`, num(`dumps.${id}.spots`, d.spots))).join('')}
        <div class="sec">Roads</div>${row('Rolling resistance %', num('roads.rollingResistPct', cfg.roads.rollingResistPct, 0.1))}${row('Following gap m', num('roads.followGapM', cfg.roads.followGapM))}${row('Trolley on ramp', `<input data-cfg="roads.trolleyOnRamp" type="checkbox" style="width:auto" ${cfg.roads.trolleyOnRamp ? 'checked' : ''}>`)}
        <div class="sec">Costs (${cfg.costs.currency})</div>${['dieselPerL', 'electricityPerKWh', 'truckPerH', 'loaderPerH'].map((p) => row(p, num(`costs.${p}`, cfg.costs[p], 0.01))).join('')}
        <div class="sec">Shift</div>${row('Duration h', num('durationH', cfg.durationH))}${row('Warm-up h', num('warmupH', cfg.warmupH, 0.25))}</div></div>
      <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px">
      <div><div class="sec">Shift calendar</div>${row('Shift change min', num('shift.changeMinutes', sh.changeMinutes ?? 0))}
        ${row('Breaks', `<input id="cfgbreaks" style="width:150px" placeholder="12:00/30, 00:00/30" value="${(sh.breaks || []).map((b) => `${clk(b.at)}/${b.minutes}`).join(', ')}">`)}
        ${row('Blasts', `<input id="cfgblasts" style="width:150px" placeholder="13:00/15/pit" value="${(sh.blasts || []).map((b) => [clk(b.at), b.minutes, b.pit].filter((x) => x !== undefined && x !== null && x !== '').join('/')).join(', ')}">`)}
        <p class="note">Breaks as HH:MM/minutes, blasts as HH:MM/minutes/pit (pit optional = all pits), separated by commas. They repeat every day.</p>
        <div class="sec">Dispatch</div>${row('Truck dispatch', `<select data-cfg="dispatch" data-kind="text"><option value="fixed" ${cfg.dispatch !== 'dynamic' ? 'selected' : ''}>fixed routes</option><option value="dynamic" ${cfg.dispatch === 'dynamic' ? 'selected' : ''}>dynamic</option></select>`)}
        <p class="note">Dynamic: after each dump a truck goes to the digger that would wait longest for its next truck.</p>
        <div class="sec">Single-lane ramps</div>${row('Ramps under 15 m one lane', `<input data-cfg="roads.singleLaneRamps" type="checkbox" style="width:auto" ${cfg.roads.singleLaneRamps ? 'checked' : ''}>`)}${row('Max wait at the ramp s', num('roads.laneMaxWaitS', cfg.roads.laneMaxWaitS ?? 180))}</div>
      <div><div class="sec">Variability (CV)</div>${[['loadCV', 'Loading'], ['spotCV', 'Spotting'], ['dumpCV', 'Dumping'], ['speedCV', 'Speed per trip']].map(([p, n]) => row(n, num(`variability.${p}`, va[p] ?? 0, 0.01))).join('')}
        <p class="note">Coefficient of variation (SD / mean) of each time; all 0 = every cycle the same. Typical: 0.10, 0.15, 0.15, 0.05.</p>
        <div class="sec">Breakdowns (h)</div>${row(`${tc[0]} MTBF`, opt(`truckClasses.${tc[0]}.mtbfH`, cls.mtbfH))}${row(`${tc[0]} MTTR`, opt(`truckClasses.${tc[0]}.mttrH`, cls.mttrH))}
        ${Object.entries(cfg.loaders).map(([id, l]) => row(`${id} MTBF`, opt(`loaders.${id}.mtbfH`, l.mtbfH)) + row(`${id} MTTR`, opt(`loaders.${id}.mttrH`, l.mttrH))).join('')}
        <p class="note">Mean time between failures and mean repair time. Empty = no breakdowns.</p></div>
      <div><div class="sec">Crusher feed limit</div>${Object.entries(cfg.dumps).map(([id, d]) => row(`${d.name} max t/h`, opt(`dumps.${id}.maxTph`, d.maxTph, 10))).join('')}
        <p class="note">Empty = no limit. With a limit, trucks wait while the crusher bin is full.</p></div></div>
      <button class="btn" id="cfgok">Apply and restart</button><button class="btn ghost" id="cfgdef">Restore defaults</button><span class="note" id="cfgmsg"></span>`, () => {
      $('#cfgok').onclick = () => {
        const parse = (s, blast) => {
          const out = [];
          for (const part of s.split(',').map((x) => x.trim()).filter(Boolean)) {
            const [at, mins, ...pit] = part.split('/').map((x) => x.trim());
            if (!/^\d{1,2}:\d{2}$/.test(at) || !(+mins > 0)) throw new Error(`"${part}" is not HH:MM/minutes${blast ? '[/pit]' : ''}`);
            out.push(blast && pit.length ? { at, minutes: +mins, pit: pit.join('/') } : { at, minutes: +mins });
          }
          return out;
        };
        let breaks, blasts;
        try { breaks = parse($('#cfgbreaks').value, false); blasts = parse($('#cfgblasts').value, true); }
        catch (e) { $('#cfgmsg').textContent = ` ${e.message}`; return; }
        $$('[data-cfg]').forEach((i) => {
          const ks = i.dataset.cfg.split('.'); let o = cfg; ks.slice(0, -1).forEach((k) => o = (o[k] ??= {})); const key = ks.at(-1);
          if (i.type === 'checkbox') o[key] = i.checked;
          else if (i.dataset.kind === 'text') o[key] = i.value;
          else if (i.dataset.opt && i.value === '') delete o[key];
          else o[key] = +i.value;
        });
        cfg.shift = { ...(cfg.shift || {}), breaks, blasts };
        if (!Object.values(cfg.variability || {}).some((v) => v > 0)) delete cfg.variability;     // all 0 = deterministic
        saveLocalConfig(); resetSim(); $('#modal').classList.add('hidden');
      };
      $('#cfgdef').onclick = () => { cfg = baseConfig(); saveLocalConfig(); resetSim(); $('#modal').classList.add('hidden'); };
    });
  },
  blocksDialog() {
    if (!blockLayer) { modal('Block model', '<p class="note">This site has no block model.</p>'); return; }
    const opt = (v, t) => `<option value="${v}" ${blockLayer.by() === v ? 'selected' : ''}>${t}</option>`;
    modal('Block model', `<p class="note">${site.blocks.x.length.toLocaleString()} blocks of ${site.blocks.size} m from the site's block model. While blocks are shown the ground is see-through.</p>
      ${row('Show', `<input type="checkbox" id="bmon" style="width:auto" ${blockLayer.visible ? 'checked' : ''}>`)}
      ${row('Draw as', `<select id="bmmode"><option value="blocks" ${blockLayer.mode() === 'blocks' ? 'selected' : ''}>True-size blocks</option><option value="dots" ${blockLayer.mode() === 'dots' ? 'selected' : ''}>Dots</option></select>`)}
      ${row('Colour', `<select id="bmby" style="width:160px">${opt('classes', 'Grade classes')}${opt('grade', 'Grade (continuous)')}${opt('orewaste', 'Ore / waste')}${blockLayer.cats().map((c) => opt(`cat:${c}`, c)).join('')}</select>`)}
      ${row('Grade class limits', `<input id="bmbr" style="width:160px" value="${blockLayer.breaks()}">`)}
      ${row('Blocks below cut-off too', `<input type="checkbox" id="bmw" style="width:auto">`)}
      ${row('Only inside the FS pits', `<input type="checkbox" id="bmpit" style="width:auto">`)}
      <button class="btn" id="bmok">Apply</button>`, () => {
      $('#bmok').onclick = () => {
        blockLayer.set({ mode: $('#bmmode').value, by: $('#bmby').value, breaks: $('#bmbr').value, waste: $('#bmw').checked, onlyPit: $('#bmpit').checked });
        setBlocks($('#bmon').checked); $('#modal').classList.add('hidden');
      };
    });
  },
  display() {
    const ck = (k, t) => `<label style="display:block;margin:5px 0"><input type="checkbox" data-disp="${k}" style="width:auto" ${DISPLAY[k] ? 'checked' : ''}> ${t}</label>`;
    modal('Display', `<div style="display:grid;grid-template-columns:1fr 1fr;gap:16px"><div><div class="sec">Show</div>${ck('labels', 'Labels')}${ck('contours', 'Contour lines')}${ck('berms', 'Road berms')}${ck('shadows', 'Shadows')}</div>
      <div><div class="sec">Terrain colour</div>${['elevation', 'earth'].map((m) => `<label style="display:block;margin:5px 0"><input type="radio" name="tcol" value="${m}" style="width:auto" ${DISPLAY.terrain === m ? 'checked' : ''}> ${m === 'elevation' ? 'By elevation' : 'Earth (slope shaded)'}</label>`).join('')}</div></div>
      ${UG ? `<div class="sec">Underground transparency (changes as you drag)</div>
        <label style="display:flex;gap:8px;align-items:center;margin:6px 0">Tunnels <input type="range" id="ugop" min="0.05" max="1" step="0.05" value="${DISPLAY.ugOpacity ?? 0.45}" style="flex:1"> <span id="ugopv">${Math.round((DISPLAY.ugOpacity ?? 0.45) * 100)} %</span></label>
        <label style="display:flex;gap:8px;align-items:center;margin:6px 0">Ground <input type="range" id="grop" min="0" max="1" step="0.02" value="${DISPLAY.groundOpacity ?? UG_GROUND}" style="flex:1"> <span id="gropv">${Math.round((DISPLAY.groundOpacity ?? UG_GROUND) * 100)} %</span></label>` : ''}
      <button class="btn" id="dispok">Apply</button>`, () => {
      if (UG) {
        const save = () => localStorage.setItem('geooperate.display', JSON.stringify(DISPLAY));
        $('#ugop').oninput = (e) => { DISPLAY.ugOpacity = +e.target.value; setUgOpacity(DISPLAY.ugOpacity); $('#ugopv').textContent = `${Math.round(DISPLAY.ugOpacity * 100)} %`; save(); };
        $('#grop').oninput = (e) => { DISPLAY.groundOpacity = +e.target.value; setGroundOpacity(DISPLAY.groundOpacity); $('#gropv').textContent = `${Math.round(DISPLAY.groundOpacity * 100)} %`; save(); };
      }
      $('#dispok').onclick = () => {
        $$('[data-disp]').forEach((c) => DISPLAY[c.dataset.disp] = c.checked); DISPLAY.terrain = $('input[name=tcol]:checked').value;
        localStorage.setItem('geooperate.display', JSON.stringify(DISPLAY)); applyDisplay(); $('#modal').classList.add('hidden');
      };
    });
  },
  help() {
    const step = (n, t, body) => `<div style="display:flex;gap:10px;margin:8px 0"><b style="flex:0 0 22px;height:22px;border-radius:11px;background:var(--accent);color:#fff;text-align:center;line-height:22px">${n}</b><div><b>${t}</b><div class="note" style="margin:2px 0 0">${body}</div></div></div>`;
    const c = (s) => `<code>${s}</code>`;
    modal('Getting started', `
      ${step(1, 'Look around', `Press ${c('Fast')} to run the shift. Click a truck, digger or dump to inspect it; left-drag rotates, right-drag pans, the wheel zooms. ${c('Report')}, ${c('Timeline')}, ${c('Cycle')} and ${c('Monitor')} explain the result.`)}
      ${step(2, 'Try the demos', `Pick <b>Demo Open Pit</b> or <b>Demo Underground</b> in the site list (top bar), or in a terminal ${c('geooperate demo open-pit')} / ${c('geooperate demo underground')}. Demo Underground is the stage after the open pit (decline from the pit floor). Both have a whole mining plan: open <b>Sequence</b>, pick a week, or run the whole plan. ${c('geooperate demo --inputs demo')} writes small examples with the files a site is made from (surface, survey, filled template).`)}
      ${step(3, 'Your open pit', `${c('geooperate template -o my_pit.xlsx')}, fill it in (the README sheet explains each sheet), then ${c('geooperate new-site --surface ground.asc --template my_pit.xlsx -o my_pit.json')}.`)}
      ${step(4, 'Your underground mine', `Same template with the level ${c('RL')} of each loading point, then add ${c('--underground as_built.dxf')} (the survey's as-built solid).`)}
      ${step(5, 'Your plan', `${c('geooperate import-sequence plan.csv --template my_pit.xlsx')} brings in a schedule from your planning package; <b>Sequence</b> then shows plan vs simulated and the week picker jumps to any week.`)}
      ${step(6, 'Every day', `<b>Today's fleet</b> (what is out), <b>What-if</b> (digger down, trucks, road closed, crusher down, wet roads, against the base case) and the <b>Shift brief</b> (one page, print to PDF). ${c('geooperate history')} keeps each day next to the actual.`)}
      ${step(7, 'Trust the numbers', `<b>Data status</b> shows what is actual, plan or assumed. ${c('geooperate actual-templates')} gives CSVs for actual tonnes and cycle times; ${c('calibrate')} and ${c('validate')} compare with them.`)}
      <p class="note">Guides in the package's docs folder: tutorial_open_pit, tutorial_underground, tutorial_actual_data, underground, import_sequence, config_schema.</p>`);
  },
  'data-status'() {
    const ds = cfg.dataStatus;
    if (!ds) { modal('Data status', '<p class="note">This site does not say what its inputs rest on. Sites built with <code>geooperate new-site</code> do; fill the template\'s Sources sheet to mark each input actual, plan or assumed.</p>'); return; }
    modal('Data status - what this result rests on', `${dataStatusHtml(false)}
      <div class="sec">Values filled by defaults (${ds.assumed.length}) - always assumed</div>
      <ul style="margin:4px 0 8px 18px;max-height:220px;overflow:auto">${ds.assumed.map((a) => `<li>${a}</li>`).join('')}</ul>
      <p class="note">${dsBadge('actual')} measured, surveyed or recorded &nbsp; ${dsBadge('plan')} from a plan or design &nbsp; ${dsBadge('assumed')} typical or guessed. Replace assumed inputs with actual ones (template Sources sheet) before using results for decisions.</p>
      <button class="btn" id="dsmd">Download as Markdown</button>`, () => {
      $('#dsmd').onclick = () => download(`${(cfg.project || 'site').replace(/[^\w-]+/g, '_')}_data_status.md`, dataStatusMarkdown(), 'text/markdown');
    });
  },
  'colormap-config'() {
    modal('Color map', `<p class="note">Choose what the truck colour shows. Speed, payload and fuel use a blue-to-red scale.</p>${['uniform', 'state', 'speed', 'payload', 'fuel', 'fleet'].map((m) => `<label style="display:block;margin:4px 0"><input type="radio" name="cm" value="${m}" style="width:auto" ${m === colorMode ? 'checked' : ''}> ${m}</label>`).join('')}<button class="btn" id="cmok">Apply</button>`, () => {
      $('#cmok').onclick = () => { colorMode = $('input[name=cm]:checked').value; $('#colormap').value = colorMode; renderLegend(); $('#modal').classList.add('hidden'); };
    });
  },
};

// ================================================================== ribbon / commands
// ================================================================== block model (like GeoMinePlan: dots or true-size blocks)
const blockLegend = document.createElement('div'); blockLegend.className = 'legend blocklegend'; blockLegend.style.display = 'none'; $('#stage').appendChild(blockLegend);
const blockLayer = site?.blocks ? createBlockLayer(scene, site.blocks, (x, y, z) => w3(x, y, z), blockLegend) : null;
function setBlocks(on) {
  if (!blockLayer) return;
  const v = blockLayer.toggle(on);
  for (const m of terrainMeshes()) { m.material.transparent = v; m.material.opacity = v ? 0.38 : 1; m.material.depthWrite = !v; m.material.needsUpdate = true; }
  $('#btnBlocks')?.classList.toggle('active', v);
}
function applyDisplay() {
  for (const m of terrainMeshes()) { terrainColors(m.geometry); m.geometry.attributes.color.needsUpdate = true; } MAT_T.needsUpdate = true;
  contourGroup.visible = DISPLAY.contours; buildRoads();
  renderer.shadowMap.enabled = DISPLAY.shadows; sun.castShadow = DISPLAY.shadows; MAT_T.needsUpdate = true;
}
function resetSim() {
  ffToken++; planWeek = null; if ($('#weekmsg')) $('#weekmsg').textContent = '';      // cancels a week jump still running
  net = buildNetwork(site); sim = new Simulation(cfg, net); afterNewSim();
}
function afterNewSim() {
  buildSites(); syncTruckMeshes(); for (const k of Object.keys(labels)) { labels[k].remove(); delete labels[k]; }
  running = true; populateRouteSelect(); fillWeekPicker(); lastLog = -1; dockTimer = 0;
}
// context for the daily-operations panels (ops.js)
const opsCtx = { $, fmt, modal, download, cfg: () => cfg, net: () => net, siteName: () => site?.name || 'Sample pit',
  setCfg: (c) => { cfg = c; saveLocalConfig(); resetSim(); }, close: () => $('#modal').classList.add('hidden') };
const commands = {
  whatif: () => openWhatIf(opsCtx),
  fleet: () => openFleetStatus(opsCtx),
  brief: () => openBrief(opsCtx),
  'toggle-inspector': () => { $('#rightpanel').classList.toggle('collapsed'); layoutPanels(); },
  'toggle-left': () => { $('#leftpanel').classList.toggle('collapsed'); layoutPanels(); },
  fullscreen: () => { document.body.classList.toggle('full'); },
  'toggle-minimap': () => { $('#minimapwrap').classList.toggle('big'); },
  'min-legend': () => { legendMin = !legendMin; localStorage.setItem('geooperate.legendMin', legendMin ? '1' : '0'); renderLegend(); },
  'min-minimap': () => { minimapMin = !minimapMin; localStorage.setItem('geooperate.minimapMin', minimapMin ? '1' : '0'); applyMinimapMin(); },
  'toggle-activity': () => { $('#dock').classList.toggle('collapsed'); $('#btnActivity').classList.toggle('active', !$('#dock').classList.contains('collapsed')); lastLog = -1; dockTimer = 0; },
  display: () => tools.display(),
  blocks: () => { if (!blockLayer) { modal('Block model', '<p class="note">This site has no block model. Site files can carry one (geooperate from-geomineplan adds the block model of the project).</p>'); return; } setBlocks(!blockLayer.visible); },
  'blocks-config': () => tools.blocksDialog(),
  fit: fitAll, 'zoom-in': () => { if (camMode === 'camera') followDist = Math.max(20, followDist * 0.7); else camera.position.lerp(controls.target, 0.3); },
  'zoom-out': () => { if (camMode === 'camera') followDist = Math.min(600, followDist * 1.4); else camera.position.sub(controls.target).multiplyScalar(1.4).add(controls.target); },
  'zoom-sel': () => zoomSelected(),
  'view-camera': () => {
    if (selected.kind !== 'truck') { const t = nearestTruckToView() || sim.trucks[0]; if (t) { selected = { kind: 'truck', id: t.id }; renderInspector(); } }
    setView('camera'); followSelected(0, true);
  }, 'view-top': () => setView('top'), 'view-north': () => setView('north'), 'view-east': () => setView('east'), 'view-iso': () => setView('iso'),
  'toggle-legend': () => { legendOn = !legendOn; $('#btnLegend span').textContent = legendOn ? 'Hide Legend' : 'Show Legend'; renderLegend(); },
  select: () => { camMode = 'free'; $$('[data-cmd^="view-"]').forEach((b) => b.classList.remove('active')); },
  play: () => { if (sim.done) return; running = !running; },
  stop: () => { running = false; sim.done = true; },
  reset: () => resetSim(),
  step: () => { running = false; for (let i = 0; i < 20; i++) sim.step(); },
  fast: () => { runSpeed = runSpeed >= 120 ? 4 : 120; $('#runspeed').value = runSpeed; $('#runspeedslider').value = runSpeed; running = true; },
  new: () => { cfg = baseConfig(); scenarios = []; saveLocalConfig(); resetSim(); },
  'open-site': () => pickSiteFile(),
  save: () => download('geooperate_project.json', JSON.stringify({ config: cfg, scenarios: scenarios.map((s) => ({ ...s })) }, null, 1), 'application/json'),
  open: () => { const i = document.createElement('input'); i.type = 'file'; i.accept = '.json'; i.onchange = async () => { const j = JSON.parse(await i.files[0].text()); cfg = j.config || j; scenarios = j.scenarios || []; saveLocalConfig(); resetSim(); }; i.click(); },
  undo: () => stepHistory(-1), redo: () => stepHistory(1),
  theme: () => { const r = document.documentElement; r.dataset.theme = r.dataset.theme === 'dark' ? 'light' : 'dark'; try { localStorage.setItem('geooperate.theme', r.dataset.theme); } catch { /* storage off */ } applySceneTheme(); buildContours(); },
  ...Object.fromEntries(Object.keys(tools).map((k) => [k, tools[k]])),
  ...designCommands(), ...routeCommands(),
};
document.addEventListener('click', (e) => { const b = e.target.closest('[data-cmd]'); if (b && commands[b.dataset.cmd]) commands[b.dataset.cmd](); });
applyMinimapMin();
$('#colormap').onchange = (e) => { colorMode = e.target.value; renderLegend(); };
$('#runspeed').oninput = (e) => { runSpeed = Math.max(1, +e.target.value || 1); $('#runspeedslider').value = runSpeed; };
$('#runspeedslider').oninput = (e) => { runSpeed = +e.target.value; $('#runspeed').value = runSpeed; };
$('#compass').onclick = () => setView('north');
$$('#maintabs button').forEach((b) => b.onclick = () => switchTab(b.dataset.tab));
function switchTab(tab) {
  $$('#maintabs button').forEach((x) => x.classList.toggle('active', x.dataset.tab === tab));
  $$('.ribbon').forEach((r) => r.classList.toggle('hidden', r.dataset.for !== tab));
  $('#routeview').classList.toggle('hidden', tab !== 'route'); $('#designview').classList.toggle('hidden', tab !== 'design');
  labelLayer.style.display = tab === 'simulate' ? '' : 'none';      // 3D labels only over the 3D view
  if (tab === 'route') routeCommands()['r-profile'](); if (tab === 'design') designCommands()['d-select']();
}
// command search
const cmdNames = { timeline: 'Timeline', sequence: 'Sequence plan', monitor: 'Monitor', report: 'Report', cycle: 'Cycle', sizer: 'Sizer', planner: 'Planner', scenarios: 'Scenarios', whatif: 'What-if', fleet: "Today's fleet", brief: 'Shift brief', calibrate: 'Calibrate', assign: 'Assign', config: 'Config', 'view-top': 'Top view', 'view-iso': 'Isometric view', reset: 'Reset simulation', fast: 'Fast forward', theme: 'Toggle theme', save: 'Save project', open: 'Open project', 'open-site': 'Open site' };
$('#cmdsearch').addEventListener('keydown', (e) => {
  if (e.key !== 'Enter') return;
  const q = e.target.value.toLowerCase(); const hit = Object.entries(cmdNames).find(([, n]) => n.toLowerCase().includes(q));
  if (hit) { commands[hit[0]](); e.target.value = ''; e.target.blur(); }
});
document.addEventListener('keydown', (e) => { if (e.ctrlKey && e.key.toLowerCase() === 'k') { e.preventDefault(); $('#cmdsearch').focus(); } if (e.key === 'Escape') { $('#modal').classList.add('hidden'); document.body.classList.remove('full'); }
  const typing = /INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName || '');
  if (!typing && !e.ctrlKey && e.key.toLowerCase() === 'f') commands.fullscreen();
  if (!typing && e.key === ' ') { e.preventDefault(); commands.play(); } });
const isPhone = () => innerWidth <= 720;
// phone: start with both side panels closed so the 3D view is visible (they open over the view)
if (isPhone()) { $('#leftpanel').classList.add('collapsed'); $('#rightpanel').classList.add('collapsed'); setTimeout(() => layoutPanels(), 0); }
function layoutPanels() {
  const L = !$('#leftpanel').classList.contains('collapsed'), R = !$('#rightpanel').classList.contains('collapsed');
  $('#main').style.gridTemplateColumns = `${L ? 232 : 0}px 1fr ${R ? 246 : 0}px`;
  $('#openLeft').classList.toggle('hidden', L); $('#openRight').classList.toggle('hidden', R);
  $('#btnInspector').classList.toggle('active', R);
}

// ================================================================== design tab
function designCommands() {
  const show = (html) => { $('#designview').innerHTML = html; };
  const roadTable = () => `<div class="sec">Roads</div><table class="tbl"><tr><th>Road</th><th>From</th><th>To</th><th>Length m</th><th>Avg grade %</th><th>Max grade %</th><th>Speed limit km/h</th></tr>
    ${Object.values(net.edges).map((e) => { const g = []; for (let i = 1; i < e.pts.length; i++) g.push((e.pts[i][2] - e.pts[i - 1][2]) / (Math.hypot(e.pts[i][0] - e.pts[i - 1][0], e.pts[i][1] - e.pts[i - 1][1]) || 1));
      return `<tr><td>${e.name}</td><td>${e.from}</td><td>${e.to}</td><td>${fmt(e.len)}</td><td>${fmt((e.pts.at(-1)[2] - e.pts[0][2]) / e.len * 100, 1)}</td><td>${fmt(Math.max(...g.map(Math.abs)) * 100, 1)}</td><td><input data-lim="${e.id}" type="number" value="${e.limit}"></td></tr>`; }).join('')}</table><button class="btn" id="limok">Apply speed limits</button>`;
  const wireLim = () => $('#limok') && ($('#limok').onclick = () => { $$('[data-lim]').forEach((i) => net.edges[i.dataset.lim].limit = +i.value); const keep = net; sim = new Simulation(cfg, keep); syncTruckMeshes(); });
  return {
    'd-select': () => { show(`<h3>Design · ${cfg.project}</h3><p class="note">Network summary. Use the ribbon tools to edit roads, sites, traffic rules and imports.</p>${roadTable()}
      <div class="sec">Sites</div><table class="tbl"><tr><th>Site</th><th>Type</th><th>E</th><th>N</th><th>Z</th></tr>${Object.values(net.nodes).map((n) => `<tr><td>${n.name || n.id}</td><td>${n.kind}</td><td>${fmt(n.p[0] + ORIGIN[0], 1)}</td><td>${fmt(n.p[1] + ORIGIN[1], 1)}</td><td>${fmt(n.p[2], 1)}</td></tr>`).join('')}</table>`); wireLim(); },
    'd-road': () => show(`<h3>Draw road</h3><p class="note">Import a road centre line as CSV (columns <code>road,seq,x,y,z</code> in the project grid). The road is drawn in 3D and can be analysed in Route Analyzer.</p><input type="file" id="roadcsv" accept=".csv"> <span id="roadmsg" class="note"></span>`) || setTimeout(wireRoadImport, 0),
    'd-node': () => commands['d-select'](), 'd-delete': () => commands['d-select'](),
    'd-loader': () => { show(`<h3>Diggers</h3><table class="tbl"><tr><th>Digger</th><th>Face</th><th>Material</th><th>Bucket m³</th><th>Fill</th><th>Pass s</th></tr>${Object.entries(cfg.loaders).map(([id, l]) => `<tr><td>${id}</td><td>${l.face}</td><td><select data-lmat="${id}">${Object.keys(cfg.materials).map((m) => `<option ${m === l.material ? 'selected' : ''}>${m}</option>`).join('')}</select></td><td>${l.bucketM3}</td><td>${l.fill}</td><td>${l.passS}</td></tr>`).join('')}</table><button class="btn" id="lok">Apply and restart</button>`);
      $('#lok').onclick = () => { $$('[data-lmat]').forEach((s) => cfg.loaders[s.dataset.lmat].material = s.value); saveLocalConfig(); resetSim(); }; },
    'd-dump': () => show(`<h3>Dumps</h3><table class="tbl"><tr><th>Dump</th><th>Spots</th><th>E</th><th>N</th><th>Z</th></tr>${Object.entries(cfg.dumps).map(([id, d]) => `<tr><td>${d.name}</td><td>${d.spots}</td><td>${fmt(net.nodes[id].p[0] + ORIGIN[0], 1)}</td><td>${fmt(net.nodes[id].p[1] + ORIGIN[1], 1)}</td><td>${fmt(net.nodes[id].p[2], 1)}</td></tr>`).join('')}</table><p class="note">Change tipping spots in Config.</p>`),
    'd-park': () => show('<h3>Park-up area</h3><p class="note">Parking is used for shift change and breakdowns. Planned for the next version.</p>'),
    'd-fuelbay': () => { show(`<h3>Workshop & fuel bay</h3><p class="note">After a dump, a truck whose tank is below the limit drives to the workshop, refuels and returns to its digger.</p>
      ${row('Workshop node', cfg.workshop ? (net.nodes[cfg.workshop]?.name || cfg.workshop) : 'none')}
      ${row('Refuel below %', `<input data-rf="belowPct" type="number" value="${cfg.refuel?.belowPct ?? 25}">`)}${row('Refuel minutes', `<input data-rf="minutes" type="number" value="${cfg.refuel?.minutes ?? 15}">`)}
      <button class="btn" id="rfok">Apply and restart</button>`);
      $('#rfok').onclick = () => { cfg.refuel ??= {}; $$('[data-rf]').forEach((i) => cfg.refuel[i.dataset.rf] = +i.value); saveLocalConfig(); resetSim(); }; },
    'd-rules': () => { show(`<h3>Speed zones</h3>${roadTable()}`); wireLim(); },
    'd-stops': () => { show(`<h3>Intersections</h3><table class="tbl"><tr><th>Junction</th><th>Stop sign</th><th>Clearance m</th></tr>${net.junctions.map((j) => `<tr><td>${net.nodes[j].name}</td><td><input type="checkbox" data-stop="${j}" style="width:auto" ${net.nodes[j].stop ? 'checked' : ''}></td><td>${cfg.roads.junctionClearM}</td></tr>`).join('')}</table><button class="btn" id="stok">Apply</button>`);
      $('#stok').onclick = () => { $$('[data-stop]').forEach((c) => net.nodes[c.dataset.stop].stop = c.checked); buildSites(); }; },
    'd-surface': () => show(`<h3>Surface</h3><p class="note">${TERR.grid ? `Site surface: ${fmt(TERR.grid.cell, 1)} m grid${TERR.detail ? `, with a ${fmt(TERR.detail.cell, 1)} m detail grid over the pits` : ''}.` : 'The sample pit surface is generated.'}
      A site surface is built by the Python package: <code>geooperate new-site</code> (survey or DTM as ASC, XYZ, DXF, OBJ, TSurf or GeoTIFF) or <code>geooperate from-geomineplan</code>.</p>`),
    'd-roads': () => commands['d-road'](),
    'd-fleet': () => show(`<h3>Fleet</h3><table class="tbl"><tr><th>Truck</th><th>Fleet</th><th>Class</th><th>Route</th></tr>${cfg.fleet.map((f) => `<tr><td>${f.id}</td><td>${f.fleet}</td><td>${f.cls}</td><td>${f.route}</td></tr>`).join('')}</table><p class="note">Change the number of trucks per route in Scenarios, or move trucks with Assign.</p>`),
  };
}
function wireRoadImport() {
  const inp = $('#roadcsv'); if (!inp) return;
  inp.onchange = async () => {
    const rows = (await inp.files[0].text()).trim().split(/\r?\n/).slice(1).map((l) => l.split(','));
    const byRoad = {}; for (const [road, seq, x, y, z] of rows) (byRoad[road] ??= []).push([+seq, +x - ORIGIN[0], +y - ORIGIN[1], +z]);
    for (const [name, pts] of Object.entries(byRoad)) { pts.sort((a, b) => a[0] - b[0]); extraRoutes.push({ name, pts: pts.map((p) => p.slice(1)) }); }
    buildRoads(); populateRouteSelect(); $('#roadmsg').textContent = `Imported ${Object.keys(byRoad).length} road(s).`;
  };
}

// ================================================================== route analyzer
function routeLegs() {
  const legs = {};
  for (const [rn, r] of Object.entries(cfg.routes)) {
    const ln = loaderNodeId(r.loader);                       // the digger's current node, not its name
    const lo = legBetween(net, ln, r.dump), em = legBetween(net, r.dump, ln);
    if (lo) legs[`${rn} - loaded`] = { leg: lo, loaded: true };
    if (em) legs[`${rn} - empty return`] = { leg: em, loaded: false };
  }
  for (const r of extraRoutes) { const p = r.pts; const s = [0]; for (let i = 1; i < p.length; i++) s.push(s[i - 1] + Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1], p[i][2] - p[i - 1][2]));
    const grade = p.slice(0, -1).map((a, i) => (p[i + 1][2] - a[2]) / (Math.hypot(p[i + 1][0] - a[0], p[i + 1][1] - a[1]) || 1));
    legs[`${r.name} (imported)`] = { leg: { pts: p, s, len: s.at(-1), grade, limit: p.map(() => 40) }, loaded: true }; }
  return legs;
}
function populateRouteSelect() {
  $('#routeSelect').innerHTML = Object.keys(routeLegs()).map((n) => `<option>${n}</option>`).join('');
  $('#routeTruck').innerHTML = Object.keys(cfg.truckClasses).map((n) => `<option>${n}</option>`).join('');
}
populateRouteSelect();
function analyseRoute() {
  const sel = routeLegs()[$('#routeSelect').value] || Object.values(routeLegs())[0], cls = cfg.truckClasses[$('#routeTruck').value || Object.keys(cfg.truckClasses)[0]];
  if (!sel) return null;
  const tr = travel(sel.leg, cls, sel.loaded, cfg);
  return { seg: tr.seg, len: sel.leg.len, rise: sel.leg.pts.at(-1)[2] - sel.leg.pts[0][2], time: tr.time, fuel: tr.fuel, name: $('#routeSelect').value };
}
function routeCommands() {
  return {
    'r-profile': () => {
      const r = analyseRoute();
      if (!r) { $('#routeview').innerHTML = '<p class=\"note\">No route with a road between its digger and dump - check the site in Design.</p>'; return; }
      $('#routeview').innerHTML = `<h3>${r.name}</h3><div class="kpis" style="grid-template-columns:repeat(5,1fr)">${kpi(`${fmt(r.len)} m`, 'length')}${kpi(`${fmt(r.rise, 1)} m`, 'rise')}${kpi(`${fmt(r.rise / r.len * 100, 1)} %`, 'average grade')}${kpi(`${fmt(r.time / 60, 2)} min`, 'travel time')}${kpi(`${fmt(r.fuel, 1)} L`, 'fuel per trip')}</div>
        <div class="sec">Elevation profile (m)</div><canvas id="rp1" style="width:100%;height:170px"></canvas>
        <div class="sec">Speed on grade (km/h)</div><canvas id="rp2" style="width:100%;height:150px"></canvas>
        <div class="sec">Grade (%)</div><canvas id="rp3" style="width:100%;height:120px"></canvas>`;
      const xy = (f) => r.seg.map((p) => [p.s, f(p)]), km = { xDiv: 1000, xLabel: 'km' };
      chart('#rp1', xy((p) => p.z), { color: '#78716c', fill: false, yAuto: true, ...km });
      chart('#rp2', xy((p) => p.v), { color: '#0e7490', ...km });
      chart('#rp3', xy((p) => Math.abs(p.g * 100)), { color: '#d97706', ...km });
    },
    'r-segments': () => {
      const r = analyseRoute(), rows = []; let next = 0;
      if (!r) { $('#routeview').innerHTML = '<p class=\"note\">No route with a road between its digger and dump - check the site in Design.</p>'; return; }
      for (const p of r.seg) if (p.s >= next) { rows.push(p); next += 100; }
      $('#routeview').innerHTML = `<h3>${r.name} - segments every 100 m</h3><table class="tbl"><tr><th>Distance m</th><th>Elevation m</th><th>Grade %</th><th>Speed km/h</th><th>Cumulative time min</th></tr>${rows.map((p) => `<tr><td>${fmt(p.s)}</td><td>${fmt(p.z, 1)}</td><td>${fmt(p.g * 100, 1)}</td><td>${fmt(p.v, 1)}</td><td>${fmt(p.t / 60, 2)}</td></tr>`).join('')}</table>`;
    },
    'r-export': () => { const r = analyseRoute(); download('geooperate_route.csv', csv([['distance_m', 'elevation_m', 'grade_pct', 'speed_kmh', 'time_s'], ...r.seg.map((p) => [p.s.toFixed(1), p.z.toFixed(2), (p.g * 100).toFixed(2), p.v.toFixed(1), p.t.toFixed(1)])])); },
  };
}
$('#routeSelect').onchange = () => routeCommands()['r-profile'](); $('#routeTruck').onchange = () => routeCommands()['r-profile']();

// ================================================================== start
pushHistory(); renderLegend(); renderInspector(); icons();
document.addEventListener('keydown', (e) => {
  if (e.key === 'F1') { e.preventDefault(); tools.help(); return; }
  if (!(e.ctrlKey || e.metaKey) || /INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName || '')) return;
  if (e.key === 'z') { e.preventDefault(); stepHistory(-1); } else if (e.key === 'y') { e.preventDefault(); stepHistory(1); }
}); $('#colormap').value = colorMode; $('#projname').textContent = cfg.project; if (!DISPLAY.shadows) applyDisplay();
$('#weekpick').onchange = (e) => jumpToWeek(e.target.value === '' ? null : +e.target.value); fillWeekPicker();
requestAnimationFrame(frame);
window.geooperate = { three: { renderer, scene, camera, contourGroup, roadGroup, sun, terrainMeshes, terrainGroup }, blocks: () => blockLayer, get sim() { return sim; }, get net() { return net; }, site: () => site, cfg: () => cfg, runHeadless, jumpToWeek, planWeek: () => planWeek, renderOnce: () => renderer.render(scene, camera) };
