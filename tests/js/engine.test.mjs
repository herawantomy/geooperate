// Node runner: node --test tests/js/engine.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as S from '../../src/geooperate/viewer/assets/sim.js';
import cases from './engine_cases.mjs';

for (const [name, fn] of cases(S)) test(name, () => fn((cond, msg) => assert.ok(cond, msg)));
