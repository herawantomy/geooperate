// GeoOperate app: daily operations - what-if scenarios, today's fleet status and the one-page shift brief.
// Kept apart from app.js; app.js passes a small context object (ctx) with what these panels need.
import { WHATIF_KINDS, applyWhatIf, runWhatIf, whatIfLabel, whatIfSummary, runHeadless } from './sim.js?v=20261223160051';

const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
let lastWhatIf = null;
// "Au 1.23 g/t, Ag 8.1 g/t" of a dump (tonnes-weighted grades of the blocks hauled there)
export const gradeText = (d, fmt) => Object.entries(d.grades || {}).map(([g, v]) => {
  const [el, u] = g.split('_'); return `${el} ${fmt(v, 2)} ${({ gpt: 'g/t', pct: '%', ppm: 'ppm', ppb: 'ppb' })[u] || u}`;
}).join(', ');                                              // last comparison, for the shift brief

// ---------------------------------------------------------------- what-if
export function openWhatIf(ctx) {
  const cfg = ctx.cfg(), $ = ctx.$, fmt = ctx.fmt;
  const loaders = Object.keys(cfg.loaders), dumps = Object.keys(cfg.dumps), routes = Object.keys(cfg.routes);
  const edges = Object.entries(ctx.net().edges).map(([id, e]) => [id, e.name || id]).sort((a, b) => a[1].localeCompare(b[1]));
  const list = [];
  const opt = (arr) => arr.map((v) => (Array.isArray(v) ? `<option value="${esc(v[0])}">${esc(v[1])}</option>` : `<option>${esc(v)}</option>`)).join('');
  const params = {
    'digger-down': () => `<select id="wiid">${opt(loaders)}</select> down <input id="wih" type="number" value="4" min="0.5" step="0.5" style="width:60px"> h from hour <input id="wiat" type="number" value="0" min="0" step="0.5" style="width:60px">`,
    'trucks': () => `<select id="wiroute">${opt(routes)}</select> <input id="widelta" type="number" value="-1" step="1" style="width:60px"> trucks`,
    'road-closed': () => `<select id="wiedge">${opt(edges)}</select>`,
    'crusher-down': () => `<select id="wiid">${opt(dumps)}</select> closed <input id="wih" type="number" value="3" min="0.5" step="0.5" style="width:60px"> h from hour <input id="wiat" type="number" value="0" min="0" step="0.5" style="width:60px">`,
    'wet-roads': () => `speed <input id="wipct" type="number" value="20" min="0" max="80" style="width:60px"> % lower, rolling resistance +1.5 %`,
    'fleet-status': () => `<span class="note">set in <b>Today's fleet</b></span>`,
  };
  const read = (kind) => {
    const v = (id) => $(`#${id}`)?.value;
    switch (kind) {
      case 'digger-down': case 'crusher-down': return { kind, id: v('wiid'), hours: +v('wih'), atH: +v('wiat') };
      case 'trucks': return { kind, route: v('wiroute'), delta: Math.trunc(+v('widelta')) };
      case 'road-closed': return { kind, edges: [v('wiedge')], label: `road closed: ${$('#wiedge').selectedOptions[0].text}` };
      case 'wet-roads': return { kind, speedPct: +v('wipct') };
      default: return null;
    }
  };
  ctx.modal('What-if', `<p class="note">Add the changes to try, then <b>Run</b>: each one is run against today's base case (same shift, same seed).
      ${cfg.unavailable && ((cfg.unavailable.trucks || []).length || (cfg.unavailable.loaders || []).length) ? `Base case already has today's fleet: not available ${esc([...(cfg.unavailable.trucks || []), ...(cfg.unavailable.loaders || [])].join(', '))}.` : ''}</p>
    <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><select id="wikind">${Object.entries(WHATIF_KINDS).filter(([k]) => k !== 'fleet-status').map(([k, t]) => `<option value="${k}">${esc(t)}</option>`).join('')}</select>
      <span id="wiparams"></span><button class="btn" id="wiadd">Add</button></div>
    <div id="wilist" class="note" style="margin:8px 0">No scenarios yet.</div>
    <button class="btn" id="wirun">Run</button> <button class="btn ghost" id="wibrief">Shift brief</button> <span class="note" id="wimsg"></span>
    <div id="wiout" style="margin-top:8px"></div>`, () => {
    const showParams = () => { $('#wiparams').innerHTML = params[$('#wikind').value](); };
    const showList = () => {
      $('#wilist').innerHTML = list.length ? list.map((s, i) => `<span class="chip">${esc(s.label || whatIfLabel(s))} <a href="#" data-del="${i}">x</a></span>`).join(' ') : 'No scenarios yet.';
      $('#wilist').querySelectorAll('[data-del]').forEach((a) => a.onclick = (e) => { e.preventDefault(); list.splice(+a.dataset.del, 1); showList(); });
    };
    $('#wikind').onchange = showParams; showParams(); showList();
    $('#wiadd').onclick = () => { const s = read($('#wikind').value); if (s) { list.push(s); showList(); } };
    $('#wibrief').onclick = () => openBrief(ctx);
    $('#wirun').onclick = () => {
      if (!list.length) { $('#wimsg').textContent = 'Add a scenario first.'; return; }
      $('#wimsg').textContent = `Running ${list.length + 1} shifts...`;
      setTimeout(() => {
        const res = runWhatIf(ctx.cfg(), list, ctx.net());
        lastWhatIf = { at: new Date(), res };
        $('#wimsg').textContent = '';
        $('#wiout').innerHTML = whatIfTable(res, fmt);
      }, 30);
    };
  });
}

export function whatIfTable(res, fmt) {
  const row = (name, s, d) => `<tr><td>${esc(name)}</td><td>${fmt(s.tons)}</td><td>${d == null ? '' : `<b style="color:${d < -0.5 ? 'var(--danger,#dc2626)' : d > 0.5 ? '#16a34a' : 'inherit'}">${d > 0 ? '+' : ''}${fmt(d, 1)} %</b>`}</td>
    <td>${fmt(s.tPerH)}</td><td>${fmt(s.trips)}</td><td>${fmt(s.cycleMin, 1)}</td><td>${fmt(s.queuePct)}</td><td>${esc(s.busiestLoader)}</td>
    <td>${s.noRoad?.length ? `no road: ${esc(s.noRoad.join(', '))}` : ''}</td></tr>`;
  return `<table class="tbl"><tr><th>Scenario</th><th>Tonnes</th><th>vs base</th><th>t/h</th><th>Trips</th><th>Cycle min</th><th>Queue %</th><th>Busiest loader</th><th></th></tr>
    ${row('Base case', res.base.summary, null)}${res.runs.map((r) => row(r.label, r.summary, r.diffPct.tons)).join('')}</table>`;
}

// ---------------------------------------------------------------- today's fleet
export function openFleetStatus(ctx) {
  const cfg = ctx.cfg(), $ = ctx.$;
  const un = cfg.unavailable || { trucks: [], loaders: [] };
  const box = (kind, id, label) => `<label style="display:inline-flex;gap:4px;margin:2px 10px 2px 0"><input type="checkbox" data-${kind}="${esc(id)}" ${(un[kind === 't' ? 'trucks' : 'loaders'] || []).includes(id) ? '' : 'checked'}>${esc(label)}</label>`;
  ctx.modal("Today's fleet", `<p class="note">Untick what is not available today (breakdown, service, no operator). The live run, Scenarios, What-if and the shift brief use it until you change it.</p>
    <div class="isec">Loaders</div><div>${Object.entries(cfg.loaders).map(([id, l]) => box('l', id, `${id}${l.name && l.name !== id ? ` (${l.name})` : ''}`)).join('')}</div>
    <div class="isec">Trucks</div><div>${cfg.fleet.map((f) => box('t', f.id, f.id)).join('')}</div>
    <div style="margin-top:8px"><button class="btn" id="fsok">Apply</button> <button class="btn ghost" id="fsall">All available</button></div>`, () => {
    const apply = (all) => {
      const c = ctx.cfg();
      c.unavailable = all ? { trucks: [], loaders: [] } : {
        trucks: [...document.querySelectorAll('[data-t]')].filter((x) => !x.checked).map((x) => x.dataset.t),
        loaders: [...document.querySelectorAll('[data-l]')].filter((x) => !x.checked).map((x) => x.dataset.l) };
      ctx.setCfg(c); ctx.close();
    };
    $('#fsok').onclick = () => apply(false); $('#fsall').onclick = () => apply(true);
  });
}

// ---------------------------------------------------------------- shift brief (one page, print to PDF)
export function openBrief(ctx) {
  const cfg = ctx.cfg(), fmt = ctx.fmt;
  const k = runHeadless(cfg, null, ctx.net()), s = whatIfSummary(k);
  const un = cfg.unavailable || {}, out = [...(un.trucks || []), ...(un.loaders || [])];
  const target = cfg.targets && Object.values(cfg.targets).some((v) => +v > 0) ? Object.values(cfg.targets).reduce((a, v) => a + (+v || 0), 0) : null;   // bcm (Planner)
  const loaders = Object.values(k.byLoader).sort((a, b) => b.utilisation - a.utilisation);
  const dumps = Object.values(k.byDump).filter((d) => d.loads);
  const routes = Object.entries(k.byRoute).filter(([, r]) => r.loads);
  const st = k.stateTot || {}, tot = Object.values(st).reduce((a, b) => a + b, 0) || 1;
  const qL = (st['Queue Load'] || 0) / tot * 100, qD = (st['Queue Dump'] || 0) / tot * 100;
  const bottleneck = loaders[0] && loaders[0].utilisation > 0.85 ? `${loaders[0].id} is the limit (${fmt(loaders[0].utilisation * 100)} % busy): another truck there adds little.`
    : qL > 15 ? `Trucks queue at the diggers (${fmt(qL)} % of truck time): fewer trucks would move about the same.`
      : qD > 10 ? `Trucks queue at the dumps (${fmt(qD)} % of truck time): open another tipping spot.`
        : 'Diggers wait for trucks: one more truck on the busiest route adds tonnes.';
  const day = new Date().toLocaleDateString('en-GB');
  const wi = lastWhatIf ? whatIfTable(lastWhatIf.res, fmt) : '';
  const html = `<!doctype html><html><head><meta charset="utf-8"><title>Shift brief ${esc(day)}</title><style>
    body{font:12px/1.4 Segoe UI,Arial,sans-serif;margin:18mm;color:#111} h1{font-size:18px;margin:0} .sub{color:#555;margin:2px 0 12px}
    .kpis{display:flex;gap:10px;margin:8px 0} .kpi{border:1px solid #ccc;border-radius:6px;padding:6px 10px;min-width:110px}
    .kpi b{display:block;font-size:18px} table{border-collapse:collapse;width:100%;margin:6px 0} td,th{border-bottom:1px solid #ddd;padding:3px 6px;text-align:left}
    h2{font-size:13px;margin:12px 0 4px} .note{color:#555} @media print{button{display:none}}</style></head><body>
    <button onclick="print()" style="float:right">Print / save as PDF</button>
    <h1>Shift brief - ${esc(ctx.siteName())}</h1><div class="sub">${esc(day)} - ${fmt(cfg.durationH, 1)} h shift - simulated with GeoOperate</div>
    <div class="kpis"><div class="kpi">Tonnes<b>${fmt(s.tons)}</b>${fmt(k.bcm)} bcm${target ? `, plan ${fmt(target)} bcm (${fmt((k.bcm / target - 1) * 100, 0)} %)` : ''}</div>
      <div class="kpi">Tonnes / h<b>${fmt(s.tPerH)}</b></div><div class="kpi">Trips<b>${fmt(s.trips)}</b></div>
      <div class="kpi">Average cycle<b>${fmt(s.cycleMin, 1)} min</b></div><div class="kpi">Trucks queueing<b>${fmt(s.queuePct)} %</b></div></div>
    <p><b>Bottleneck:</b> ${esc(bottleneck)}</p>
    <p><b>Not available today:</b> ${out.length ? esc(out.join(', ')) : 'none'}</p>
    <h2>Diggers</h2><table><tr><th>Digger</th><th>Face</th><th>Loads</th><th>Tonnes</th><th>Busy</th><th>Block now</th></tr>
      ${loaders.map((l) => `<tr><td>${esc(l.id)}</td><td>${esc(l.face || '')}</td><td>${fmt(l.loads)}</td><td>${fmt(l.tons)}</td><td>${fmt(l.utilisation * 100)} %</td><td>${esc(l.block || '')}</td></tr>`).join('')}</table>
    <h2>Routes</h2><table><tr><th>Route</th><th>Loads</th><th>Tonnes</th><th>Cycle min</th></tr>
      ${routes.map(([n, r]) => `<tr><td>${esc(n)}</td><td>${fmt(r.loads)}</td><td>${fmt(r.tons)}</td><td>${fmt(r.avgCycleMin, 1)}</td></tr>`).join('')}</table>
    <h2>Dumps</h2><table><tr><th>Dump</th><th>Loads</th><th>Tonnes</th><th>Grade</th><th>Wait (bin / closed) min</th></tr>
      ${dumps.map((d) => `<tr><td>${esc(d.name || d.id)}</td><td>${fmt(d.loads)}</td><td>${fmt(d.tons)}</td><td>${esc(gradeText(d, fmt))}</td><td>${fmt((d.binWaitMin || 0) + (d.closedWaitMin || 0))}</td></tr>`).join('')}</table>
    ${wi ? `<h2>What-if (${esc(lastWhatIf.at.toLocaleTimeString('en-GB'))})</h2>${wi}` : ''}
    <p class="note">Simulated, not measured: calibrate against observed cycle times before using the numbers for decisions.</p></body></html>`;
  const w = window.open('', '_blank');
  if (w) { w.document.write(html); w.document.close(); } else ctx.download(`shift_brief_${day.replace(/\//g, '')}.html`, html, 'text/html');
}

// what-if as plain data for other modules (e.g. saving with the project)
export function lastWhatIfResult() { return lastWhatIf; }
export { applyWhatIf };
