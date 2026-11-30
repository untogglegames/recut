"""Links and marks: what the frames can tell the engine about going from one animation to another.

    anims/<anim>.json
      "links": [{"to": "idle", "at": 14, "from": "40-59", "label": "release"}, …]
      "marks": {"28": "contact", "45": "step"}

A link says: from these frames of this animation the fighter can go into `to`, starting on its source
frame `at`, without a jump in the pose. Recut finds the frames — that is what it can see; when to take
the link (a button, a hit, a timer) is the game's: `label` is only a name for the engine to hang its
event on.

    from   where the link may be taken: "A-B,C-D" (source frames), "phase:<name>" (follows the phase),
           "end" (on the last frame only — `next` with another entry frame), or absent: any frame
    at     the frame of `to`'s take to start on (a frame cut out or outside its start..end: the next one
           that plays)

Marks are named frames — a contact, a footstep, a swish — for the game's sounds and effects. A mark on a
frame that the speed curve skips fires on the next frame shown: none is ever lost.

How alike two poses are (`pose_diff`): both frames as the game draws them around the fighter (each
take mapped into character space, each animation's own root motion taken off), laid on grey and
sampled on one grid over the reference stance; the mean grey-level difference over the samples where
either has the body, 0…1. Two clips of a generator never meet exactly (the same stance in two takes
differs by 0.06–0.15), so there are three levels: clean (≤ TOL), visible (≤ JUMP), a jump.
"""
import sys

from .timing import kept_frames
from .track import transform, root_path, need_track
from .util import parse_list, ranges

TOL = 0.06                       # clean: like one frame of brisk motion at 24 fps (a walk's step)
JUMP = 0.10                      # above it a jump: more than the fastest frames of a strike
NEAR = 1.15                      # from=auto keeps the frames within 15% of the best one, when none is clean
GRID = (56, 40)                  # samples across × down: two stance heights across, 1.35 down
WIDTH = 80                       # frames are shrunk to this width first

_small = {}                      # (take dir, clip.json mtime) → (frames, width, height)
_poses = {}                      # (take dir, clip.json mtime, f, rx, ry) → sampled pose


# ---------------------------------------------------------------- the recipe's parts
def window(rec, spec):
    """Source frames of `rec` (in play order) where a link with this `from` may be taken."""
    kept = kept_frames(rec)
    if not spec:
        return kept
    if spec == "end":
        return kept[-1:]
    if spec.startswith("phase:"):
        ph = next((p for p in rec.get("phases", []) if p["name"] == spec[6:]), None)
        if not ph:
            return []
        inside = set(range(ph["from"], ph["to"] + 1))
    else:
        inside = set(parse_list(spec))
    return [f for f in kept if f in inside]


def entry(rec, at):
    """The frame `to` really starts on: `at`, or the next one that plays after it."""
    kept = kept_frames(rec)
    if at in kept:
        return at
    after = [f for f in kept if (f < at if rec.get("reverse") else f > at)]
    return after[0] if after else kept[-1]


def marks_of(rec):
    return {int(k): v for k, v in (rec.get("marks") or {}).items()}


def check(ch, rec):
    """Cheap checks for model.problems (no frames are read): (errors, warnings)."""
    err, warn = [], []
    names = set(ch.anims())
    seen = set()
    for ln in rec.get("links") or []:
        to, at, spec = ln.get("to"), ln.get("at"), ln.get("from")
        if to not in names:
            err.append(f"link to {to}: no such animation")
            continue
        b = ch.anim(to)
        n = ch.take(b["take"])["frames"]
        if not isinstance(at, int) or not 1 <= at <= n:
            err.append(f"link to {to}: at={at} is not a frame of {b['take']} (1..{n})")
            continue
        if spec and spec != "end" and not spec.startswith("phase:"):
            try:
                parse_list(spec)
            except ValueError:
                err.append(f"link to {to}: from={spec!r} is not frames like 40-59,61")
                continue
        if spec and spec.startswith("phase:") and not any(p["name"] == spec[6:] for p in rec.get("phases", [])):
            err.append(f"link to {to}: no phase {spec[6:]}")
            continue
        if not window(rec, spec):
            warn.append(f"link to {to}: from={spec} has no frame that plays — it can never be taken")
        if entry(b, at) != at:
            warn.append(f"link to {to}: frame {at} does not play in {to}; it starts on {entry(b, at)}")
        key = (to, ln.get("label"))
        if key in seen:
            warn.append(f"link to {to}" + (f" ({ln['label']})" if ln.get("label") else "") + " is there twice")
        seen.add(key)
    for f, name in marks_of(rec).items():
        if not name or not str(name).strip():
            err.append(f"mark on {f}: no name")
        elif not rec["in"] <= f <= rec["out"]:
            warn.append(f"mark {name} on {f} is outside start..end ({rec['in']}-{rec['out']}): it never fires")
    return err, warn


# ---------------------------------------------------------------- poses
def _key(ch, take):
    f = ch.take_dir(take) / "clip.json"
    return str(ch.take_dir(take)), f.stat().st_mtime_ns if f.exists() else 0


def _frames(ch, take):
    """Every frame shrunk to WIDTH: grey levels laid on mid grey, and where the body is (alpha over half)."""
    key = _key(ch, take)
    if key not in _small:
        import subprocess
        raw = subprocess.run(["ffmpeg", "-v", "error", "-start_number", "1", "-i", str(ch.take_dir(take) / "frames" / "f_%03d.webp"),
                              "-vf", f"scale={WIDTH}:-2:flags=area,format=rgba", "-f", "rawvideo", "-"],
                             check=True, capture_output=True).stdout
        n = ch.take(take)["frames"]
        size = len(raw) // n
        fr = []
        for k in range(n):
            b = raw[k * size:(k + 1) * size]
            lum, body = bytearray(size // 4), bytearray(size // 4)
            for j in range(0, size, 4):
                a = b[j + 3] / 255
                lum[j // 4] = int((b[j] * 0.3 + b[j + 1] * 0.59 + b[j + 2] * 0.11) * a + 128 * (1 - a))
                body[j // 4] = b[j + 3] >= 128
            fr.append((lum, body))
        _small[key] = (fr, WIDTH, size // 4 // WIDTH)
        if len(_small) > 12:
            _small.pop(next(iter(_small)))
    return _small[key]


def _grid(ch):
    from .track import to_char
    ref = ch.take(ch.ref())
    x, y, w, h = ref["track"]["bbox"][0]              # a stance's height each way across: a weapon held out counts
    cx = x + w / 2
    x0, y0 = to_char(ref, cx - h, y - h / 4)
    x1, y1 = to_char(ref, cx + h, y + h * 1.1)
    nx, ny = GRID
    return [x0 + (x1 - x0) * (i + 0.5) / nx for i in range(nx)], [y0 + (y1 - y0) * (j + 0.5) / ny for j in range(ny)]


def pose(ch, take, f, rx=0.0, ry=0.0, grid=None):
    """Frame f of a take as drawn around the fighter whose root is at (rx, ry): grey levels on the grid."""
    key = (*_key(ch, take), f, round(rx, 1), round(ry, 1))
    if key in _poses:
        return _poses[key]
    meta = ch.take(take)
    fr, w, h = _frames(ch, take)
    (lum, body), c = fr[f - 1], meta["crop"]
    ox, oy, s = transform(meta)
    xs, ys = grid or _grid(ch)
    kx, ky = w / c["w"], h / c["h"]
    us = [int(((ox + (x + rx) / s) - c["x"]) * kx) for x in xs]
    res, mask = bytearray(len(xs) * len(ys)), bytearray(len(xs) * len(ys))
    k = 0
    for y in ys:
        v = int(((oy + (y + ry) / s) - c["y"]) * ky)
        row = v * w if 0 <= v < h else None
        for u in us:
            if row is not None and 0 <= u < w:
                res[k], mask[k] = lum[row + u], body[row + u]
            else:
                res[k] = 128
            k += 1
    if len(_poses) > 20000:
        _poses.clear()
    _poses[key] = (res, mask)
    return _poses[key]


def level(d):
    return "clean" if d <= TOL else "visible" if d <= JUMP else "jump"


def pose_diff(a, b):
    """Mean grey-level difference over where either frame has the body (0…1): the background doesn't
    water it down, and a sword that is out in one and not the other counts in full."""
    (la, ma), (lb, mb) = a, b
    tot = n = 0
    for x, y, p, q in zip(la, lb, ma, mb):
        if p or q:
            n += 1
            tot += abs(x - y)
    return tot / n / 255 if n else 0.0


class Poses:
    """Poses of one animation's frames, as the game draws them (its root motion off)."""
    def __init__(self, ch, rec, grid):
        self.ch, self.rec, self.grid = ch, rec, grid
        need_track(ch, rec["take"])
        self.root = root_path(ch, rec)

    def __call__(self, f):
        rx, ry = self.root.get(f, (0.0, 0.0))
        return pose(self.ch, self.rec["take"], f, rx, ry, self.grid)


# ---------------------------------------------------------------- finding a link
def suggest(ch, rec, to, at=None, spec=None, tol=TOL):
    """Fill in what is "auto" (None): the entry frame `at`, the window `from`. Returns
    {to, at, from, fit, per {frame: diff}, alternatives [(diff, at)], note}. `spec` "auto": the frames whose
    pose is clean against the entry frame (within `tol`) — or, when no frame is, within NEAR of the best.
    `at` auto with it: the entry frame with the closest pose, then the most frames to leave from."""
    need_track(ch, ch.ref())
    grid = _grid(ch)
    b = ch.anim(to)
    pa, pb = Poses(ch, rec, grid), Poses(ch, b, grid)
    kept_a, kept_b = kept_frames(rec), kept_frames(b)
    note = ""
    if spec == "auto":
        cands = [at] if at else kept_b
        best = None
        for g in cands:
            gb = pb(entry(b, g))
            d = {f: pose_diff(pa(f), gb) for f in kept_a}
            m = min(d.values())
            ok = [f for f in kept_a if d[f] <= max(tol, m * NEAR)]
            score = (-round(m * 100), len(ok), -sum(d[f] for f in ok) / len(ok))
            if best is None or score > best[0]:
                best = (score, g, d, ok)
        _, at, d, ok = best
        m = min(d.values())
        if m > tol:
            note = (f"no frame is clean (≤ {tol}): the closest pose is {m:.3f} ({level(m)}) — the clips never quite "
                    f"meet; kept the frames within {round((NEAR - 1) * 100)}% of it")
        spec = ranges(ok)
        frames = [f for f in kept_a if f in set(ok)]
    else:
        frames = window(rec, spec)
        if not frames:
            sys.exit(f"from={spec}: no frame of the animation is there")
        if at is None:
            scores = sorted((sum(pose_diff(pa(f), pb(g)) for f in frames) / len(frames), g) for g in kept_b)
            at = scores[0][1]
        gb = pb(entry(b, at))
        d = {f: pose_diff(pa(f), gb) for f in frames}
    per = {f: round(d[f], 4) for f in frames}
    alts = sorted((round(sum(pose_diff(pa(f), pb(g)) for f in frames) / len(frames), 4), g) for g in kept_b)[:4] \
        if len(frames) <= 24 else []
    return {"to": to, "at": at, "from": spec, "fit": max(per.values()), "mean": round(sum(per.values()) / len(per), 4),
            "per": per, "alternatives": alts, "note": note}


def describe(ch, rec, with_fit=True):
    """Lines about each link (and next) for show / link / check."""
    lines = []
    if rec.get("next") and rec["next"] in ch.anims():
        s = suggest(ch, rec, rec["next"], at=kept_frames(ch.anim(rec["next"]))[0], spec="end") if with_fit else None
        lines.append(f"  then {rec['next']} (on the end)" + (f"  seam {s['fit']:.3f} {level(s['fit'])}" if s else ""))
    for i, ln in enumerate(rec.get("links") or [], 1):
        head = f"  #{i} → {ln['to']} at {ln['at']}, from {ln.get('from') or 'any frame'}" + (f", label {ln['label']}" if ln.get("label") else "")
        if with_fit and ln["to"] in ch.anims():
            s = suggest(ch, rec, ln["to"], at=ln["at"], spec=ln.get("from"))
            bad = [f for f, d in s["per"].items() if d > JUMP]
            head += f"  worst {s['fit']:.3f} {level(s['fit'])}" + (f"  ← jumps on {ranges(bad)}" if bad else "")
        lines.append(head)
    m = marks_of(rec)
    if m:
        lines.append("  marks: " + ", ".join(f"{f}:{n}" for f, n in sorted(m.items())))
    return lines


# ---------------------------------------------------------------- export
def step_of(kept, src):
    """A map: source frame → index of the step that shows it, or the next shown step if it is skipped."""
    pos = {f: i for i, f in enumerate(kept)}
    shown = [pos[f] for f in src]
    res = {}
    for f in kept:
        p = pos[f]
        res[f] = next((i for i, q in enumerate(shown) if q >= p), len(src) - 1)
    return res


def export_parts(ch, recs, anims, srcs):
    """Adds `links` to each exported animation and `marks` to its steps. `srcs`: name → source frame per step."""
    maps = {n: step_of(kept_frames(recs[n]), srcs[n]) for n in anims}
    for n, a in anims.items():
        rec, smap = recs[n], maps[n]
        for f, name in sorted(marks_of(rec).items()):
            if rec["in"] <= f <= rec["out"]:            # a cut or skipped frame: the next step shown
                a["seq"][smap[entry(rec, f)]].setdefault("marks", []).append(name)
        out = []
        for ln in rec.get("links") or []:
            if ln["to"] not in anims:
                continue
            steps = sorted({smap[f] for f in window(rec, ln.get("from"))})
            if not steps:
                continue
            spans, start = [], steps[0]
            for p, q in zip(steps, steps[1:] + [None]):
                if q != p + 1:
                    spans.append([start, p])
                    start = q
            b = recs[ln["to"]]
            item = {"to": ln["to"], "at": maps[ln["to"]][entry(b, ln["at"])], "from": spans}
            if ln.get("label"):
                item["label"] = ln["label"]
            out.append(item)
        if out:
            a["links"] = out
