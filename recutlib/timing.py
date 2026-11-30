"""Timing of an animation: which source frame is on screen at each display tick.

Must match web/timing.js — tests/ticks.test.mjs compares them. The game runs in display ticks (60 a
second). Each tick the position in the clip grows by speed × clip_fps / 60; speed is a curve of
[frame, multiplier] points (monotone spline in log speed). ×1 is the clip as shot; above
display_fps / clip_fps (×2.5 for 24 fps) some frames are never shown.
"""
import math

DISPLAY_FPS = 60


def spline(points):
    xs = [p[0] for p in points]
    ys = [math.log(p[1]) for p in points]
    n = len(points)
    if n == 1:
        return lambda x: math.exp(ys[0])
    d = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    m = [0.0] * n
    m[0], m[-1] = d[0], d[-1]
    for i in range(1, n - 1):
        m[i] = 0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2
    for i in range(n - 1):
        if d[i] == 0:
            m[i] = m[i + 1] = 0
            continue
        a, b = m[i] / d[i], m[i + 1] / d[i]
        h = a * a + b * b
        if h > 9:
            t = 3 / math.sqrt(h)
            m[i], m[i + 1] = t * a * d[i], t * b * d[i]

    def f(x):
        if x <= xs[0]:
            return math.exp(ys[0])
        if x >= xs[-1]:
            return math.exp(ys[-1])
        i = 0
        while x > xs[i + 1]:
            i += 1
        h = xs[i + 1] - xs[i]
        t = (x - xs[i]) / h
        t2, t3 = t * t, t * t * t
        return math.exp((2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h * m[i]
                        + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h * m[i + 1])
    return f


def kept_frames(rec):
    """Source frames that stay, in the order they play (backwards if the recipe is reversed)."""
    drop = set(rec.get("drop", []))
    kept = [f for f in range(rec["in"], rec["out"] + 1) if f not in drop]
    return kept[::-1] if rec.get("reverse") else kept


def ticks(rec, clip_fps):
    """Source frame number for every display tick."""
    kept = kept_frames(rec)
    sp = spline(rec["speed"])
    hold = {int(k): int(v) for k, v in rec.get("hold", {}).items()}
    res, pos, step, last = [], 0.0, clip_fps / DISPLAY_FPS, None
    while pos < len(kept) and len(res) < 20000:
        i = int(pos)
        f = kept[i]
        res.append(f)
        if f != last:
            res += [f] * hold.get(f, 0)
            last = f
        x = f + (pos - i) * ((kept[i + 1] - f) if i + 1 < len(kept) else -1 if rec.get("reverse") else 1)
        pos += sp(x) * step
    return res


def runs(t):
    """Ticks as [frame, how many ticks] runs."""
    res = []
    for f in t:
        if res and res[-1][0] == f:
            res[-1][1] += 1
        else:
            res.append([f, 1])
    return res


def repeats(meta):
    """Frames that nearly repeat the one before while the clip moves on both sides of them — a
    generator drawing 12 fps inside 24 (Kling does it now and then). Cutting them keeps the motion."""
    an = meta.get("analysis") or {}
    mo, noise = an.get("motion", []), an.get("noise", 0)
    return [i + 1 for i in range(1, len(mo) - 1)
            if mo[i] < 0.3 * min(mo[i - 1], mo[i + 1]) and min(mo[i - 1], mo[i + 1]) > 3 * noise]


def summary(meta, rec):
    t = ticks(rec, meta["fps"])
    kept = kept_frames(rec)
    shown, kept_set = set(t), set(kept)
    phases = [{**ph,
               "sec": round(sum(1 for f in t if ph["from"] <= f <= ph["to"]) / DISPLAY_FPS, 3),
               "source_sec": round((ph["to"] - ph["from"] + 1) / meta["fps"], 3),
               "skipped": [f for f in kept if ph["from"] <= f <= ph["to"] and f not in shown]}
              for ph in rec.get("phases", [])]
    return {"ticks": len(t), "sec": round(len(t) / DISPLAY_FPS, 3),
            "source_sec": round(meta["frames"] / meta["fps"], 3),
            "kept": len(kept), "frames": meta["frames"],
            "skipped": [f for f in kept if f not in shown], "phases": phases,
            "repeats": [f for f in repeats(meta) if f in kept_set]}
