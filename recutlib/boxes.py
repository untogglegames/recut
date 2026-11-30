"""Hit and body boxes on an animation's frames, in character space (feet at 0, 0; y down).

A box: {"kind": "body" | "hit" | any word, "from": f, "to": f, "keys": {"f": [x, y, w, h]}} — active
on source frames from..to, its rectangle keyed on some frames and straight between the keys. The
game asks "which boxes on this frame" (export bakes them per frame).

`auto` proposes them from the silhouette, for a person to correct on the page:
- body: the columns the body fills (a sword or a hammer is too thin to count), from the top of the
  head to the feet, smoothed over frames;
- hit: on the frames given (the strike), whatever solid sticks out of the body box — the weapon.
"""
from .util import median
from .track import masks, bbox, feet, body_rect, STEP, to_char


def rect_at(box, f):
    """The box's rectangle on source frame f (None outside from..to)."""
    if not box["from"] <= f <= box["to"]:
        return None
    keys = sorted((int(k), v) for k, v in box["keys"].items())
    if f <= keys[0][0]:
        return keys[0][1]
    if f >= keys[-1][0]:
        return keys[-1][1]
    for (a, ra), (b, rb) in zip(keys, keys[1:]):
        if a <= f <= b:
            t = (f - a) / (b - a)
            return [round(ra[i] + (rb[i] - ra[i]) * t, 1) for i in range(4)]


def boxes_at(rec, f):
    return [(b["kind"], r) for b in rec.get("boxes", []) for r in [rect_at(b, f)] if r]


def _to_char_rect(meta, x0, y0, x1, y1):
    """A rectangle in mask pixels → character space [x, y, w, h], whole pixels."""
    c = meta["crop"]
    ax, ay = to_char(meta, c["x"] + x0 * STEP, c["y"] + y0 * STEP)
    bx, by = to_char(meta, c["x"] + (x1 + 1) * STEP, c["y"] + (y1 + 1) * STEP)
    return [round(ax), round(ay), round(bx - ax), round(by - ay)]


def stick_out(rows, body, margin, facing="right"):
    """Solid pixels in front of the body box (grown by margin) — on the side the fighter faces, where a
    weapon strikes; a cloak's tail or dust behind doesn't count. Their box and count."""
    bx0, bx1 = body[0] - margin, body[2] + margin
    xs0, xs1, ys, count = [], [], [], 0
    for y, r in enumerate(rows):
        parts = [(bx1 + 1, r[bx1 + 1:])] if facing == "right" else [(0, r[:max(0, bx0)])]
        for off, seg in parts:
            k = seg.count(1)
            if k:
                count += k
                xs0.append(off + seg.find(1)); xs1.append(off + seg.rfind(1)); ys.append(y)
    if not count:
        return None, 0
    return (min(xs0), min(ys), max(xs1), max(ys)), count


def auto(ch, rec, body=True, hit=None):
    """Proposed boxes for a recipe: a body box over in..out, a hit box over the `hit` frames (a, b)."""
    meta = ch.take(rec["take"])
    frames, w, h = masks(ch, rec["take"])
    first = bbox(frames[0]) or (0, 0, w, h)
    height = first[3]
    span = range(min(rec["in"], rec["out"]), max(rec["in"], rec["out"]) + 1)
    fe = meta.get("track", {}).get("feet")
    bodies = {}
    prev = None
    for f in span:
        fx = (fe[f - 1][0] - meta["crop"]["x"]) / STEP if fe else (feet(frames[f - 1], height, prev) or (w / 2, 0))[0]
        prev = fx
        bodies[f] = body_rect(frames[f - 1], height, fx)
    good = [f for f in span if bodies[f]]
    res = [b for b in rec.get("boxes", []) if not ((body and b["kind"] == "body") or (hit and b["kind"] == "hit"))]
    if body and good:
        sm = {}
        for f in good:                                   # each edge: median over 5 frames
            near = [bodies[g] for g in good if abs(g - f) <= 2]
            sm[f] = tuple(median([r[i] for r in near]) for i in range(4))
        res.append({"kind": "body", "from": span[0], "to": span[-1],
                    "keys": {str(f): _to_char_rect(meta, *sm[f]) for f in good}})
    if hit:
        keys = {}
        least = max(4, 0.0004 * w * h)
        for f in range(hit[0], hit[1] + 1):
            b = bodies.get(f) or (body_rect(frames[f - 1], height, w / 2) if 1 <= f <= len(frames) else None)
            if not b:
                continue
            r, count = stick_out(frames[f - 1], b, max(1, round(0.03 * height)), ch.data["facing"])
            if r and count >= least:
                keys[str(f)] = _to_char_rect(meta, *r)
        if keys:
            fs = sorted(map(int, keys))
            res.append({"kind": "hit", "from": fs[0], "to": fs[-1], "keys": keys})
    rec["boxes"] = res
    return rec


def describe(rec):
    lines = []
    for i, b in enumerate(rec.get("boxes", []), 1):
        ks = sorted(map(int, b["keys"]))
        r = b["keys"][str(ks[0])]
        lines.append(f"  #{i} {b['kind']:<5} frames {b['from']}-{b['to']}, {len(ks)} key{'s' if len(ks) != 1 else ''}; "
                     f"on {ks[0]}: x {r[0]} y {r[1]} w {r[2]} h {r[3]}")
    return lines


def pick(rec, which):
    """A box by number (#2 or 2) or by kind (the first of it)."""
    bs = rec.get("boxes", [])
    w = which.lstrip("#")
    if w.isdigit():
        i = int(w) - 1
        return bs[i] if 0 <= i < len(bs) else None
    return next((b for b in bs if b["kind"] == which), None)
