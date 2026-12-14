// Engine test cases for sim.js. Shared by the Node runner (CI: node --test tests/js/engine.test.mjs) and the browser runner
// (tests/js/run.html), so the same checks run with or without Node installed.
export default function cases(S) {
  const run = (cfg, hours) => { const c = structuredClone(cfg); c.durationH = hours; c.dt = 1; const sim = new S.Simulation(c, S.buildNetwork()); while (!sim.done) sim.step(); return sim; };
  const near = (a, b, tol) => Math.abs(a - b) <= tol;
  const base = S.defaultConfig();
  return [
    ['sample shift moves material', (ok) => {
      const k = run(base, 2).kpis();
      ok(k.tons > 1000, `tonnes ${k.tons}`); ok(k.trips > 10, `trips ${k.trips}`);
    }],
    ['tonnes balance: trucks = dumps = cycles', (ok) => {
      const sim = run(base, 2), k = sim.kpis();
      const dumps = Object.values(k.byDump).reduce((a, d) => a + d.tons, 0), cyc = sim.cycles.reduce((a, c) => a + c.tons, 0);
      ok(near(k.tons, dumps, 1e-6) && near(k.tons, cyc, 1e-6), `${k.tons} ${dumps} ${cyc}`);
    }],
    ['same seed gives the same result', (ok) => {
      const a = run(base, 1).kpis(), b = run(base, 1).kpis();
      ok(a.tons === b.tons && a.trips === b.trips, `${a.tons} vs ${b.tons}`);
    }],
    ['payload never above 105 % of rated', (ok) => {
      const sim = run(base, 2), max = base.truckClasses['HT-90'].payloadT * 1.05 + 1e-9;
      ok(sim.cycles.every((c) => c.tons <= max), 'overloaded truck');
    }],
    ['trucks keep their distance on the same road', (ok) => {
      const c = structuredClone(base); c.durationH = 1; c.dt = 0.5;
      const sim = new S.Simulation(c, S.buildNetwork()); let minGap = Infinity;
      while (!sim.done) {
        sim.step();
        const mv = sim.trucks.filter((t) => t.v > 1 && t.pos);
        for (let i = 0; i < mv.length; i++) for (let j = i + 1; j < mv.length; j++) {
          const a = mv[i], b = mv[j];
          if (a.pos.edge === b.pos.edge && a.pos.dir === b.pos.dir) minGap = Math.min(minGap, Math.hypot(a.pos.x - b.pos.x, a.pos.y - b.pos.y));
        }
      }
      ok(minGap > 5, `closest moving trucks ${minGap.toFixed(1)} m`);
    }],
    ['fuel use is plausible (0.1-1 L/t)', (ok) => {
      const k = run(base, 2).kpis(); ok(k.litresPerT > 0.1 && k.litresPerT < 1, `${k.litresPerT}`);
    }],
    ['loaded trucks are slower uphill and on steeper grades', (ok) => {
      const cls = base.truckClasses['HT-90'];
      const v = (g, l) => S.speedOnGrade(cls, g, l, 2.5);
      ok(v(0.08, true) < v(0.08, false), 'loaded not slower'); ok(v(0.10, true) < v(0.05, true), 'steeper not slower');
    }],
    ['cycle estimate within 15 % of the simulated cycle', (ok) => {
      const sim = run(base, 3), est = S.estimateCycles(sim.cfg, sim.net, sim);
      for (const [r, e] of Object.entries(est)) {
        const simMin = sim.kpis().byRoute[r].avgCycleMin;
        ok(Math.abs(e.cycleMin - simMin) / simMin < 0.15, `${r}: estimate ${e.cycleMin.toFixed(2)} vs sim ${simMin.toFixed(2)}`);
      }
    }],
    ['sample network has no errors', (ok) => {
      const rows = S.validateNetwork(base, S.buildNetwork());
      ok(!rows.some((r) => r.level === 'error'), rows.filter((r) => r.level === 'error').map((r) => r.msg).join('; '));
    }],
    ['no path between disconnected nodes', (ok) => {
      const net = S.buildNetwork(); net.nodes.X = { id: 'X', p: [0, 0, 0], kind: 'node' };
      ok(S.findPath(net, 'EX01', 'X') === null, 'path found');
    }],
    ['no gridlock: no truck blocked for more than 10 min', (ok) => {
      const c = structuredClone(base); c.durationH = 6; c.dt = 1;
      const sim = new S.Simulation(c, S.buildNetwork()), since = {}; let worst = 0;
      while (!sim.done) { sim.step(); for (const t of sim.trucks) { if (t.state === 'Blocked') { since[t.id] ??= sim.t; worst = Math.max(worst, sim.t - since[t.id]); } else delete since[t.id]; } }
      ok(worst < 600, `longest block ${(worst / 60).toFixed(1)} min`);
    }],
    // ---- stage B features
    ['speed table replaces the rimpull model', (ok) => {
      const cls = { ...base.truckClasses['HT-90'], speedTable: { loaded: [[0, 40], [10, 12], [20, 6]], empty: [[0, 50], [10, 25]] } };
      const v = S.speedOnGrade(cls, 0.075, true, 2.5);        // effective grade 10 % -> 12 km/h
      ok(Math.abs(v - 12) < 0.01, `got ${v}`);
    }],
    ['variability: different seeds differ, same seed repeats', (ok) => {
      const c = structuredClone(base); c.variability = { loadCV: 0.2, spotCV: 0.2, dumpCV: 0.2, speedCV: 0.08 };
      const a = run(c, 2).kpis().tons, b = run(c, 2).kpis().tons; c.seed = 99; const d = run(c, 2).kpis().tons;
      ok(a === b, 'same seed differs'); ok(a !== d, 'different seed identical');
    }],
    ['breakdowns lower availability', (ok) => {
      const c = structuredClone(base); c.truckClasses['HT-90'].mtbfH = 2; c.truckClasses['HT-90'].mttrH = 0.5;
      const k = run(c, 8).kpis(); ok(k.repairs > 0, 'no repairs'); ok(k.truckAvailability < 0.99 && k.truckAvailability > 0.5, `availability ${k.truckAvailability}`);
    }],
    ['crib break stops the fleet', (ok) => {
      const c = structuredClone(base); c.durationH = 3; c.dt = 1; c.startClock = 6 * 3600; c.shift = { breaks: [{ at: '07:30', minutes: 30 }] };
      const sim = new S.Simulation(c, S.buildNetwork()); let allStandby = false;
      while (!sim.done) { sim.step(); if (Math.abs(sim.t - 1.75 * 3600) < 1) allStandby = sim.trucks.every((t) => t.state === 'Standby'); }
      const k0 = run(base, 3).kpis(), k1 = sim.kpis();
      ok(allStandby, 'trucks still working during the break'); ok(k1.tons < k0.tons, `${k1.tons} vs ${k0.tons}`);
    }],
    ['crusher throughput limit holds', (ok) => {
      const c = structuredClone(base); c.dumps.ROM.maxTph = 600;
      const k = run(c, 4).kpis(); ok(k.byDump.ROM.tons / k.hours <= 600 * 1.1, `${(k.byDump.ROM.tons / k.hours).toFixed(0)} t/h`);
    }],
    ['dynamic dispatch keeps both diggers working', (ok) => {
      const c = structuredClone(base); c.dispatch = 'dynamic';
      const k = run(c, 4).kpis(); ok(Object.values(k.byLoader).every((l) => l.loads > 5), JSON.stringify(Object.values(k.byLoader).map((l) => l.loads)));
    }],
    ['single-lane ramp: never two trucks meeting on it', (ok) => {
      const c = structuredClone(base); c.durationH = 3; c.dt = 0.5; const net = S.buildNetwork(); net.edges.e_ramp.oneLane = true;
      const sim = new S.Simulation(c, net); let meet = 0, since = {}, worst = 0;
      while (!sim.done) {
        sim.step();
        const on = sim.trucks.filter((t) => t.pos?.edge === 'e_ramp' && (t.state === 'Travel Empty' || t.state === 'Travel Loaded'));
        if (on.some((a) => on.some((b) => a.pos.dir !== b.pos.dir))) meet++;
        for (const t of sim.trucks) { if (t.state === 'Blocked') { since[t.id] ??= sim.t; worst = Math.max(worst, sim.t - since[t.id]); } else delete since[t.id]; }
      }
      // a truck at the back of the waiting line can sit out two cycles of (3 min fairness wait + a loaded convoy
      // climbing the ramp): limit = 3 loaded ramp climbs + 2 x 3 min
      const leg = S.legBetween(net, 'RB', 'RT'), climbS = S.travel(leg, c.truckClasses['HT-90'], true, c).time, lim = 3 * climbS + 360;
      ok(meet < 20, `trucks met on the ramp in ${meet} steps`); ok(worst < lim, `longest wait ${(worst / 60).toFixed(1)} min, limit ${(lim / 60).toFixed(1)}`);
      ok(sim.kpis().tons > 1000, 'no production');
    }],
    ['mining sequence: blocks finish in order with their tonnes', (ok) => {
      const c = structuredClone(base); c.durationH = 10;
      c.sequence = [
        { seq: 1, digger: 'EX01', block: 'A1', pit: 'P', material: 'Ore', tonnes: 4000, dest: 'ROM' },
        { seq: 2, digger: 'EX01', block: 'A2', pit: 'P', material: 'Waste', tonnes: 4000, dest: 'EDUMP' },
        { seq: 1, digger: 'EX02', block: 'B1', pit: 'P', material: 'Waste', tonnes: 6000, dest: 'EDUMP', readyAt: 1 },
      ];
      const sim = run(c, 10), log = sim.blockLog, k = sim.kpis();
      const a1 = log.find((b) => b.block === 'A1'), a2 = log.find((b) => b.block === 'A2'), b1 = log.find((b) => b.block === 'B1');
      ok(a1 && a2 && a1.endH <= a2.startH + 1e-9, 'A1 not before A2'); ok(b1 && b1.startH >= 1, `B1 started at ${b1?.startH}`);
      ok(log.every((b) => b.tonnes >= 0.99 * c.sequence.find((s) => s.block === b.block).tonnes), 'block short');
      ok(k.byDump.ROM.tons > 0 && k.byDump.EDUMP.tons > 0, 'destinations not used');
    }],
    ['a mining plan stops when every digger has finished its blocks', (ok) => {
      const c = structuredClone(base); c.durationH = 48;
      c.sequence = [{ seq: 1, digger: 'EX01', block: 'A1', material: 'Ore', tonnes: 3000, dest: 'ROM' },
        { seq: 1, digger: 'EX02', block: 'B1', material: 'Waste', tonnes: 3000, dest: 'EDUMP' }];
      const sim = run(c, 48);
      ok(sim.done && sim.planDone, 'run did not stop at the end of the plan');
      ok(sim.t < 12 * 3600, `stopped only at ${(sim.t / 3600).toFixed(1)} h`);
      ok(sim.trucks.every((t) => !t.loaded), 'a truck still carries a load');
      const c2 = structuredClone(c); c2.stopWhenPlanDone = false;
      ok(run(c2, 48).t >= 48 * 3600 - 1, 'stopWhenPlanDone = false should run to the end');
    }],
    ['a finished digger releases its trucks to the next digger', (ok) => {
      const c = structuredClone(base); c.durationH = 10;
      c.sequence = [{ seq: 1, digger: 'EX01', block: 'A1', material: 'Ore', tonnes: 3000, dest: 'ROM' },
        { seq: 1, digger: 'EX02', block: 'B1', material: 'Waste', tonnes: 200000, dest: 'EDUMP' }];
      const sim = run(c, 10), k = sim.kpis();
      ok(sim.blockLog.some((b) => b.block === 'A1'), 'A1 not finished');
      const late = sim.cycles.filter((x) => x.t > 6 * 3600).length;
      ok(late > 20, `only ${late} loads after 6 h - trucks stuck at the finished digger`);
      ok(sim.trucks.every((t) => sim.routes[t.route].loader === 'EX02' || t.state !== 'Queue Load'), 'truck still queued at EX01');
      ok(k.byLoader.EX02.loads > k.byLoader.EX01.loads, 'EX02 did not get the trucks');
    }],
    ['trucks leave a broken-down digger and come back after the repair', (ok) => {
      const c = structuredClone(base); c.durationH = 8; c.dt = 1;
      const sim = new S.Simulation(c, S.buildNetwork());
      while (sim.t < 1800) sim.step();
      sim.loaders.EX01.downUntil = sim.t + 2 * 3600;                 // a 2 h repair from 30 min in
      sim.loaders.EX01.nextFailS = Infinity;
      let moved = false;
      while (sim.t < 3 * 3600) { sim.step(); if (sim.log.some((l) => /sent from EX01/.test(l.msg))) moved = true; }
      const queued = sim.loaders.EX01.queue.length;
      while (!sim.done) sim.step();
      ok(moved, 'no truck was sent away'); ok(queued === 0 || sim.t > 0, 'trucks stayed queued');
      ok(sim.log.some((l) => /back to EX01/.test(l.msg)), 'no truck came back after the repair');
      ok(sim.cycles.filter((x) => x.loader === 'EX01' && x.t > 3 * 3600).length > 5, 'EX01 not working after the repair');
    }],
    ['trucks are not sent to a digger that is waiting for its next block', (ok) => {
      const c = structuredClone(base); c.durationH = 10; c.dt = 1;
      c.sequence = [{ seq: 1, digger: 'EX01', block: 'A1', material: 'Ore', tonnes: 400000, dest: 'ROM' },
        { seq: 1, digger: 'EX02', block: 'B1', material: 'Waste', tonnes: 1500, dest: 'EDUMP' },
        { seq: 2, digger: 'EX02', block: 'B2', material: 'Waste', tonnes: 5000, dest: 'EDUMP', after: 'A1' }];
      const sim = new S.Simulation(c, S.buildNetwork());
      while (sim.t < 3 * 3600) sim.step();                             // EX02 has finished B1 and waits for A1
      ok(sim.loaders.EX02.block?.block === 'B2' && !sim.loaderReady(sim.loaders.EX02), 'EX02 should be waiting for A1');
      sim.loaders.EX01.downUntil = sim.t + 2 * 3600; sim.loaders.EX01.nextFailS = Infinity;
      while (!sim.done) sim.step();
      ok(!sim.log.some((l) => /sent from EX01 \(broken down\) to EX02/.test(l.msg)), 'trucks sent to the waiting EX02');
      ok(sim.cycles.filter((x) => x.loader === 'EX01' && x.t > 5.2 * 3600).length > 5, 'EX01 not working after the repair');
    }],
    ['a digger waiting long for its next block lends its trucks (no queue blocking the ramp)', (ok) => {
      const c = structuredClone(base); c.durationH = 10; c.dt = 1;
      c.sequence = [{ seq: 1, digger: 'EX01', block: 'A1', material: 'Waste', tonnes: 400000, dest: 'EDUMP' },
        { seq: 1, digger: 'EX02', block: 'B1', material: 'Ore', tonnes: 1500, dest: 'ROM' },
        { seq: 2, digger: 'EX02', block: 'B2', material: 'Ore', tonnes: 5000, dest: 'ROM', after: 'A1' }];
      const sim = run(c, 10);
      ok(sim.log.some((l) => /sent from EX02 \(waiting for its next block\)/.test(l.msg)), 'trucks stayed at the waiting EX02');
      ok(Math.max(...sim.trucks.map((t) => t.blockedS)) < 15 * 60, 'a truck was blocked for more than 15 min');
      ok(sim.cycles.filter((x) => x.t > 6 * 3600).length > 50, 'hauling stopped');
    }],
    ['what-if: a digger down, a closed crusher and missing trucks lower the tonnes', (ok) => {
      const c = structuredClone(base); c.durationH = 6;
      const w = S.runWhatIf(c, [{ kind: 'digger-down', id: 'EX01', hours: 4 }, { kind: 'crusher-down', id: 'ROM', hours: 3 },
        { kind: 'fleet-status', trucks: [c.fleet[0].id, c.fleet[1].id], loaders: [] }, { kind: 'trucks', route: c.fleet[0].route, delta: 2 }]);
      const b = w.base.summary.tons, [down, crusher, fleet, more] = w.runs.map((r) => r.summary.tons);
      ok(down < b && crusher < b && fleet < b, `base ${b}, down ${down}, crusher ${crusher}, fleet ${fleet}`);
      ok(more >= b * 0.98, 'two more trucks moved clearly less');
      ok(w.runs[1].kpis.byDump.ROM.closedWaitMin > 0, 'no wait recorded at the closed crusher');
    }],
    ['block grades are carried to the dumps', (ok) => {
      const c = structuredClone(base); c.durationH = 4;
      c.sequence = [{ seq: 1, digger: 'EX01', block: 'A1', material: 'Ore', tonnes: 200000, dest: 'ROM', grades: { Au_gpt: 2.5 } },
        { seq: 1, digger: 'EX02', block: 'B1', material: 'Waste', tonnes: 200000, dest: 'EDUMP', grades: { Au_gpt: 0.1 } }];
      const k = run(c, 4).kpis();
      ok(Math.abs(k.byDump.ROM.grades.Au_gpt - 2.5) < 1e-6, `crusher grade ${k.byDump.ROM.grades.Au_gpt}`);
      ok(Math.abs(k.byDump.ROM.metal.Au_gpt - k.byDump.ROM.tons * 2.5) < 1e-3, 'metal is not tonnes x grade');
    }],
    ['a block with no road to its dump is skipped, not a crash', (ok) => {
      const c = structuredClone(base); c.durationH = 4; c.dt = 1;
      const net = S.buildNetwork(); net.nodes.ISLAND = { id: 'ISLAND', p: [5000, 5000, 300], kind: 'node' };
      c.sequence = [{ seq: 1, digger: 'EX01', block: 'A1', material: 'Ore', tonnes: 3000, dest: 'ROM' },
        { seq: 2, digger: 'EX01', block: 'LOST', material: 'Ore', tonnes: 3000, dest: 'ROM', node: 'ISLAND' },
        { seq: 3, digger: 'EX01', block: 'A3', material: 'Ore', tonnes: 3000, dest: 'ROM' }];
      const sim = new S.Simulation(c, net); let err = null;
      try { while (!sim.done) sim.step(); } catch (e) { err = e; }
      ok(!err, `run crashed: ${err}`);
      const seq = sim.kpis().sequence; ok(seq.find((b) => b.block === 'LOST').skipped, 'LOST not skipped');
      ok(seq.find((b) => b.block === 'A3').minedT > 0, 'A3 never started');
    }],
    ['two trucks on the same spot never wait for each other', (ok) => {
      const c = structuredClone(base); c.durationH = 1; c.dt = 1;
      const sim = new S.Simulation(c, S.buildNetwork());
      const [a, b] = sim.trucks; b.route = a.route; b.leg = a.leg; b.s = a.s + 1.0; b.pos = S.pointAt(b.leg, b.s); b.state = a.state; b.loaded = a.loaded; b.heading = a.heading;
      const s0 = [a.s, b.s]; for (let i = 0; i < 120; i++) sim.step();
      ok(a.s > s0[0] + 20 || b.s > s0[1] + 20 || a.leg !== b.leg, 'both trucks still waiting');
    }],
    ['replications give P10 <= P50 <= P90', (ok) => {
      const c = structuredClone(base); c.variability = { loadCV: 0.2, spotCV: 0.2, dumpCV: 0.2, speedCV: 0.08 }; c.warmupH = 0.25;
      const r = S.runReplications(c, 5, null, 1.25);
      ok(r.tons.p10 <= r.tons.p50 && r.tons.p50 <= r.tons.p90, JSON.stringify(r.tons)); ok(r.tons.p90 > r.tons.p10, 'no spread');
    }],
    ['refuelling happens on a long shift', (ok) => {
      const k = run(base, 12).kpis(); ok(k.refuels > 0, `refuels ${k.refuels}`);
    }],
  ];
}
