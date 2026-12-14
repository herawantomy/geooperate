// GeoOperate haulage engine: terrain, road network, fleet and a fixed-step load-haul-dump simulation.
// Pure logic (no DOM, no three.js) so the live view and background scenario runs share one engine.
// A "site" (JSON) can replace the built-in sample: terrain grid, road network (nodes + edges) and configuration.

export const E0 = 5000, N0 = 8000, Z_RIM = 300, Z_FLOOR = 180;
const PIT_R_FLOOR = 80, PIT_R_RIM = 400, BENCH = 15, G = 9.81;

// ------------------------------------------------------------------ defaults (editable in Config)
export function defaultConfig() {
  return {
    project: 'Sample Pit A',
    durationH: 12, warmupH: 0.5, startClock: 6 * 3600, dt: 0.5, seed: 7,
    truckClasses: {
      'HT-90': { payloadT: 91, emptyT: 72, powerKW: 900, eff: 0.82, vmaxEmpty: 55, vmaxLoaded: 45,
        vDownLoaded: 28, vDownEmpty: 40, accel: 0.45, decel: 1.0, tankL: 1300, idleLph: 18, lphPerKW: 0.22,
        spotLoadS: 40, spotDumpS: 30, dumpS: 45 },
    },
    loaders: {
      EX01: { name: 'EX01', face: 'North Face', material: 'Ore', bucketM3: 15, fill: 0.9, passS: 32, lphWorking: 150, lphIdle: 40 },
      EX02: { name: 'EX02', face: 'South Face', material: 'Waste', bucketM3: 15, fill: 0.9, passS: 30, lphWorking: 150, lphIdle: 40 },
    },
    dumps: {
      ROM: { name: 'ROM Crusher', spots: 1, kind: 'crusher' },
      EDUMP: { name: 'East Dump', spots: 2 },
    },
    workshop: 'WS',
    materials: { Ore: { density: 2.7, color: '#c2410c' }, Waste: { density: 2.4, color: '#78716c' } },
    routes: {
      'Ore to Crusher': { loader: 'EX01', dump: 'ROM' },
      'OB to East Dump': { loader: 'EX02', dump: 'EDUMP' },
    },
    fleet: [
      ['DT201', 'Fleet A', 'Ore to Crusher'], ['DT202', 'Fleet A', 'Ore to Crusher'], ['DT203', 'Fleet A', 'Ore to Crusher'],
      ['DT204', 'Fleet B', 'OB to East Dump'], ['DT205', 'Fleet B', 'OB to East Dump'], ['DT206', 'Fleet B', 'OB to East Dump'],
      ['DT207', 'Fleet B', 'OB to East Dump'], ['DT208', 'Fleet A', 'Ore to Crusher'], ['DT209', 'Fleet B', 'OB to East Dump'],
      ['DT210', 'Fleet B', 'OB to East Dump'], ['DT211', 'Fleet A', 'Ore to Crusher'], ['DT212', 'Fleet B', 'OB to East Dump'],
    ].map(([id, fleet, route]) => ({ id, fleet, route, cls: 'HT-90' })),
    roads: { rollingResistPct: 2.5, followGapM: 35, junctionClearM: 22, trolleyOnRamp: false, trolleyKW: 1800 },
    refuel: { belowPct: 25, minutes: 15, startMinPct: 15 },
    costs: { dieselPerL: 1.1, electricityPerKWh: 0.12, truckPerH: 95, loaderPerH: 220, currency: 'USD' },
    calib: { speedFactor: 1.0 },
  };
}

// ------------------------------------------------------------------ deterministic random
export function rng(seed) {
  let s = seed >>> 0;
  return () => { s = (s + 0x6D2B79F5) >>> 0; let t = s; t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

// ------------------------------------------------------------------ sample terrain: pit, spiral ramp, raised dump
const RAMP_TURNS = 1.25, RAMP_A0 = -Math.PI / 2;
const RAMP_A_END = RAMP_TURNS * 2 * Math.PI, RAMP_R0 = PIT_R_FLOOR + 5, RAMP_K = (PIT_R_RIM - RAMP_R0) / RAMP_A_END;
function rampR(a) { return RAMP_R0 + RAMP_K * a; }
function rampArc(a) { return RAMP_R0 * a + RAMP_K * a * a / 2; }        // height grows with arc length: one grade
function rampZ(a) { return Z_FLOOR + (Z_RIM - Z_FLOOR) * rampArc(a) / rampArc(RAMP_A_END); }

// East Dump: flat-topped landform with a road spiralling up its side
export const DUMP = { cx: 860, cy: -360, rTop: 95, rBase: 175, h: 32, grade: 0.085, a0: Math.PI * 0.62 };
const DUMP_TURN = 0.95 * Math.PI;                                        // the road climbs through ~170 degrees
function dumpRoadR(u) { return DUMP.rBase - 6 - (DUMP.rBase - DUMP.rTop - 2) * u; }          // u 0 (toe) .. 1 (top)
function natural(x, y) { return Z_RIM + 4 * Math.sin(x / 180) + 3 * Math.cos(y / 140) + 2 * Math.sin((x + y) / 90); }
function dumpZ(x, y, ground) {
  const r = Math.hypot(x - DUMP.cx, y - DUMP.cy);
  if (r >= DUMP.rBase) return ground;
  const top = Z_RIM + DUMP.h;
  let z = r <= DUMP.rTop ? top : top - (top - ground) * (r - DUMP.rTop) / (DUMP.rBase - DUMP.rTop);
  z = Math.max(ground, ground + 10 * Math.round((z - ground) / 10) * 0.25 + (z - ground) * 0.75);   // hint of lifts
  // carve the road: nearest point of the spiral at this angle
  const ang = Math.atan2(y - DUMP.cy, x - DUMP.cx);
  for (let k = -1; k <= 1; k++) {
    const a = ang - DUMP.a0 + 2 * Math.PI * k;
    if (a < 0 || a > DUMP_TURN) continue;
    const u = a / DUMP_TURN, rr = dumpRoadR(u);
    if (Math.abs(r - rr) < 9) return dumpRoadZ(u);
  }
  return z;
}
let DUMP_LEN = 0;
function dumpRoadZ(u) { return Z_RIM + 1 + (DUMP.h - 1) * u; }
export function dumpRoadPoints(step = 6) {
  const pts = [];
  // length of the spiral (approx.), so the grade is known
  let len = 0, prev = null;
  for (let i = 0; i <= 200; i++) { const u = i / 200, a = DUMP.a0 + u * DUMP_TURN, rr = dumpRoadR(u);
    const p = [DUMP.cx + rr * Math.cos(a), DUMP.cy + rr * Math.sin(a)]; if (prev) len += Math.hypot(p[0] - prev[0], p[1] - prev[1]); prev = p; }
  DUMP_LEN = len;
  const n = Math.ceil(len / step);
  for (let i = 0; i <= n; i++) { const u = i / n, a = DUMP.a0 + u * DUMP_TURN, rr = dumpRoadR(u);
    pts.push([DUMP.cx + rr * Math.cos(a), DUMP.cy + rr * Math.sin(a), dumpRoadZ(u)]); }
  return pts;
}

export function terrainZ(x, y) {           // x, y local (m) from pit centre
  const r = Math.hypot(x, y);
  const outside = dumpZ(x, y, natural(x, y));
  if (r >= PIT_R_RIM) return outside;
  if (r <= PIT_R_FLOOR) return Z_FLOOR;
  const t = (r - PIT_R_FLOOR) / (PIT_R_RIM - PIT_R_FLOOR);
  let z = Z_FLOOR + t * (Z_RIM - Z_FLOOR);
  z = Z_FLOOR + BENCH * Math.round((z - Z_FLOOR) / BENCH);          // benches
  const ang = Math.atan2(y, x);
  for (let k = -1; k <= 2; k++) {
    const a = ang - RAMP_A0 + 2 * Math.PI * k;
    if (a < 0 || a > RAMP_TURNS * 2 * Math.PI) continue;
    if (Math.abs(r - rampR(a)) < 16) return rampZ(a);
  }
  return Math.min(z, outside);
}

// ------------------------------------------------------------------ site terrain (grid from a site file)
function decodeGrid(t) {
  const bin = atob(t.data), z = new Float32Array(bin.length / 2), road = t.roadBit ? new Uint8Array(z.length) : null;
  const mask = t.roadBit ? 0x7fff : 0xffff;
  for (let i = 0; i < z.length; i++) {
    const v = bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8);
    z[i] = t.zmin + (v & mask) * t.scale;
    if (road) road[i] = v >> 15;                       // bit 15 = road running surface
  }
  return { x0: t.x0, y0: t.y0, cell: t.cell, nx: t.nx, ny: t.ny, z, road };
}
function sampler(g) {
  return (x, y) => {
    const fi = Math.max(0, Math.min(g.nx - 1.001, (x - g.x0) / g.cell)), fj = Math.max(0, Math.min(g.ny - 1.001, (y - g.y0) / g.cell));
    const i = Math.floor(fi), j = Math.floor(fj), a = fi - i, b = fj - j, k = j * g.nx + i, z = g.z;
    return (z[k] * (1 - a) + z[k + 1] * a) * (1 - b) + (z[k + g.nx] * (1 - a) + z[k + g.nx + 1] * a) * b;
  };
}
// site terrain: a coarse grid over the whole site and an optional fine "detail" grid (e.g. 1 m over the pits)
export function siteTerrain(site) {
  if (!site?.terrain) return { fn: terrainZ, grid: null, detail: null };
  const grid = decodeGrid(site.terrain), detail = site.detail ? decodeGrid(site.detail) : null;
  const fc = sampler(grid), fd = detail ? sampler(detail) : null;
  const inD = (x, y) => detail && x >= detail.x0 && y >= detail.y0 && x <= detail.x0 + (detail.nx - 1) * detail.cell && y <= detail.y0 + (detail.ny - 1) * detail.cell;
  return { fn: (x, y) => (inD(x, y) ? fd(x, y) : fc(x, y)), grid, detail };
}

// ------------------------------------------------------------------ road network
function poly(points) {                    // points [[x,y,z],...] -> polyline with cumulative distance
  const s = [0];
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]];
    s.push(s[i - 1] + Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]));
  }
  return { pts: points, s, len: s[s.length - 1] };
}
function line(a, b, step = 8, zfun = null) {
  const n = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / step)), out = [];
  for (let i = 0; i <= n; i++) {
    const t = i / n, x = a[0] + (b[0] - a[0]) * t, y = a[1] + (b[1] - a[1]) * t;
    out.push([x, y, zfun ? zfun(x, y, t) : a[2] + (b[2] - a[2]) * t]);
  }
  return out;
}

export function buildNetwork(site = null) {
  if (site?.network) {
    const nodes = structuredClone(site.network.nodes), edges = {};
    for (const [id, e] of Object.entries(site.network.edges)) edges[id] = { ...e, id, ...poly(e.pts) };
    return finishNet({ nodes, edges, junctions: site.network.junctions || [], origin: site.origin || [0, 0], name: site.name });
  }
  const aEnd = RAMP_A_END;
  const rb = [rampR(0) * Math.cos(RAMP_A0), rampR(0) * Math.sin(RAMP_A0), Z_FLOOR];
  const ramp = [];
  for (let a = 0; a <= aEnd + 1e-9; a += aEnd / 260) ramp.push([rampR(a) * Math.cos(a + RAMP_A0), rampR(a) * Math.sin(a + RAMP_A0), rampZ(a)]);
  const rt = ramp[ramp.length - 1];
  const g = (x, y) => natural(x, y) + 0.3;
  const J = [rt[0] + 170, rt[1] - 10, g(rt[0] + 170, rt[1] - 10)];                 // four-way junction (X)
  const ex01 = [40, 35, Z_FLOOR], ex02 = [-45, -20, Z_FLOOR];
  const dr = dumpRoadPoints();
  const dbase = dr[0], dtip = dr[dr.length - 1];
  const rom = [J[0] + 260, J[1] + 330, g(J[0] + 260, J[1] + 330)];
  const ws = [J[0] - 150, J[1] - 330, g(J[0] - 150, J[1] - 330)];
  // the J1 -> dump toe road bends so it meets the spiral toe tangentially
  const mid = [(J[0] + dbase[0]) / 2 + 40, (J[1] + dbase[1]) / 2 + 30];
  const toDump = [...line(J, [...mid, g(...mid)], 10, (x, y) => g(x, y)), ...line([...mid, g(...mid)], dbase, 10, (x, y, t) => g(x, y) * (1 - t) + dbase[2] * t).slice(1)];
  const edges = {
    e_ex01: { name: 'EX01 access', ...poly(line(ex01, rb)), limit: 25, from: 'EX01', to: 'RB' },
    e_ex02: { name: 'EX02 access', ...poly(line(ex02, rb)), limit: 25, from: 'EX02', to: 'RB' },
    e_ramp: { name: 'Main ramp', ...poly(ramp), limit: 40, from: 'RB', to: 'RT', ramp: true },
    e_exit: { name: 'Pit exit', ...poly(line(rt, J, 8, (x, y, t) => rt[2] * (1 - t) + J[2] * t)), limit: 40, from: 'RT', to: 'J1' },
    e_rom: { name: 'Crusher road', ...poly(line(J, rom, 10, g)), limit: 50, from: 'J1', to: 'ROM' },
    e_ws: { name: 'Workshop road', ...poly(line(J, ws, 10, g)), limit: 30, from: 'J1', to: 'WS' },
    e_dump: { name: 'East Dump road', ...poly(toDump), limit: 50, from: 'J1', to: 'DB' },
    e_dramp: { name: 'East Dump ramp', ...poly(dr), limit: 30, from: 'DB', to: 'EDUMP', ramp: true },
  };
  for (const [id, e] of Object.entries(edges)) e.id = id;
  const nodes = {
    EX01: { id: 'EX01', p: ex01, kind: 'loader' }, EX02: { id: 'EX02', p: ex02, kind: 'loader' },
    RB: { id: 'RB', p: rb, kind: 'node', name: 'Ramp bottom' }, RT: { id: 'RT', p: rt, kind: 'node', name: 'Ramp top' },
    J1: { id: 'J1', p: J, kind: 'junction', name: 'Junction J1', stop: true },
    ROM: { id: 'ROM', p: rom, kind: 'dump', name: 'ROM Crusher' }, WS: { id: 'WS', p: ws, kind: 'workshop', name: 'Workshop & Fuel' },
    DB: { id: 'DB', p: dbase, kind: 'node', name: 'Dump ramp toe' }, EDUMP: { id: 'EDUMP', p: dtip, kind: 'dump', name: 'East Dump' },
  };
  return finishNet({ nodes, edges, junctions: ['J1'], origin: [E0, N0], name: 'Sample Pit A' });
}
function finishNet(net) {
  net.adj = {};
  for (const e of Object.values(net.edges)) {
    (net.adj[e.from] ??= []).push({ edge: e.id, to: e.to, rev: false, len: e.len });
    (net.adj[e.to] ??= []).push({ edge: e.id, to: e.from, rev: true, len: e.len });
  }
  net.pathCache = {};
  return net;
}

// shortest path through the road graph (Dijkstra on edge length) -> [{edge, rev}]
export function findPath(net, from, to) {
  const key = `${from}>${to}`;
  if (net.pathCache[key] !== undefined) return net.pathCache[key];
  const dist = { [from]: 0 }, prev = {}, done = new Set(), queue = [from];
  while (queue.length) {
    queue.sort((a, b) => dist[a] - dist[b]);
    const u = queue.shift();
    if (done.has(u)) continue; done.add(u);
    if (u === to) break;
    for (const st of net.adj[u] || []) {
      if (net.closed?.has(st.edge)) continue;                        // road closed (what-if)
      const d = dist[u] + st.len;
      if (dist[st.to] === undefined || d < dist[st.to]) { dist[st.to] = d; prev[st.to] = { node: u, step: st }; queue.push(st.to); }
    }
  }
  if (dist[to] === undefined) return (net.pathCache[key] = null);
  const steps = [];
  for (let n = to; n !== from; n = prev[n].node) steps.unshift({ edge: prev[n].step.edge, rev: prev[n].step.rev });
  return (net.pathCache[key] = steps);
}

// leg = sequence of (edge, direction) flattened into one polyline with edge bookkeeping
export function buildLeg(net, steps) {
  const pts = [], segEdge = [], segDir = [], segEdgeS = [];
  for (const { edge: eid, rev } of steps) {
    const e = net.edges[eid];
    const p = rev ? [...e.pts].reverse() : e.pts;
    const start = pts.length ? 1 : 0;
    for (let i = start; i < p.length; i++) {
      pts.push(p[i]);
      const k = rev ? p.length - 1 - i : i;
      segEdge.push(eid); segDir.push(rev ? -1 : 1); segEdgeS.push(e.s[k]);
    }
  }
  const L = poly(pts);
  const grade = [];                         // grade of segment i -> i+1 (rise / run)
  for (let i = 0; i < pts.length - 1; i++) {
    const run = Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) || 1e-6;
    grade.push((pts[i + 1][2] - pts[i][2]) / run);
  }
  const limit = segEdge.map((eid) => net.edges[eid].limit || 40);
  return { ...L, segEdge, segDir, segEdgeS, grade, limit, edges: steps.map((s) => s.edge) };
}
export function legBetween(net, from, to) {
  const steps = findPath(net, from, to);
  return steps && steps.length ? buildLeg(net, steps) : null;
}

export function pointAt(leg, s) {
  s = Math.max(0, Math.min(leg.len, s));
  let lo = 0, hi = leg.s.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (leg.s[m] <= s) lo = m; else hi = m; }
  const t = (s - leg.s[lo]) / ((leg.s[hi] - leg.s[lo]) || 1);
  const a = leg.pts[lo], b = leg.pts[hi];
  return { x: a[0] + (b[0] - a[0]) * t, y: a[1] + (b[1] - a[1]) * t, z: a[2] + (b[2] - a[2]) * t,
    i: lo, heading: Math.atan2(b[1] - a[1], b[0] - a[0]), grade: leg.grade[Math.min(lo, leg.grade.length - 1)],
    edge: leg.segEdge[lo], dir: leg.segDir[lo], limit: leg.limit[lo] };
}

// speed on grade: rimpull-limited uphill, retarder-limited downhill (km/h)
export function speedOnGrade(cls, grade, loaded, rrPct, factor = 1) {
  // manufacturer curve when given: speed by effective grade (grade + rolling resistance), linear between points
  const tbl = cls.speedTable?.[loaded ? 'loaded' : 'empty'];
  if (tbl?.length) {
    const eg = (grade + rrPct / 100) * 100, pts = [...tbl].sort((a, b) => a[0] - b[0]);
    let v = pts[0][1];
    if (eg >= pts[pts.length - 1][0]) v = pts[pts.length - 1][1];
    else for (let i = 0; i < pts.length - 1; i++) if (eg >= pts[i][0] && eg <= pts[i + 1][0]) { const u = (eg - pts[i][0]) / ((pts[i + 1][0] - pts[i][0]) || 1); v = pts[i][1] + (pts[i + 1][1] - pts[i][1]) * u; break; }
    return Math.min(v, loaded ? cls.vmaxLoaded ?? v : cls.vmaxEmpty ?? v) * factor;
  }
  const m = (cls.emptyT + (loaded ? cls.payloadT : 0)) * 1000;
  const resist = grade + rrPct / 100;
  let v;
  if (resist > 0.005) v = (cls.powerKW * 1000 * cls.eff) / (m * G * resist) * 3.6;
  else v = loaded ? cls.vmaxLoaded : cls.vmaxEmpty;
  if (grade < -0.03) v = Math.min(v, loaded ? cls.vDownLoaded : cls.vDownEmpty);
  return Math.min(v, loaded ? cls.vmaxLoaded : cls.vmaxEmpty) * factor;
}
export function powerKW(cls, grade, loaded, rrPct, vKmh) {
  const m = (cls.emptyT + (loaded ? cls.payloadT : 0)) * 1000;
  const p = m * G * (grade + rrPct / 100) * (vKmh / 3.6) / cls.eff / 1000;
  return Math.max(0, Math.min(cls.powerKW, p));
}
// a material is waste when it says so (materials.<name>.waste) or, failing that, when its name reads like waste
export function isWasteMaterial(cfg, m) { return cfg.materials?.[m]?.waste ?? /waste|^ob$|overburden/i.test(m || ''); }
export function passTonnes(loader, materials) {
  const m = materials[loader.material];
  return loader.bucketM3 * loader.fill * m.density / (m.swell || 1);
}

export const STATES = ['Travel Empty', 'Queue Load', 'Spotting', 'Loading', 'Travel Loaded', 'Queue Dump',
  'Spotting Dump', 'Dumping', 'Blocked', 'Refuelling', 'Standby', 'Down'];
export const STATE_COLORS = { 'Travel Empty': '#38bdf8', 'Queue Load': '#f59e0b', 'Spotting': '#a78bfa',
  'Loading': '#16a34a', 'Travel Loaded': '#0e7490', 'Queue Dump': '#f97316', 'Spotting Dump': '#c084fc',
  'Dumping': '#eab308', 'Blocked': '#dc2626', 'Refuelling': '#64748b', 'Standby': '#94a3b8', 'Down': '#7f1d1d' };
// four-way status used by the default colour map
export const STATUS_COLORS = { empty: '#2dd4bf', loaded: '#f59e0b', blocked: '#ef4444', idle: '#94a3b8' };
export function truckStatus(t) {
  if (t.state === 'Blocked') return 'blocked';
  if (t.state === 'Travel Empty') return 'empty';
  if (t.state === 'Travel Loaded') return 'loaded';
  return 'idle';
}

// ------------------------------------------------------------------ simulation
// time of day "HH:MM" (or seconds) -> seconds after midnight
export const clockS = (v) => { if (typeof v === 'number') return v; const [h, m] = String(v).split(':').map(Number); return ((h || 0) * 60 + (m || 0)) * 60; };
const TRAVEL = new Set(['Travel Empty', 'Travel Loaded', 'Blocked']);

export class Simulation {
  constructor(config, net = buildNetwork()) {
    this.cfg = config; this.net = net; this.rand = rng(config.seed);
    // closed roads (what-if): the shared network remembers which roads are closed, routes are found again on change
    const closed = [...new Set(config.closedEdges || [])].sort().join('|');
    if ((net.closedKey || '') !== closed) { net.closed = new Set(closed ? closed.split('|') : []); net.closedKey = closed; net.pathCache = {}; }
    this.t = 0; this.end = config.durationH * 3600; this.warm = config.warmupH * 3600; this.done = false;
    this.var = config.variability || null;
    this.routes = structuredClone(config.routes);                 // may grow (sequence / dynamic dispatch)
    this.legCache = {}; this.missing = [];
    this.loaders = {}; this.dumps = {};
    for (const [id, l] of Object.entries(config.loaders)) {
      this.loaders[id] = { id, ...l, node: l.node || id, queue: [], serving: null, busyS: 0, idleS: 0, downS: 0, standbyS: 0, fuelL: 0,
        loads: 0, tons: 0, bcm: 0, waitS: 0, downUntil: 0, opS: 0, nextFailS: this.failAfter(l), tramUntil: 0, block: null, finished: false };
    }
    for (const [id, d] of Object.entries(config.dumps)) this.dumps[id] = { id, ...d, queue: [], active: [], loads: 0, tons: 0, bcm: 0, binFreeAt: 0, waitBinS: 0, closedUntil: 0, closedS: 0 };
    // today's fleet status: loaders that are not available stay down the whole run
    const un = config.unavailable || {};
    for (const id of un.loaders || []) if (this.loaders[id]) this.loaders[id].downUntil = Infinity;
    // timed events (what-if): a digger down or a dump / crusher closed for some hours
    this.pending = [...(config.events || [])].map((e) => ({ ...e, at: (e.atH || 0) * 3600 })).sort((a, b) => a.at - b.at);
    this.log = []; this.series = []; this.events = []; this.cycles = []; this.alerts = []; this.blockLog = [];
    this.agg = { byMaterial: {}, byRoute: {} };                   // running totals of the cycles (kpis stays O(1) in run length)
    this.nextSample = 0; this.pendingAssign = {}; this.refuels = 0; this.repairs = 0;
    // mining sequence: each digger works through its blocks in order
    this.seq = null;
    if (config.sequence?.length) {
      this.seq = {};
      for (const r of [...config.sequence].sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0))) {
        if (!this.loaders[r.digger]) continue;
        (this.seq[r.digger] ??= []).push({ ...r, minedT: 0, startT: null, endT: null });
      }
      for (const L of Object.values(this.loaders)) this.nextBlock(L, true);
    }
    for (const [rname, r] of Object.entries(this.routes)) {
      const L = this.loaders[r.loader];
      if (!L || !this.leg(L.node, r.dump) || !this.leg(r.dump, L.node)) this.missing.push(rname);
    }
    this.windows = this.buildWindows();
    this.anyOneLane = Object.keys(net.edges).some((e) => this.oneLane(e));
    const outT = new Set(un.trucks || []);
    this.trucks = config.fleet.filter((f) => this.routes[f.route] && !this.missing.includes(f.route) && !outT.has(f.id)).map((f, i) => this.newTruck(f, i));
    if (outT.size || (un.loaders || []).length) this.note(`Not available today: ${[...outT, ...(un.loaders || [])].join(', ')}`);
    this.note('Simulation started');
    for (const r of this.missing) this.note(`Route "${r}" has no road between its digger and dump - its trucks are left out`);
  }

  // ---------------------------------------------------------------- helpers
  leg(from, to) {
    const k = `${from}>${to}`;
    if (this.legCache[k] === undefined) this.legCache[k] = from === to ? null : legBetween(this.net, from, to);
    return this.legCache[k];
  }
  // log-normal draw with the given mean and coefficient of variation (cv 0 = the mean)
  draw(mean, cv) {
    if (!cv || cv <= 0) return mean;
    const s2 = Math.log(1 + cv * cv), mu = Math.log(mean) - s2 / 2;
    const z = Math.sqrt(-2 * Math.log(1 - this.rand())) * Math.cos(2 * Math.PI * this.rand());
    return Math.exp(mu + Math.sqrt(s2) * z);
  }
  failAfter(eq) { return eq?.mtbfH > 0 ? -Math.log(1 - this.rand()) * eq.mtbfH * 3600 : Infinity; }
  repairTime(eq) { return this.draw((eq.mttrH || 1) * 3600, 0.5); }
  routeOf(tr) { return this.routes[tr.route]; }
  loaderOf(tr) { return this.loaders[this.routeOf(tr).loader]; }

  // shift calendar: breaks and blasts repeat every day at their clock time; a shift change at every shift start
  buildWindows() {
    const c = this.cfg, sh = c.shift || {}, out = [], days = Math.ceil(this.end / 86400) + 1, start = c.startClock || 0;
    const at = (clock, d) => { let s = clockS(clock) - start; if (s < 0) s += 86400; return s + d * 86400; };
    for (let d = 0; d < days; d++) {
      for (const b of sh.breaks || []) out.push({ a: at(b.at, d), b: at(b.at, d) + b.minutes * 60, kind: 'break' });
      for (const b of sh.blasts || []) out.push({ a: at(b.at, d), b: at(b.at, d) + b.minutes * 60, kind: 'blast', pit: b.pit || null });
    }
    if (sh.changeMinutes > 0) {
      const per = (c.plan?.shiftsPerDay ? 24 / c.plan.shiftsPerDay : c.durationH) * 3600;
      for (let s = 0; s < this.end; s += per) out.push({ a: s, b: s + sh.changeMinutes * 60, kind: 'change' });
    }
    return out.filter((w) => w.b > 0 && w.a < this.end).sort((p, q) => p.a - q.a);
  }
  windowState() {
    this.wi ??= 0; this.wActive ??= [];
    while (this.wi < this.windows.length && this.windows[this.wi].a <= this.t) this.wActive.push(this.windows[this.wi++]);
    if (this.wActive.length) this.wActive = this.wActive.filter((w) => w.b > this.t);
    let all = false; const pits = new Set();
    for (const w of this.wActive) { if (w.kind === 'blast') pits.add(w.pit || '*'); else all = true; }
    return { all, pits };
  }
  blasted(L, ws) { return ws.pits.size && (ws.pits.has('*') || ws.pits.has(L.block?.pit ?? L.pit)); }

  // ---------------------------------------------------------------- sequence
  blockReady(L) {
    const b = L.block; if (!b) return false;
    if (b.readyAt != null && this.t < b.readyAt * 3600) return false;
    if (b.after) { const pre = Object.values(this.seq).flat().find((x) => x.block === b.after); if (pre && pre.endT === null) return false; }
    return true;
  }
  nextBlock(L, first = false) {
    const list = this.seq?.[L.id]; if (!list) return;
    // the next block with a road from its face to its dump; one without is skipped (logged), not left to crash a truck
    let b;
    for (const x of list) {
      if (x.endT !== null || x.minedT >= x.tonnes) continue;
      const node = x.node && this.net.nodes[x.node] ? x.node : L.node;
      if (x.dest && !this.leg(node, x.dest)) {
        x.endT = this.t; x.skipped = true;
        this.note(`${L.id}: block ${x.block} skipped - no road from ${node} to ${this.dumps[x.dest]?.name || x.dest}`);
        continue;
      }
      b = x; break;
    }
    const prevNode = L.node;
    L.block = b || null;
    if (!b) {
      L.finished = true; this.note(`${L.id} finished its sequence`);
      this.reassignFrom(L); return;
    }
    if (b.material) L.material = b.material;
    if (b.node && this.net.nodes[b.node]) L.node = b.node;
    if (!first && L.node !== prevNode) {
      const p = this.net.nodes[prevNode]?.p, q = this.net.nodes[L.node]?.p;
      const d = p && q ? Math.hypot(p[0] - q[0], p[1] - q[1]) : 0;
      L.tramUntil = this.t + d / ((L.tramKmh || 2) / 3.6);
      this.note(`${L.id} tramming to block ${b.block} (${(d).toFixed(0)} m)`);
    }
    if (!first) this.note(`${L.id} starts block ${b.block} (${b.material}, ${Math.round(b.tonnes).toLocaleString()} t to ${this.dumps[b.dest]?.name || b.dest})`);
  }
  // route to the open digger with the most work left (null when every digger is finished)
  // ``ready``: only a digger that can load now (not one waiting for its next block's ready time or precedence)
  reassignTarget(L, ready = false) {
    let open = Object.values(this.loaders).filter((x) => !x.finished && x !== L && this.t >= x.downUntil);
    const can = open.filter((x) => !this.seq?.[x.id] || this.blockReady(x));
    if (ready) open = can; else if (can.length) open = can;
    if (!open.length) return null;
    const left = (x) => (this.seq?.[x.id] ? this.seq[x.id].reduce((a, b) => a + Math.max(0, b.tonnes - b.minedT), 0) : Infinity);
    return this.routeFor(open.sort((a, b) => left(b) - left(a))[0]);
  }
  reassignFrom(L) {
    const rname = this.reassignTarget(L); if (!rname) return;
    // loaded trucks switch after their dump; empty ones already on the way arrive, find the digger finished and
    // drive on to the new one (Queue Load)
    for (const tr of this.trucks || []) if (this.routeOf(tr).loader === L.id) this.assign(tr.id, rname);
  }
  routeFor(L) {
    const hit = Object.entries(this.routes).find(([, r]) => r.loader === L.id);
    if (hit) return hit[0];
    const name = `${L.id} sequence`, dump = L.block?.dest || Object.keys(this.dumps)[0];
    this.routes[name] = { loader: L.id, dump }; return name;
  }

  // ---------------------------------------------------------------- trucks
  newTruck(f, i) {
    const cls = this.cfg.truckClasses[f.cls];
    const L = this.loaders[this.routes[f.route].loader];
    const rf = this.cfg.refuel || {};
    const startPct = (rf.startMinPct ?? 40) + this.rand() * (100 - (rf.startMinPct ?? 40));
    const leg = this.leg(this.routes[f.route].dump, L.node);
    const t = { id: f.id, fleet: f.fleet, cls: f.cls, route: f.route, state: 'Travel Empty', loaded: false,
      payloadT: 0, material: null, dest: null, leg, s: 0, v: 0, timer: 0, speedMul: 1,
      distKm: 0, fuelL: 0, kwhTrolley: 0, fuelRate: cls.idleLph, tankLevelL: cls.tankL * startPct / 100, energyPct: startPct,
      stateS: {}, trips: 0, tons: 0, bcm: 0, refuels: 0, toFuel: false, toRepair: false, resume: null,
      opS: 0, nextFailS: this.failAfter(cls), downS: 0,
      cycleStart: 0, cycleParts: {}, blockedS: 0, heading: L.node, pos: null, lastStateChange: 0 };
    t.s = (leg.len * (i * 0.137 + this.rand() * 0.05)) % leg.len;     // spread trucks along the return leg
    t.pos = pointAt(leg, t.s);
    for (const st of STATES) t.stateS[st] = 0;
    return t;
  }
  newTrip(tr) { tr.speedMul = this.var ? this.draw(1, this.var.speedCV ?? 0.05) : 1; }

  measuring() { return this.t >= this.warm; }
  setState(tr, st) {
    if (tr.state === st) return;
    if (this.measuring()) this.events.push({ t: this.t, truck: tr.id, from: tr.state, to: st });
    tr.state = st; tr.lastStateChange = this.t;
  }
  note(msg) { this.log.push({ t: this.t, msg }); if (this.log.length > 600) this.log.shift(); }

  step() {
    if (this.done) return;
    while (this.pending.length && this.pending[0].at <= this.t) {
      const e = this.pending.shift(), h = e.hours ?? 1;
      if (e.type === 'loaderDown' && this.loaders[e.id]) {
        const L = this.loaders[e.id]; L.downUntil = Math.max(L.downUntil, this.t + h * 3600);
        this.note(`${e.id} down for ${h} h (planned event)`);
      } else if (e.type === 'dumpClosed' && this.dumps[e.id]) {
        const d = this.dumps[e.id]; d.closedUntil = Math.max(d.closedUntil, this.t + h * 3600);
        this.note(`${d.name || e.id} closed for ${h} h (planned event)`);
      }
    }
    const dt = this.cfg.dt, ws = this.windowState(), m = this.measuring();
    // diggers: breakdowns, standby, accounting
    for (const L of Object.values(this.loaders)) {
      const stopped = ws.all || this.blasted(L, ws);
      if (m) {
        if (this.t < L.downUntil) L.downS += dt; else if (stopped) L.standbyS += dt;
        else if (L.serving) L.busyS += dt; else L.idleS += dt;
        L.fuelL += (L.serving && !stopped ? L.lphWorking : (this.t < L.downUntil || stopped ? 0 : L.lphIdle)) * dt / 3600;
      }
      if (this.t >= L.downUntil && !stopped) {
        L.opS += dt;
        if (L.opS >= L.nextFailS && !L.serving) {
          L.downUntil = this.t + this.repairTime(L); L.nextFailS = L.opS + this.failAfter(L); this.repairs++;
          this.note(`${L.id} broke down, repair ${((L.downUntil - this.t) / 60).toFixed(0)} min`);
        }
      }
    }
    for (const tr of this.trucks) {
      const L = this.loaderOf(tr);
      const hold = ws.all || (this.blasted(L, ws) && !tr.loaded && tr.state !== 'Down' && tr.state !== 'Refuelling');
      if (hold && tr.state !== 'Standby' && tr.state !== 'Down' && tr.state !== 'Refuelling') { tr.resume = tr.state; tr.v = 0; this.setState(tr, 'Standby'); }
      else if (!hold && tr.state === 'Standby') this.setState(tr, tr.resume || 'Travel Empty');
      this.stepTruck(tr, dt);
    }
    this.t += dt;
    if (this.t >= this.nextSample) { this.sample(); this.nextSample += 60; }
    if (this.t >= this.end) { this.done = true; this.note('Shift complete'); }
    // a mining plan stops when every digger has finished its blocks and no truck still carries a load
    else if (this.seq && this.cfg.stopWhenPlanDone !== false && (this.planCheck = (this.planCheck || 0) + 1) % 60 === 0
      && Object.keys(this.seq).every((d) => this.loaders[d].finished) && this.trucks.every((tr) => !tr.loaded)) {
      this.done = true; this.planDone = true; this.note('Plan complete: every digger finished its blocks');
    }
  }

  // a digger that trucks on loan go back to: not down, not finished and (in a sequence) able to load its block now
  canTakeBack(L) { return this.t >= L.downUntil && !L.finished && (!this.seq?.[L.id] || this.blockReady(L)); }
  // seconds until the digger's current block may start (Infinity while it waits for another block to finish)
  blockWaitS(L) {
    const b = L.block; if (!b) return 0;
    if (b.after) { const pre = Object.values(this.seq).flat().find((x) => x.block === b.after); if (pre && pre.endT === null) return Infinity; }
    return b.readyAt != null ? Math.max(0, b.readyAt * 3600 - this.t) : 0;
  }

  loaderReady(L) {
    if (this.t < L.downUntil || this.t < L.tramUntil || L.finished) return false;
    if (this.seq?.[L.id] && !this.blockReady(L)) return false;
    return true;
  }

  stepTruck(tr, dt) {
    const cls = this.cfg.truckClasses[tr.cls];
    if (this.measuring()) {
      tr.stateS[tr.state] += dt; tr.cycleParts[tr.state] = (tr.cycleParts[tr.state] || 0) + dt;
      if (tr.state === 'Down') tr.downS += dt;
    }
    if (tr.state !== 'Standby' && tr.state !== 'Down') tr.opS += dt;
    const loader = this.loaderOf(tr), dump = this.dumps[tr.dest || this.routeOf(tr).dump];
    switch (tr.state) {
      case 'Standby': this.idle(tr, cls, dt, false); break;
      case 'Travel Empty': case 'Travel Loaded': case 'Blocked':
        if (!tr.leg) {                                  // no road to where it has to go: wait here instead of crashing
          if (!tr.noRoad) { tr.noRoad = true; this.note(`${tr.id} has no road to ${tr.heading} - waiting`); }
          this.idle(tr, cls, dt); break;
        }
        tr.noRoad = false;
        this.move(tr, cls, dt, loader, dump); break;
      case 'Queue Load': this.idle(tr, cls, dt);
        if (loader.finished) {                 // the digger finished its sequence: go to the next digger now
          loader.queue = loader.queue.filter((x) => x !== tr);
          const rn = this.pendingAssign[tr.id] || this.reassignTarget(loader);
          if (rn) { delete this.pendingAssign[tr.id]; tr.route = rn; tr.home = rn; this.note(`${tr.id} leaves finished ${loader.id} for ${this.loaderOf(tr).id}`); this.backToDigger(tr, loader.node); }
          break;
        }
        // the digger is broken down for a while: the dispatcher sends its waiting trucks to another digger; they go
        // back to their own digger after their first dump once it is repaired
        if (this.t < loader.downUntil && loader.downUntil - this.t > (this.cfg.dispatchDownMin ?? 30) * 60 && !loader.serving) {
          const rn = this.reassignTarget(loader, true);
          if (rn) {
            loader.queue = loader.queue.filter((x) => x !== tr);
            tr.home ??= tr.route; tr.route = rn;
            this.note(`${tr.id} sent from ${loader.id} (broken down) to ${this.loaderOf(tr).id}`);
            this.backToDigger(tr, loader.node);
            break;
          }
        }
        // waiting at a borrowed digger that cannot load now, while its own digger is repaired: go back
        if (tr.home && tr.home !== tr.route && !this.loaderReady(loader)) {
          const home = this.routes[tr.home] && this.loaders[this.routes[tr.home].loader];
          if (home && this.canTakeBack(home)) {
            loader.queue = loader.queue.filter((x) => x !== tr);
            tr.route = tr.home; this.note(`${tr.id} back to ${home.id} (ready again)`);
            this.backToDigger(tr, loader.node);
            break;
          }
        }
        // the digger has to wait a long time for its next block (ready time or another block first): lend its trucks
        // to a digger that can load, instead of queueing (a queue can spill back onto a shared road and block it)
        if (this.seq?.[loader.id] && !loader.finished && !loader.serving && this.t >= loader.downUntil && !this.blockReady(loader)
          && this.blockWaitS(loader) > (this.cfg.dispatchDownMin ?? 30) * 60) {
          const rn = this.reassignTarget(loader, true);
          if (rn) {
            loader.queue = loader.queue.filter((x) => x !== tr);
            tr.home ??= tr.route; tr.route = rn;
            this.note(`${tr.id} sent from ${loader.id} (waiting for its next block) to ${this.loaderOf(tr).id}`);
            this.backToDigger(tr, loader.node);
            break;
          }
        }
        if (!loader.serving && loader.queue[0] === tr && this.loaderReady(loader)) {
          loader.queue.shift(); loader.serving = tr; this.setState(tr, 'Spotting');
          tr.timer = this.var ? this.draw(cls.spotLoadS, this.var.spotCV ?? 0.15) : cls.spotLoadS;
        }
        break;
      case 'Spotting': this.idle(tr, cls, dt); if ((tr.timer -= dt) <= 0) this.startLoading(tr, cls, loader); break;
      case 'Loading': this.idle(tr, cls, dt);
        tr.payloadT = Math.min(tr.targetT, tr.payloadT + tr.targetT / Math.max(1, tr.loadS) * dt);
        if ((tr.timer -= dt) <= 0) this.finishLoading(tr, loader);
        break;
      case 'Queue Dump': this.idle(tr, cls, dt);
        if (this.t < dump.closedUntil) { if (this.measuring() && dump.queue[0] === tr) dump.closedS += dt; break; }   // dump / crusher closed
        if (dump.active.length < dump.spots && dump.queue[0] === tr) {
          if (dump.maxTph && dump.binFreeAt - this.t > 0) { if (this.measuring()) dump.waitBinS += dt; break; }   // crusher bin full
          dump.queue.shift(); dump.active.push(tr); this.setState(tr, 'Spotting Dump');
          tr.timer = this.var ? this.draw(cls.spotDumpS, this.var.spotCV ?? 0.15) : cls.spotDumpS;
        }
        break;
      case 'Spotting Dump': this.idle(tr, cls, dt);
        if ((tr.timer -= dt) <= 0) { this.setState(tr, 'Dumping'); tr.timer = this.var ? this.draw(cls.dumpS, this.var.dumpCV ?? 0.15) : cls.dumpS; }
        break;
      case 'Dumping': this.idle(tr, cls, dt);
        if ((tr.timer -= dt) <= 0) this.finishDump(tr, cls, dump);
        break;
      case 'Refuelling': this.idle(tr, cls, dt, false);
        if ((tr.timer -= dt) <= 0) this.finishRefuel(tr, cls);
        break;
      case 'Down': this.idle(tr, cls, dt, false);
        if ((tr.timer -= dt) <= 0) {
          tr.nextFailS = tr.opS + this.failAfter(cls); this.note(`${tr.id} repaired`);
          if (tr.atWorkshop) this.finishRefuel(tr, cls); else { this.backToDigger(tr, tr.lastDump || this.routeOf(tr).dump); }
        }
        break;
    }
  }

  startLoading(tr, cls, loader) {
    const mat = loader.material;
    const passT = passTonnes(loader, this.cfg.materials);
    const passes = Math.max(1, Math.ceil(cls.payloadT / passT - 0.15));
    tr.targetT = Math.min(cls.payloadT * 1.05, passes * passT * (0.95 + this.rand() * 0.08));
    tr.payloadT = 0; tr.material = mat; this.setState(tr, 'Loading');
    const base = passes * loader.passS;
    tr.loadS = tr.timer = this.var ? this.draw(base, this.var.loadCV ?? 0.1) : base * (0.9 + this.rand() * 0.2);
    if (loader.block && loader.block.startT === null) loader.block.startT = this.t;
  }

  finishLoading(tr, loader) {
    tr.payloadT = tr.targetT; loader.serving = null; tr.loaded = true;
    tr.grades = loader.block?.grades || null; tr.block = loader.block?.block || null;   // grade per block (sequence)
    const dest = loader.block?.dest || this.routeOf(tr).dump;
    tr.dest = dest; tr.leg = this.leg(loader.node, dest) || this.leg(loader.node, this.routeOf(tr).dump);
    tr.s = 0; tr.heading = dest; this.newTrip(tr);
    this.setState(tr, 'Travel Loaded');
    if (this.measuring()) { loader.loads++; loader.tons += tr.payloadT; loader.bcm += tr.payloadT / this.cfg.materials[tr.material].density; }
    this.note(`${tr.id} loaded ${tr.payloadT.toFixed(1)} t ${tr.material} at ${loader.id}`);
    const b = loader.block;
    if (b) {
      b.minedT += tr.payloadT;
      if (b.minedT >= b.tonnes) {
        b.endT = this.t;
        this.blockLog.push({ digger: loader.id, block: b.block, pit: b.pit, material: b.material, tonnes: b.minedT, startH: b.startT / 3600, endH: b.endT / 3600, dueH: b.due ?? null });
        this.nextBlock(loader);
      }
    }
  }

  finishDump(tr, cls, dump) {
    dump.active = dump.active.filter((x) => x !== tr);
    const bcm = tr.payloadT / this.cfg.materials[tr.material].density;
    if (dump.maxTph) dump.binFreeAt = Math.max(this.t, dump.binFreeAt) + tr.payloadT / dump.maxTph * 3600;
    if (this.measuring()) {
      dump.loads++; dump.tons += tr.payloadT; dump.bcm += bcm; tr.trips++; tr.tons += tr.payloadT; tr.bcm += bcm;
      if (tr.grades) {                                               // metal by dump: tonnes x grade per element
        dump.gradedT = (dump.gradedT || 0) + tr.payloadT; dump.metal ??= {};
        for (const [g, v] of Object.entries(tr.grades)) dump.metal[g] = (dump.metal[g] || 0) + tr.payloadT * (+v || 0);
      }
      const cyc = { t: this.t, truck: tr.id, route: tr.route, loader: this.routeOf(tr).loader, dest: dump.id, material: tr.material, tons: tr.payloadT, bcm,
        block: tr.block || undefined, grades: tr.grades || undefined,
        parts: { ...tr.cycleParts }, total: this.t - tr.cycleStart };
      this.cycles.push(cyc);
      const am = (this.agg.byMaterial[cyc.material] ??= { tons: 0, bcm: 0, loads: 0 }); am.tons += cyc.tons; am.bcm += cyc.bcm; am.loads++;
      const ar = (this.agg.byRoute[cyc.route] ??= { loads: 0, tons: 0, bcm: 0, cycleS: 0 }); ar.loads++; ar.tons += cyc.tons; ar.bcm += cyc.bcm; ar.cycleS += cyc.total;
    }
    this.note(`${tr.id} dumped ${tr.payloadT.toFixed(1)} t at ${dump.name}`);
    tr.cycleParts = {}; tr.cycleStart = this.t; tr.loaded = false; tr.payloadT = 0; tr.material = null; tr.lastDump = dump.id; tr.grades = null; tr.block = null;
    const home = tr.home && this.routes[tr.home] && this.loaders[this.routes[tr.home].loader];
    if (this.pendingAssign[tr.id]) { tr.route = this.pendingAssign[tr.id]; tr.home = tr.route; delete this.pendingAssign[tr.id]; this.note(`${tr.id} reassigned to ${tr.route}`); }
    else if (home && tr.home !== tr.route && this.canTakeBack(home)) {   // own digger repaired / ready again: go back
      tr.route = tr.home; this.note(`${tr.id} back to ${home.id} (ready again)`);
    }
    else if (this.cfg.dispatch === 'dynamic') this.dispatch(tr, dump.id);
    const ws = this.cfg.workshop, rf = this.cfg.refuel;
    // breakdown: drive to the workshop for repair (repaired where it is when there is no workshop)
    if (tr.opS >= tr.nextFailS) {
      this.repairs++;
      const toWs = ws ? this.leg(dump.id, ws) : null;
      if (toWs) { tr.toRepair = true; tr.leg = toWs; tr.s = 0; tr.heading = ws; this.note(`${tr.id} broke down, going to the workshop`); this.setState(tr, 'Travel Empty'); return; }
      tr.atWorkshop = false; tr.timer = this.repairTime(cls); this.note(`${tr.id} broke down, repair ${(tr.timer / 60).toFixed(0)} min`); this.setState(tr, 'Down'); return;
    }
    const toWs = ws && rf && tr.energyPct < rf.belowPct ? this.leg(dump.id, ws) : null;
    if (toWs) {
      tr.toFuel = true; tr.leg = toWs; tr.heading = ws; tr.s = 0;
      this.note(`${tr.id} going to ${this.net.nodes[ws]?.name || ws} to refuel (${tr.energyPct.toFixed(0)} %)`);
      this.setState(tr, 'Travel Empty');
    } else this.backToDigger(tr, dump.id);
  }
  backToDigger(tr, from) {
    const L = this.loaderOf(tr);
    tr.leg = this.leg(from, L.node) || this.leg(this.routeOf(tr).dump, L.node); tr.s = 0; tr.heading = L.node; this.newTrip(tr);
    this.setState(tr, 'Travel Empty');
  }

  // dynamic dispatch: send the truck to the digger that would otherwise wait longest for its next truck
  dispatch(tr, fromNode) {
    const cls = this.cfg.truckClasses[tr.cls];
    let best = null, bestScore = -Infinity;
    for (const L of Object.values(this.loaders)) {
      if (L.finished) continue;
      const leg = this.leg(fromNode, L.node); if (!leg) continue;
      const travelS = (this.travelCache ??= {})[`${fromNode}>${L.node}>${tr.cls}`] ??= travel(leg, cls, false, this.cfg).time;
      const passes = Math.max(1, Math.ceil(cls.payloadT / passTonnes(L, this.cfg.materials) - 0.15)), serveS = cls.spotLoadS + passes * L.passS;
      const coming = this.trucks.filter((o) => o !== tr && !o.loaded && o.heading === L.node && TRAVEL.has(o.state)).length;
      const freeAt = Math.max(this.t, L.downUntil, L.tramUntil, L.block?.readyAt ? L.block.readyAt * 3600 : 0)
        + (L.serving ? Math.max(0, L.serving.timer) : 0) + (L.queue.length + coming) * serveS;
      const score = this.t + travelS - freeAt;
      if (score > bestScore) { bestScore = score; best = L; }
    }
    if (!best || best.id === this.routeOf(tr).loader) return;
    tr.route = this.routeFor(best);
  }

  finishRefuel(tr, cls) {
    tr.tankLevelL = cls.tankL; tr.energyPct = 100; tr.refuels++; if (this.measuring()) this.refuels++;
    tr.toFuel = false; tr.toRepair = false; tr.atWorkshop = false;
    this.note(`${tr.id} refuelled, back to ${this.loaderOf(tr).id}`);
    this.backToDigger(tr, this.cfg.workshop);
  }

  burn(tr, cls, lph, dt) {
    tr.fuelRate = lph;
    const l = lph * dt / 3600;
    tr.tankLevelL = Math.max(0, tr.tankLevelL - l);
    tr.energyPct = tr.tankLevelL / cls.tankL * 100;
    if (this.measuring()) tr.fuelL += l;
  }
  idle(tr, cls, dt, engineOn = true) { tr.v = 0; this.burn(tr, cls, engineOn ? cls.idleLph : 0, dt); }

  oneLane(eid) {
    const e = this.net.edges[eid]; if (!e) return false;
    return e.oneLane ?? (!!this.cfg.roads.singleLaneRamps && !!e.ramp && (e.width || 99) < 15);
  }

  move(tr, cls, dt, loader, dump) {
    const p = pointAt(tr.leg, tr.s);
    const rr = this.cfg.roads.rollingResistPct, f = this.cfg.calib.speedFactor;
    let vTarget = Math.min(speedOnGrade(cls, p.grade, tr.loaded, rr, f) * tr.speedMul, p.limit);
    const remain = tr.leg.len - tr.s;
    if (remain < 60) vTarget = Math.min(vTarget, 8 + remain * 0.3);
    // following distance: look along this truck's own route (across junctions and road ends) for a truck ahead
    // travelling the same way; queued, loading and dumping trucks sit at the end of the leg and count too
    let blocked = false;
    // look as far as this truck needs to stop (braking distance) and never closer than the following gap
    const gap = Math.max(this.cfg.roads.followGapM, tr.v * tr.v / (2 * cls.decel) + 20), ahead = this.aheadOnLeg(tr, p, gap);
    if (ahead) {
      const { d, o } = ahead, atEnd = tr.leg.len - tr.s < gap + 5;
      const minGap = atEnd && !TRAVEL.has(o.state) ? 12 : 15, room = Math.max(0, d - minGap);
      const vStop = Math.sqrt(2 * cls.decel * room) * 3.6;                   // speed from which it can still stop in time
      vTarget = Math.min(vTarget, Math.max(Math.min(o.v * 3.6, vStop + o.v * 3.6), vStop));
      if (d < minGap + 5 && tr.v < 0.6) blocked = true;
    }
    // single-lane ramps: wait at the entry while a truck comes the other way; loaded trucks go first
    // (looks ahead by the braking distance so the truck can stop before the ramp)
    const waitedOn = tr.waitEdge, heldRes = tr.enterEdge, heldAt = tr.enterAt; tr.waitEdge = null; tr.enterEdge = null; tr.enterSect = null;
    if (this.anyOneLane) {
      const look = Math.max(16, tr.v * tr.v / (2 * cls.decel) + 12);
      // a truck that starts its trip inside a single-lane section (digger or dump at the end of a ramp) checks it
      // before it moves off, like a truck arriving at the section entry
      const startIn = tr.s < 2 && this.oneLane(p.edge);
      for (let ds = startIn ? 0 : 4; ds <= look && tr.s + ds < tr.leg.len; ds += 4) {
        const q = startIn ? p : pointAt(tr.leg, tr.s + ds);
        if (!startIn && q.edge === p.edge) continue;
        // entering a single-lane section: from a two-way road, or at a junction inside a section (a junction is a
        // passing point, so the truck checks again there); between junctions it keeps going
        const e0 = this.net.edges[p.edge], e1 = this.net.edges[q.edge];
        const shared = e0 && e1 ? [e0.from, e0.to].find((n) => n === e1.from || n === e1.to) : null;
        const atJunction = shared && (this.net.adj[shared] || []).length >= 3;
        if (startIn || (this.oneLane(q.edge) && (!this.oneLane(p.edge) || atJunction))) {
          // the section = this and the following single-lane edges along the leg; my direction on each of them
          const sect = new Map();
          for (let j = q.i; j < tr.leg.segEdge.length && this.oneLane(tr.leg.segEdge[j]); j++) sect.set(tr.leg.segEdge[j], tr.leg.segDir[j]);
          // a truck in the section coming the other way, or one committed to enter it from the other end
          // (a reservation counts only when it is older than this truck's own)
          const mine = heldRes === q.edge ? heldAt : Infinity;
          const opp = (e, dir) => sect.has(e) && sect.get(e) !== dir;
          // (trucks waiting at a passing point stand aside and do not count)
          const against = this.trucks.some((o) => o !== tr && ((o.pos && opp(o.pos.edge, o.pos.dir) && !o.waitEdge && (TRAVEL.has(o.state) || o.state === 'Standby'))
            || (o.enterSect && TRAVEL.has(o.state) && o.enterAt < mine && [...o.enterSect].some(([e, d]) => opp(e, d)))));
          // loaded trucks go first, but not for ever: once an empty truck has waited laneMaxWaitS at the other end,
          // the next loaded truck holds back so the empties get their turn
          const maxW = this.cfg.roads.laneMaxWaitS ?? 180;
          const waitingOther = this.trucks.filter((o) => o !== tr && o.waitEdge && opp(o.waitEdge, o.waitDir));
          const yieldTo = tr.loaded ? waitingOther.some((o) => !o.loaded && this.t - (o.waitSince ?? this.t) > maxW)
            : waitingOther.some((o) => o.loaded) && !waitingOther.some(() => this.t - (tr.waitSince ?? this.t) > maxW);
          if (against || yieldTo) {
            vTarget = startIn ? 0 : Math.min(vTarget, Math.sqrt(2 * cls.decel * Math.max(0, ds - 8)) * 3.6);
            if (tr.v < 0.6) blocked = true; tr.waitEdge = q.edge; tr.waitDir = q.dir;
            if (waitedOn !== q.edge) tr.waitSince = this.t;
          } else if (startIn || ds <= tr.v * tr.v / (2 * cls.decel) + 10) {                   // committed: reserve
            tr.enterEdge = q.edge; tr.enterDir = q.dir; tr.enterSect = sect; tr.enterAt = heldRes === q.edge ? heldAt : this.t;
          }
        }
        break;                                                     // only the next road matters
      }
    }
    // stop sign / junction clearance
    for (const jid of this.net.junctions) {
      const jn = this.net.nodes[jid];
      if (!jn?.stop) continue;
      const dj = Math.hypot(p.x - jn.p[0], p.y - jn.p[1]);
      if (dj < 45 && dj > 8 && this.approaching(tr, jn)) {
        const other = this.trucks.find((o) => o !== tr && o.pos && Math.hypot(o.pos.x - jn.p[0], o.pos.y - jn.p[1]) < this.cfg.roads.junctionClearM && o.v > 0.5);
        if (other) { vTarget = 0; blocked = true; }
      }
    }
    const v = tr.v * 3.6;
    let nv = vTarget > v ? Math.min(vTarget, v + cls.accel * dt * 3.6) : Math.max(vTarget, v - cls.decel * dt * 3.6);
    nv = Math.max(0, nv);
    tr.v = nv / 3.6;
    const ds = tr.v * dt;
    tr.s += ds;
    if (this.measuring()) tr.distKm += ds / 1000;
    // energy: trolley on ramps (loaded uphill) if enabled, otherwise diesel
    const pw = powerKW(cls, p.grade, tr.loaded, rr, nv);
    const trolley = this.cfg.roads.trolleyOnRamp && this.net.edges[p.edge]?.ramp && tr.loaded && p.grade > 0.02;
    if (trolley) { tr.trolleyKW = Math.min(this.cfg.roads.trolleyKW, pw); if (this.measuring()) tr.kwhTrolley += tr.trolleyKW * dt / 3600; this.burn(tr, cls, cls.idleLph, dt); }
    else { tr.trolleyKW = 0; this.burn(tr, cls, cls.idleLph + cls.lphPerKW * pw, dt); }
    const wantState = blocked && tr.v < 0.6 ? 'Blocked' : (tr.loaded ? 'Travel Loaded' : 'Travel Empty');
    if (wantState === 'Blocked' && tr.state !== 'Blocked') this.note(`${tr.id} blocked on ${this.net.edges[p.edge]?.name || p.edge}`);
    this.setState(tr, wantState);
    if (this.measuring() && tr.state === 'Blocked') tr.blockedS += dt;
    tr.pos = pointAt(tr.leg, tr.s);
    // stopped behind a truck that is already queuing / loading / dumping at the same place: join that queue here
    const joinQueue = ahead && tr.v < 0.6 && !tr.toFuel && !tr.toRepair && ahead.o.heading === tr.heading
      && !TRAVEL.has(ahead.o.state) && ahead.o.state !== 'Standby' && ahead.o.state !== 'Down' && ahead.o.state !== 'Refuelling';
    if (tr.s >= tr.leg.len - 0.5 || joinQueue) {     // arrived
      tr.v = 0;
      if (tr.toRepair) { tr.toRepair = false; tr.atWorkshop = true; tr.timer = this.repairTime(cls); this.note(`${tr.id} in the workshop, repair ${(tr.timer / 60).toFixed(0)} min`); this.setState(tr, 'Down'); }
      else if (tr.toFuel) { this.setState(tr, 'Refuelling'); tr.timer = (this.cfg.refuel?.minutes || 15) * 60; }
      else if (!tr.loaded) { loader.queue.push(tr); this.setState(tr, 'Queue Load'); }
      else { dump.queue.push(tr); this.setState(tr, 'Queue Dump'); }
    }
  }

  edgeS(tr) { const i = tr.pos.i; return tr.leg.segEdgeS[i]; }
  // nearest truck ahead on this truck's leg within `range` m: sample the leg every 4 m and look for a truck within
  // 5 m of a sample point that faces the same way (or is stopped at a digger or dump there); returns {d, o} or null
  aheadOnLeg(tr, p, range) {
    let best = null;
    // trucks waiting to enter a single-lane section stand aside at the passing point, so trucks coming out of a
    // single-lane section do not count them
    const fromSection = this.anyOneLane && this.oneLane(p.edge);
    const cands = this.trucks.filter((o) => o !== tr && o.pos && o.state !== 'Refuelling' && o.state !== 'Down'
      && !(fromSection && o.waitEdge)
      && Math.abs(o.pos.x - p.x) < range + 6 && Math.abs(o.pos.y - p.y) < range + 6);
    if (!cands.length) return null;
    for (let ds = 4; ds <= range && tr.s + ds <= tr.leg.len + 4; ds += 4) {
      const q = pointAt(tr.leg, tr.s + ds), hx = Math.cos(q.heading), hy = Math.sin(q.heading);
      for (const o of cands) {
        if (o.pos.edge !== q.edge) continue;                       // a truck waiting on a side road at a junction is not ahead
        const dx = o.pos.x - q.x, dy = o.pos.y - q.y;
        if (dx * dx + dy * dy > 25 || Math.abs(o.pos.z - q.z) > 4) continue;
        const same = Math.cos(o.pos.heading) * hx + Math.sin(o.pos.heading) * hy > 0.2;
        // oncoming traffic keeps to the other lane; a truck facing the other way only matters when it is queuing,
        // loading or dumping at the place this truck is driving to
        if (!same && (TRAVEL.has(o.state) || o.state === 'Standby' || o.heading !== tr.heading)) continue;
        const d = ds - 4 + dx * hx + dy * hy + 4;
        // behind this truck: not ahead. Overlapping or nearly (within 3 m): only the higher id waits, so two trucks
        // on the same spot can never wait for each other (a 1 m threshold let both wait at exactly 1.0 m)
        if (d <= -3) continue;
        if (d < 3 && o.id > tr.id) continue;
        if (!best || d < best.d) best = { d: Math.max(0, d), o };
      }
      if (best) return best;
    }
    return best;
  }
  approaching(tr, jn) {
    const ahead = pointAt(tr.leg, tr.s + 10);
    return Math.hypot(ahead.x - jn.p[0], ahead.y - jn.p[1]) < Math.hypot(tr.pos.x - jn.p[0], tr.pos.y - jn.p[1]);
  }

  assign(truckId, route) { this.pendingAssign[truckId] = route; this.note(`${truckId} will switch to ${route} after its next dump`); }

  // -------------------------------------------------------------- KPIs
  sample() {
    const k = this.kpis();
    const isWaste = (m) => isWasteMaterial(this.cfg, m);
    let bW = 0, bO = 0, tW = 0, tO = 0;
    for (const [m, v] of Object.entries(k.byMaterial)) { if (isWaste(m)) { bW += v.bcm; tW += v.tons; } else { bO += v.bcm; tO += v.tons; } }
    this.series.push({ t: this.t, bcm: k.bcm, tons: k.tons, bcmWaste: bW, bcmOre: bO, tWaste: tW, tOre: tO,
      byMat: Object.fromEntries(Object.entries(k.byMaterial).map(([m, v]) => [m, v.tons])),
      blocked: this.trucks.filter((x) => x.state === 'Blocked').length,
      queueLoad: Object.values(this.loaders).reduce((a, l) => a + l.queue.length, 0),
      rate: k.bcmPerH, tph: k.tPerH, fuel: k.fuelL });
    if (this.series.length > 20000) this.series.shift();
    this.checkAlerts();
  }

  checkAlerts() {
    for (const l of Object.values(this.loaders)) {
      if (l.queue.length >= 3) this.alert(`Queue of ${l.queue.length} trucks at ${l.id}`, 'warn', `q-${l.id}`);
      if (!l.serving && l.queue.length === 0 && !l.finished) this.alert(`${l.id} waiting for trucks`, 'info', `idle-${l.id}`);
      if (this.t < l.downUntil) this.alert(`${l.id} broken down`, 'warn', `dn-${l.id}`);
    }
    for (const t of this.trucks) {
      if (t.state === 'Blocked' && this.t - t.lastStateChange > 120) this.alert(`${t.id} blocked for over 2 min`, 'warn', `b-${t.id}`);
      if (t.energyPct < 10) this.alert(`${t.id} fuel below 10 %`, 'warn', `f-${t.id}`);
    }
  }
  alert(msg, level, key) {
    const last = this.alerts.findLast?.((a) => a.key === key);
    if (last && this.t - last.t < 600) return;
    this.alerts.push({ t: this.t, msg, level, key }); if (this.alerts.length > 300) this.alerts.shift();
  }

  kpis() {
    const measured = Math.max(1, this.t - this.warm), hours = measured / 3600;
    const byMaterial = {}, byLoader = {}, byDump = {}, byTruck = {}, byRoute = {};
    let tons = 0, bcm = 0, trips = 0, fuelL = 0, truckFuelL = 0, kwh = 0, dist = 0, downS = 0;
    for (const tr of this.trucks) {
      tons += tr.tons; bcm += tr.bcm; trips += tr.trips; truckFuelL += tr.fuelL; kwh += tr.kwhTrolley; dist += tr.distKm; downS += tr.downS;
      const total = Object.values(tr.stateS).reduce((a, b) => a + b, 0) || 1;
      const productive = tr.stateS['Travel Loaded'] + tr.stateS['Loading'] + tr.stateS['Dumping'];
      byTruck[tr.id] = { id: tr.id, fleet: tr.fleet, route: tr.route, trips: tr.trips, tons: tr.tons, bcm: tr.bcm,
        fuelL: tr.fuelL, kwh: tr.kwhTrolley, distKm: tr.distKm, blockedS: tr.blockedS, stateS: { ...tr.stateS },
        utilisation: productive / total, availability: 1 - tr.downS / total, lph: tr.fuelL / hours, tph: tr.tons / hours, refuels: tr.refuels };
    }
    fuelL = truckFuelL;
    for (const r of Object.keys(this.routes)) byRoute[r] = { loads: 0, tons: 0, bcm: 0, cycleS: 0, avgCycleMin: 0 };
    for (const [m, v] of Object.entries(this.agg.byMaterial)) byMaterial[m] = { ...v };
    for (const [r, v] of Object.entries(this.agg.byRoute)) byRoute[r] = { ...v };
    for (const r of Object.values(byRoute)) { r.avgCycleMin = r.loads ? r.cycleS / r.loads / 60 : 0; r.tph = r.tons / hours; }
    for (const l of Object.values(this.loaders)) {
      const tot = l.busyS + l.idleS + l.downS + l.standbyS || 1;
      byLoader[l.id] = { id: l.id, face: l.face, material: l.material, loads: l.loads, tons: l.tons, bcm: l.bcm,
        utilisation: l.busyS / tot, availability: 1 - l.downS / tot, queue: l.queue.length, fuelL: l.fuelL, bcmPerH: l.bcm / hours,
        block: l.block?.block ?? null, finished: l.finished };
      fuelL += l.fuelL;
    }
    for (const d of Object.values(this.dumps)) byDump[d.id] = { id: d.id, name: d.name, loads: d.loads, tons: d.tons, bcm: d.bcm, queue: d.queue.length, binWaitMin: d.waitBinS / 60, closedWaitMin: d.closedS / 60,
      gradedT: d.gradedT || 0, metal: { ...(d.metal || {}) },          // tonnes with a grade and tonnes x grade per element
      grades: Object.fromEntries(Object.entries(d.metal || {}).map(([g, m]) => [g, d.gradedT ? m / d.gradedT : 0])) };
    const c = this.cfg.costs;
    const truckHours = this.trucks.length * hours, loaderHours = Object.keys(this.loaders).length * hours;
    const costFuel = fuelL * c.dieselPerL, costElec = kwh * c.electricityPerKWh;
    const costTruck = truckHours * c.truckPerH, costLoader = loaderHours * c.loaderPerH;
    const costTotal = costFuel + costElec + costTruck + costLoader;
    const stateTot = {}; for (const st of STATES) stateTot[st] = Object.values(byTruck).reduce((a, t) => a + t.stateS[st], 0);
    const seq = this.seq ? Object.values(this.seq).flat().map((b) => ({ digger: b.digger, block: b.block, pit: b.pit, material: b.material,
      tonnes: b.tonnes, minedT: b.minedT, startH: b.startT === null ? null : b.startT / 3600, endH: b.endT === null ? null : b.endT / 3600, dueH: b.due ?? null, skipped: !!b.skipped })) : null;
    return { hours, tons, bcm, trips, fuelL, truckFuelL, kwh, distKm: dist, bcmPerH: bcm / hours, tPerH: tons / hours,
      litresPerT: tons ? truckFuelL / tons : 0, refuels: this.refuels, repairs: this.repairs, stateTot,
      truckAvailability: this.trucks.length ? 1 - downS / (this.trucks.length * measured) : 1,
      byMaterial, byLoader, byDump, byTruck, byRoute, sequence: seq,
      costs: { fuel: costFuel, electricity: costElec, trucks: costTruck, loaders: costLoader, total: costTotal,
        perBcm: bcm ? costTotal / bcm : 0, perT: tons ? costTotal / tons : 0, perH: costTotal / hours },
      blockedNow: this.trucks.filter((x) => x.state === 'Blocked').length, missingRoutes: [...this.missing] };
  }

  lastHour() {
    const from = this.t - 3600, cy = this.cycles;
    let i = cy.length; while (i > 0 && cy[i - 1].t >= from) i--;        // cycles are in time order: scan back from the end
    const rec = cy.slice(i);
    const out = { trips: rec.length, tons: 0, bcm: 0, byMaterial: {}, byTruck: {} };
    for (const c of rec) {
      out.tons += c.tons; out.bcm += c.bcm;
      out.byMaterial[c.material] = (out.byMaterial[c.material] || 0) + c.bcm;
      out.byTruck[c.truck] = (out.byTruck[c.truck] || 0) + 1;
    }
    return out;
  }
}

// ------------------------------------------------------------------ travel time on a leg (no traffic)
// same speed rules as Simulation.move (grade, speed limit, slow-down on arrival, acceleration from a standing
// start and braking), without other trucks: the free-road travel time
export function travel(leg, cls, loaded, cfg) {
  const n = leg.pts.length, rr = cfg.roads.rollingResistPct, f = cfg.calib?.speedFactor ?? 1;
  const cap = new Float64Array(n), v = new Float64Array(n);              // m/s at each point
  for (let i = 0; i < n; i++) {
    const k = Math.min(i, n - 2), remain = leg.len - leg.s[i];
    let c = Math.min(speedOnGrade(cls, leg.grade[k] ?? 0, loaded, rr, f), leg.limit[k] || 40);
    if (remain < 60) c = Math.min(c, 8 + remain * 0.3);
    cap[i] = Math.max(3, c) / 3.6;
  }
  v[0] = 0;
  for (let i = 1; i < n; i++) v[i] = Math.min(cap[i], Math.sqrt(v[i - 1] ** 2 + 2 * cls.accel * (leg.s[i] - leg.s[i - 1])));
  for (let i = n - 2; i >= 0; i--) v[i] = Math.min(v[i], Math.sqrt(v[i + 1] ** 2 + 2 * cls.decel * (leg.s[i + 1] - leg.s[i])));
  let time = 0, fuel = 0;
  const seg = [];
  for (let i = 0; i < n - 1; i++) {
    const d = leg.s[i + 1] - leg.s[i], g = leg.grade[i], vm = Math.max(0.5, (v[i] + v[i + 1]) / 2);
    const dt = d / vm; time += dt;
    fuel += (cls.idleLph + cls.lphPerKW * powerKW(cls, g, loaded, rr, vm * 3.6)) * dt / 3600;
    seg.push({ s: leg.s[i], z: leg.pts[i][2], g, v: vm * 3.6, t: time });
  }
  return { time, fuel, seg };
}

// cycle estimate per route from the road profile (no queues): the match factor shows over- or under-trucking
export function estimateCycles(cfg, net, sim = null) {
  const out = {};
  for (const [rn, r] of Object.entries(cfg.routes)) {
    const ln = cfg.loaders[r.loader]?.node || r.loader, lo = legBetween(net, ln, r.dump), em = legBetween(net, r.dump, ln);
    const trucks = cfg.fleet.filter((f) => f.route === rn);
    const cls = cfg.truckClasses[trucks[0]?.cls || Object.keys(cfg.truckClasses)[0]];
    const ld = cfg.loaders[r.loader];
    if (!lo || !em || !ld) { out[rn] = { error: 'no road' }; continue; }
    const passT = passTonnes(ld, cfg.materials), passes = Math.max(1, Math.ceil(cls.payloadT / passT - 0.15));
    const loadS = passes * ld.passS, payload = Math.min(cls.payloadT * 1.05, passes * passT);
    const tl = travel(lo, cls, true, cfg), te = travel(em, cls, false, cfg);
    const cycleS = cls.spotLoadS + loadS + tl.time + cls.spotDumpS + cls.dumpS + te.time;
    const needed = cycleS / (cls.spotLoadS + loadS);
    out[rn] = { loader: r.loader, dump: r.dump, distLoadedM: lo.len, distEmptyM: em.len, passes, payload,
      parts: { spot: cls.spotLoadS, load: loadS, haul: tl.time, spotDump: cls.spotDumpS, dump: cls.dumpS, ret: te.time },
      cycleMin: cycleS / 60, trucks: trucks.length, needed, match: trucks.length / needed,
      tph: Math.min(trucks.length, needed) * payload / (cycleS / 3600),
      simCycleMin: sim ? sim.kpis().byRoute[rn]?.avgCycleMin || null : null };
  }
  return out;
}

// network checks for the Validation tab
export function validateNetwork(cfg, net) {
  const rows = [];
  const add = (level, item, msg) => rows.push({ level, item, msg });
  for (const [rn, r0] of Object.entries(cfg.routes)) {
    const r = { ...r0, loader: cfg.loaders[r0.loader]?.node || r0.loader };
    if (!net.nodes[r.loader]) add('error', rn, `digger ${r.loader} is not on the road network`);
    if (!net.nodes[r.dump]) add('error', rn, `dump ${r.dump} is not on the road network`);
    if (net.nodes[r.loader] && net.nodes[r.dump]) {
      if (!findPath(net, r.loader, r.dump)) add('error', rn, 'no road from digger to dump');
      else add('ok', rn, `road found, ${(legBetween(net, r.loader, r.dump).len / 1000).toFixed(2)} km loaded`);
    }
    if (!cfg.fleet.some((f) => f.route === rn)) add('warn', rn, 'no trucks assigned');
  }
  if (cfg.workshop) {
    if (!net.nodes[cfg.workshop]) add('warn', 'Workshop', 'workshop node missing - trucks cannot refuel');
    else for (const d of Object.keys(cfg.dumps)) if (!findPath(net, d, cfg.workshop)) add('warn', 'Workshop', `no road from ${cfg.dumps[d].name} to the workshop`);
  }
  for (const e of Object.values(net.edges)) {
    let gmax = 0, rmin = Infinity;
    const p = e.pts, h = [0];                                // horizontal distance along the road
    for (let i = 1; i < p.length; i++) h.push(h[i - 1] + Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]));
    for (let i = 0, j = 0; i < p.length; i++) {             // grade over ~20 m of road
      while (j < p.length - 1 && h[j] - h[i] < 20) j++;
      const run = h[j] - h[i];
      if (run > 10) gmax = Math.max(gmax, Math.abs(p[j][2] - p[i][2]) / run);
    }
    for (let i = 0; i < p.length; i++) {                      // bend radius from three points ~15 m apart
      let a = i, b = i;
      while (a > 0 && e.s[i] - e.s[a] < 15) a--; while (b < p.length - 1 && e.s[b] - e.s[i] < 15) b++;
      if (a === i || b === i) continue;
      const A = p[a], B = p[i], C = p[b];
      const ab = Math.hypot(B[0] - A[0], B[1] - A[1]), bc = Math.hypot(C[0] - B[0], C[1] - B[1]), ca = Math.hypot(A[0] - C[0], A[1] - C[1]);
      const area2 = Math.abs((B[0] - A[0]) * (C[1] - A[1]) - (B[1] - A[1]) * (C[0] - A[0]));
      if (area2 > 1e-6) rmin = Math.min(rmin, ab * bc * ca / (2 * area2));
    }
    const name = e.name || e.id;
    if (gmax > 0.15) add('error', name, `grade ${(gmax * 100).toFixed(1)} % over 20 m (limit 15 %)`);
    else if (gmax > 0.10) add('warn', name, `grade ${(gmax * 100).toFixed(1)} % over 20 m`);
    if (rmin < 12) add('warn', name, `tight bend, radius about ${rmin.toFixed(0)} m`);
    if (e.len < 5) add('warn', name, `very short road (${e.len.toFixed(1)} m)`);
    if (!e.limit) add('warn', name, 'no speed limit set (40 km/h used)');
  }
  for (const [id, n] of Object.entries(net.nodes)) {
    const deg = (net.adj[id] || []).length;
    if (deg === 0) add('warn', n.name || id, 'not connected to any road');
    else if (deg === 1 && (n.kind === 'node' || n.kind === 'junction')) add('warn', n.name || id, 'dead end');
  }
  if (!rows.some((r) => r.level !== 'ok')) add('ok', 'Network', 'no problems found');
  return rows;
}

// run a scenario to the end without drawing (for Scenarios / Sizer)
export function runHeadless(config, hours = null, net = null) {
  const cfg = structuredClone(config);
  if (hours) cfg.durationH = hours;
  cfg.dt = 1.0;
  const sim = new Simulation(cfg, net || buildNetwork());
  while (!sim.done) sim.step();
  return sim.kpis();
}

// repeat runs with different random seeds (needs `variability` for spread): P10 / P50 / P90 of the key results
export function runReplications(config, n = 10, net = null, hours = null) {
  const runs = [];
  for (let i = 0; i < n; i++) { const c = structuredClone(config); c.seed = (config.seed || 1) + i * 101; runs.push(runHeadless(c, hours, net)); }
  const pick = (f) => { const v = runs.map(f).sort((a, b) => a - b), q = (p) => v[Math.min(v.length - 1, Math.max(0, Math.round(p * (v.length - 1))))]; return { p10: q(0.1), p50: q(0.5), p90: q(0.9), mean: v.reduce((a, b) => a + b, 0) / v.length }; };
  return { n, runs, tons: pick((k) => k.tons), tPerH: pick((k) => k.tPerH), bcmPerH: pick((k) => k.bcmPerH), litresPerT: pick((k) => k.litresPerT),
    costPerT: pick((k) => k.costs.perT), truckAvailability: pick((k) => k.truckAvailability),
    cycleMin: pick((k) => { const r = Object.values(k.byRoute).filter((x) => x.loads); return r.length ? r.reduce((a, x) => a + x.avgCycleMin * x.loads, 0) / r.reduce((a, x) => a + x.loads, 0) : 0; }) };
}

// ------------------------------------------------------------------ what-if scenarios
// one change to the configuration per scenario; the base case is the configuration as it is
export const WHATIF_KINDS = {
  'digger-down': 'Digger down for some hours',
  'trucks': 'More or fewer trucks on a route',
  'road-closed': 'Road closed',
  'crusher-down': 'Crusher or dump closed for some hours',
  'wet-roads': 'Wet roads (slower, more rolling resistance)',
  'fleet-status': "Today's fleet: trucks and loaders not available",
};
export function whatIfLabel(s) {
  switch (s.kind) {
    case 'digger-down': return `${s.id} down ${s.hours} h${s.atH ? ` from ${s.atH} h` : ''}`;
    case 'trucks': return `${s.delta > 0 ? '+' : ''}${s.delta} truck${Math.abs(s.delta) === 1 ? '' : 's'} on ${s.route}`;
    case 'road-closed': return `road closed: ${(s.edges || []).join(', ')}`;
    case 'crusher-down': return `${s.id} closed ${s.hours} h${s.atH ? ` from ${s.atH} h` : ''}`;
    case 'wet-roads': return `wet roads (-${s.speedPct ?? 20} % speed)`;
    case 'fleet-status': return `not available: ${[...(s.trucks || []), ...(s.loaders || [])].join(', ') || 'none'}`;
    default: return s.label || s.kind;
  }
}
export function applyWhatIf(config, s) {
  const c = structuredClone(config);
  switch (s.kind) {
    case 'digger-down': (c.events ??= []).push({ type: 'loaderDown', id: s.id, atH: s.atH || 0, hours: s.hours ?? 4 }); break;
    case 'crusher-down': (c.events ??= []).push({ type: 'dumpClosed', id: s.id, atH: s.atH || 0, hours: s.hours ?? 4 }); break;
    case 'road-closed': c.closedEdges = [...new Set([...(c.closedEdges || []), ...(s.edges || [])])]; break;
    case 'wet-roads':
      c.calib = { ...(c.calib || {}), speedFactor: (c.calib?.speedFactor ?? 1) * (1 - (s.speedPct ?? 20) / 100) };
      c.roads = { ...c.roads, rollingResistPct: (c.roads?.rollingResistPct ?? 2.5) + (s.rrAddPct ?? 1.5) }; break;
    case 'fleet-status':
      c.unavailable = { trucks: [...new Set([...(c.unavailable?.trucks || []), ...(s.trucks || [])])],
        loaders: [...new Set([...(c.unavailable?.loaders || []), ...(s.loaders || [])])] }; break;
    case 'trucks': {
      const on = c.fleet.filter((f) => f.route === s.route);
      if (s.delta < 0) { const drop = new Set(on.slice(s.delta).map((f) => f.id)); c.fleet = c.fleet.filter((f) => !drop.has(f.id)); }
      else {
        const tpl = on[0] || c.fleet[0]; if (!tpl) break;
        for (let i = 0; i < s.delta; i++) c.fleet.push({ ...tpl, id: `${tpl.id}+${i + 1}`, route: s.route });
      }
      break;
    }
    default: throw new Error(`unknown what-if kind: ${s.kind}`);
  }
  return c;
}
// headline numbers of a run, for the comparison table
export function whatIfSummary(k) {
  const loads = Object.values(k.byRoute).filter((r) => r.loads);
  const cyc = loads.length ? loads.reduce((a, r) => a + r.avgCycleMin * r.loads, 0) / loads.reduce((a, r) => a + r.loads, 0) : 0;
  const st = k.stateTot || {}, tot = Object.values(st).reduce((a, b) => a + b, 0) || 1;
  const queue = ((st['Queue Load'] || 0) + (st['Queue Dump'] || 0)) / tot;
  const busiest = Object.values(k.byLoader).sort((a, b) => b.utilisation - a.utilisation)[0];
  return { tons: k.tons, tPerH: k.tPerH, trips: k.trips, cycleMin: cyc, queuePct: queue * 100, costPerT: k.costs?.perT ?? 0,
    noRoad: k.missingRoutes || [],
    busiestLoader: busiest ? `${busiest.id} ${Math.round(busiest.utilisation * 100)} %` : '' };
}
// base case + each scenario (same seed), with the difference to the base case
export function runWhatIf(config, scenarios, net = null, hours = null) {
  const n = net || buildNetwork();
  const base = runHeadless(config, hours, n), b = whatIfSummary(base);
  const runs = scenarios.map((s) => {
    const k = runHeadless(applyWhatIf(config, s), hours, n), m = whatIfSummary(k);
    return { scenario: s, label: s.label || whatIfLabel(s), summary: m, kpis: k,
      diffPct: { tons: b.tons ? (m.tons / b.tons - 1) * 100 : 0, cycleMin: b.cycleMin ? (m.cycleMin / b.cycleMin - 1) * 100 : 0 } };
  });
  n.closed = new Set(); n.closedKey = ''; n.pathCache = {};          // leave the shared network with all roads open
  return { base: { summary: b, kpis: base }, runs };
}
