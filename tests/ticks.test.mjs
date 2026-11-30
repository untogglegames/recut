// The page (web/timing.js) and the CLI (recut.py) must put the same frame on every tick.
// Run: node --test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { ticks } from '../web/timing.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

const recipes = {
  'as shot': [{ in: 1, out: 72, drop: [], hold: {}, speed: [[1, 1], [72, 1]] }, 24],
  'fast, strike as shot': [{ in: 10, out: 65, drop: [], hold: {}, speed: [[1, 2.5], [22, 2.5], [24, 1], [30, 1], [32, 2.5], [72, 2.5]] }, 24],
  'cuts and holds': [{ in: 3, out: 70, drop: [5, 6, 33, 40], hold: { 29: 4, 3: 2 }, speed: [[1, 1.7], [20.5, 0.6], [44, 3.1], [72, 1.2]] }, 24],
  'beyond the limit': [{ in: 1, out: 120, drop: [60], hold: {}, speed: [[1, 4], [60, 0.3], [120, 5.5]] }, 30],
  'one point': [{ in: 1, out: 48, drop: [], hold: {}, speed: [[1, 1.3]] }, 25],
  'reversed, with cuts and holds': [{ in: 4, out: 66, drop: [10, 11, 40], hold: { 50: 3 }, speed: [[1, 2.2], [30, 0.8], [66, 1.6]], reverse: true }, 24],
};

for (const [name, [rec, fps]] of Object.entries(recipes)) {
  test(name, () => {
    const py = execFileSync('python3', ['-c',
      'import json,sys; sys.path.insert(0, sys.argv[1]); from recutlib.timing import ticks; ' +
      'r = json.loads(sys.argv[2]); print(json.dumps(ticks(r, float(sys.argv[3]))))',
      root, JSON.stringify(rec), String(fps)], { encoding: 'utf8' });
    assert.deepEqual(ticks(rec, fps), JSON.parse(py));
  });
}

test('reversed plays the same frames backwards', () => {
  const rec = { in: 4, out: 30, drop: [10], hold: {}, speed: [[1, 1]] };
  const fwd = ticks(rec, 24), back = ticks({ ...rec, reverse: true }, 24);
  assert.equal(back[0], 30);
  assert.equal(back.at(-1), 4);
  assert.deepEqual([...new Set(back)], [...new Set(fwd)].reverse());
});
