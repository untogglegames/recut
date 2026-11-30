// Timing of a recipe: which source frame is on screen at each display tick.
// Must match ticks() in recut.py — tests/ticks.test.mjs compares them.

export const DISPLAY_FPS = 60;

/** Monotone cubic spline through [frame, speed] points, interpolated in log(speed). */
export function spline(pts) {
  const xs = pts.map(p => p[0]), ys = pts.map(p => Math.log(p[1])), n = pts.length;
  if (n === 1) return () => Math.exp(ys[0]);
  const d = [], m = new Array(n).fill(0);
  for (let i = 0; i < n - 1; i++) d.push((ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]));
  m[0] = d[0]; m[n - 1] = d[n - 2];
  for (let i = 1; i < n - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (d[i] === 0) { m[i] = 0; m[i + 1] = 0; continue; }
    const a = m[i] / d[i], b = m[i + 1] / d[i], h = a * a + b * b;
    if (h > 9) { const t = 3 / Math.sqrt(h); m[i] = t * a * d[i]; m[i + 1] = t * b * d[i]; }
  }
  return x => {
    if (x <= xs[0]) return Math.exp(ys[0]);
    if (x >= xs[n - 1]) return Math.exp(ys[n - 1]);
    let i = 0; while (x > xs[i + 1]) i++;
    const h = xs[i + 1] - xs[i], t = (x - xs[i]) / h, t2 = t * t, t3 = t2 * t;
    return Math.exp((2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h * m[i]
      + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h * m[i + 1]);
  };
}

/** Source frames that stay, in the order they play: in..out without the dropped ones, backwards if reversed. */
export function keptFrames(rec) {
  const drop = new Set(rec.drop || []), out = [];
  for (let f = rec.in; f <= rec.out; f++) if (!drop.has(f)) out.push(f);
  return rec.reverse ? out.reverse() : out;
}

/** Source frame number for every display tick. */
export function ticks(rec, clipFps) {
  const kept = keptFrames(rec), sp = spline(rec.speed), hold = rec.hold || {};
  const step = clipFps / DISPLAY_FPS, out = [];
  let pos = 0, last = null;
  while (pos < kept.length && out.length < 20000) {
    const i = Math.floor(pos), f = kept[i];
    out.push(f);
    if (f !== last) { for (let j = 0; j < (hold[f] || 0); j++) out.push(f); last = f; }
    const x = f + (pos - i) * (i + 1 < kept.length ? kept[i + 1] - f : rec.reverse ? -1 : 1);
    pos += sp(x) * step;
  }
  return out;
}
