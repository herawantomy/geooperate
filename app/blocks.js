// Block-model layer (adapted from GeoMinePlan's ore layer, same author, MIT): "dots" at the block centres or "blocks"
// at their true size, coloured by grade classes, continuous grade, ore / waste, or a code column (domain, FS pit...).
// blocks = {x, y, z (local E, N, RL), g (grade), o (1 ore / 0 below cut-off), size, element, unit, cat: {name: {v, labels}}}
import * as THREE from 'three';

const CAT = ['#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4', '#42d4f4', '#f032e6', '#bfef45', '#fabed4', '#469990'];
const ORE = '#e8543a', WASTE = '#9aa3ad';
const CLASS = ['#3b4cc0', '#2a9df4', '#22b8a7', '#55c443', '#c3dd3a', '#ffd23f', '#ff9f1c', '#f0532d', '#d7191c', '#b3125f'];
const niceUp = (v) => { if (!(v > 0)) return 0; const e = 10 ** Math.floor(Math.log10(v)), m = v / e;
  return [1, 1.5, 2, 2.5, 3, 4, 5, 7.5, 10].map((k) => k * e).find((x) => x >= m * e * 0.999) || 10 * e; };
export function defaultBreaks(g) {
  const v = g.filter((x) => x > 0).sort((a, b) => a - b);
  if (!v.length) return [1];
  const q = (p) => v[Math.min(v.length - 1, Math.floor(p * v.length))];
  const out = [...new Set([0.1, 0.3, 0.5, 0.7, 0.85, 0.95].map((p) => niceUp(q(p))))].filter((x) => x > 0).sort((a, b) => a - b);
  return out.length ? out : [niceUp(q(0.5))];
}
const classColour = (k, n) => CLASS[Math.round((k * (CLASS.length - 1)) / Math.max(n, 1))];
function gradeRamp(t) {            // purple - blue - green - yellow
  const s = [[0.27, 0.0, 0.33], [0.23, 0.32, 0.55], [0.13, 0.57, 0.55], [0.37, 0.79, 0.38], [0.99, 0.91, 0.14]];
  const f = Math.min(0.999, Math.max(0, t)) * (s.length - 1), i = Math.floor(f), r = f - i;
  return s[i].map((v, k) => v + (s[i + 1][k] - v) * r);
}
const rgb = (hex) => { const c = new THREE.Color(hex); return [c.r, c.g, c.b]; };

// toScene(x, y, z) -> THREE.Vector3 maps local E, N, RL to the scene (GeoOperate is y-up)
export function createBlockLayer(scene, bm, toScene, legendEl) {
  const n = bm.x.length, isOre = (k) => !bm.o || bm.o[k] === 1;
  const og = bm.g.filter((_, k) => isOre(k)).sort((a, b) => a - b);
  const gmax = og[Math.floor(og.length * 0.98)] || 1;
  let mode = 'blocks', by = 'classes', waste = false, onlyPit = false, shown = false, obj = null;
  let breaks = defaultBreaks(og);
  const classOf = (g) => { let k = 0; while (k < breaks.length && g >= breaks[k]) k++; return k; };
  const inPit = (k) => !bm.cat?.['FS pit'] || bm.cat['FS pit'].v[k] === 1;
  const keepK = (k) => (waste || isOre(k)) && (!onlyPit || inPit(k));
  function colour(k) {
    if (by === 'orewaste') return rgb(isOre(k) ? ORE : WASTE);
    if (by === 'classes') return rgb(classColour(classOf(bm.g[k]), breaks.length));
    if (by.startsWith('cat:')) return rgb(CAT[bm.cat[by.slice(4)].v[k] % CAT.length]);
    return gradeRamp(Math.log1p(Math.max(bm.g[k], 0)) / Math.log1p(gmax));
  }
  function legend() {
    if (!legendEl) return;
    const f = (v) => String(+v.toFixed(v >= 10 ? 1 : v >= 1 ? 2 : 3));
    let h = '';
    if (by === 'classes') {
      const m = breaks.length, lab = (k) => (k === 0 ? `&lt; ${f(breaks[0])}` : k === m ? `&ge; ${f(breaks[m - 1])}` : `${f(breaks[k - 1])} &ndash; ${f(breaks[k])}`);
      const cnt = new Array(m + 1).fill(0); for (let k = 0; k < n; k++) if (keepK(k)) cnt[classOf(bm.g[k])]++;
      h = `<b>${bm.element} (${bm.unit})</b>` + [...Array(m + 1).keys()].reverse().map((k) => `<div class="cl"><i style="background:${classColour(k, m)}"></i><span>${lab(k)}</span><span class="n">${cnt[k].toLocaleString()}</span></div>`).join('');
    } else if (by === 'orewaste') h = `<b>Ore / waste</b><div><i style="background:${ORE}"></i>ore &ge; ${bm.cutoff ?? ''}</div><div><i style="background:${WASTE}"></i>below cut-off</div>`;
    else if (by.startsWith('cat:')) { const c = bm.cat[by.slice(4)]; h = `<b>${by.slice(4)}</b>` + c.labels.map((l, i) => `<div><i style="background:${CAT[i % CAT.length]}"></i>${l}</div>`).join(''); }
    else {
      const stops = [0, 0.25, 0.5, 0.75, 1].map((t) => `rgb(${gradeRamp(t).map((v) => Math.round(v * 255)).join(',')})`);
      h = `<b>${bm.element} (${bm.unit})</b><div style="height:10px;width:140px;border-radius:3px;background:linear-gradient(90deg,${stops.join(',')})"></div><div style="display:flex;justify-content:space-between;width:140px"><span>0</span><span>&ge; ${f(gmax)}</span></div>`;
    }
    legendEl.innerHTML = h + `<div class="note">${waste ? 'all blocks' : `blocks &ge; ${bm.cutoff} ${bm.unit}`}${onlyPit ? ', inside the FS pits' : ''}; ${bm.size} m blocks</div>`;
    legendEl.style.display = shown ? '' : 'none';
  }
  function build() {
    if (obj) { scene.remove(obj); obj.geometry.dispose(); obj.material.dispose(); obj = null; }
    const keep = []; for (let k = 0; k < n; k++) if (keepK(k)) keep.push(k);
    if (mode === 'dots') {
      const pos = new Float32Array(keep.length * 3), col = new Float32Array(keep.length * 3);
      keep.forEach((k, i) => { pos.set(toScene(bm.x[k], bm.y[k], bm.z[k]).toArray(), 3 * i); col.set(colour(k), 3 * i); });
      const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.BufferAttribute(col, 3));
      obj = new THREE.Points(g, new THREE.PointsMaterial({ size: bm.size * 0.8, vertexColors: true }));
    } else {
      obj = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshStandardMaterial({ roughness: 0.7 }), Math.max(keep.length, 1));
      const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(bm.size * 0.96, bm.size * 0.96, bm.size * 0.96), c = new THREE.Color();
      keep.forEach((k, i) => { obj.setMatrixAt(i, m.compose(toScene(bm.x[k], bm.y[k], bm.z[k]), q, s)); obj.setColorAt(i, c.setRGB(...colour(k))); });
      obj.count = keep.length; obj.instanceMatrix.needsUpdate = true; if (obj.instanceColor) obj.instanceColor.needsUpdate = true;
    }
    obj.visible = shown; obj.renderOrder = 2; scene.add(obj); legend();
  }
  build();
  return {
    get visible() { return shown; }, mode: () => mode, by: () => by, breaks: () => breaks.join(', '),
    count: () => { let c = 0; for (let k = 0; k < n; k++) if (keepK(k)) c++; return c; },
    set(opts) {
      if (opts.mode) mode = opts.mode; if (opts.by) by = opts.by;
      if (opts.waste !== undefined) waste = opts.waste; if (opts.onlyPit !== undefined) onlyPit = opts.onlyPit;
      if (opts.breaks !== undefined) { const v = String(opts.breaks).split(/[,;\s]+/).map(Number).filter((x) => x > 0).sort((a, b) => a - b); breaks = v.length ? [...new Set(v)].slice(0, 9) : defaultBreaks(og); }
      build();
    },
    toggle(v) { shown = v ?? !shown; if (obj) obj.visible = shown; legend(); return shown; },
    cats: () => Object.keys(bm.cat || {}),
  };
}
