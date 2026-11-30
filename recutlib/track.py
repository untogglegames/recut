"""Where the character stands: per-frame silhouette box and ground point ("feet"), the take lined up with the reference
stance (one scale and one ground point for the whole character), and root motion.

All of it is found from the frames' alpha, so an agent rarely sets anything by hand:
- import tracks every take: `track` in clip.json — bbox and feet per frame, in source pixels;
- `align` maps each take into character space by its first frame, which is the stance in every
  generated clip: scale = reference stance height / this stance height, origin = these feet. The
  silhouettes' overlap after that (`fit`, 0…1) says whether it worked;
- an animation's `root` (x, y, xy) turns the feet's travel into motion for the game, so a hop back
  plays in place and moves the fighter instead.
"""
import re
import subprocess
import sys

from .util import median
from .timing import kept_frames

THRESHOLD = 200            # alpha this solid counts as the body (dust and blur don't)
STEP = 2                   # masks at half the source resolution
RUN = re.compile(rb"\x01+")


def masks(ch, take, step=STEP, thr=THRESHOLD):
    """Every frame's alpha, shrunk by `step`, as rows of 0/1 bytes. Returns (frames, width, height)."""
    meta = ch.take(take)
    c = meta["crop"]
    w, h = max(1, c["w"] // step), max(1, c["h"] // step)
    # exactly `step` times smaller: an odd last column or row is cut off rather than stretched over
    raw = subprocess.run(["ffmpeg", "-v", "error", "-start_number", "1", "-i",
                          str(ch.take_dir(take) / "frames" / "f_%03d.webp"),
                          "-vf", f"alphaextract,crop={w * step}:{h * step}:0:0,scale={w}:{h}:flags=area",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         check=True, capture_output=True).stdout
    table = bytes(1 if v >= thr else 0 for v in range(256))
    size = w * h
    n = len(raw) // size
    return [[raw[k * size + r * w:k * size + (r + 1) * w].translate(table) for r in range(h)] for k in range(n)], w, h


def bbox(rows, least=2):
    ys = [i for i, r in enumerate(rows) if r.count(1) >= least]
    if not ys:
        return None
    xs0 = [rows[i].find(1) for i in ys]
    xs1 = [rows[i].rfind(1) for i in ys]
    return min(xs0), ys[0], max(xs1) - min(xs0) + 1, ys[-1] - ys[0] + 1


def body_rect(rows, height, foot_x):
    """Body columns: filled for over a fifth of the stance height (a sword or a hammer handle is too
    thin). Runs of them with small gaps joined; the body is the heaviest run — the torso with the legs —
    from the first row it's a good part filled to the lowest solid row."""
    cols = [sum(col) for col in zip(*rows)]
    thr = 0.2 * height
    runs, start = [], None
    for i, v in enumerate(cols + [0]):
        if v >= thr and start is None:
            start = i
        elif v < thr and start is not None:
            runs.append([start, i - 1])
            start = None
    if not runs:
        return None
    merged = [runs[0]]
    for a, b in runs[1:]:
        if a - merged[-1][1] <= 0.08 * height:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    x0, x1 = max(merged, key=lambda r: sum(cols[r[0]:r[1] + 1]))
    need = max(2, 0.12 * (x1 - x0 + 1))
    top = next((i for i, r in enumerate(rows) if r[x0:x1 + 1].count(1) >= need), 0)
    bottom = next((i for i in range(len(rows) - 1, -1, -1) if rows[i][x0:x1 + 1].count(1) >= 2), len(rows) - 1)
    return x0, top, x1, bottom


def feet(rows, height, prev_x=None, span=None):
    """The feet: the middle between the outer edges of the solid pixels in the lowest band — tall enough
    for both feet when the far one stands higher (a three-quarter view). The pixels are grouped by gaps;
    only the groups under the body's columns count (`span`, see body_rect), so a hammer lying on the
    floor doesn't pull the point away, and of those the ones near the feet before (with none, the
    feet stay where they were)."""
    bottom = next((i for i in range(len(rows) - 1, -1, -1) if rows[i].count(1) >= 2), None)
    if bottom is None:
        return None
    band = max(3, round(0.1 * height))
    cols = {}
    for r in rows[max(0, bottom - band + 1):bottom + 1]:
        for m in RUN.finditer(r):
            for x in range(m.start(), m.end()):
                cols[x] = cols.get(x, 0) + 1
    groups, gap = [], max(2, 0.03 * height)
    for x in sorted(cols):
        if groups and x - groups[-1][-1] <= gap:
            groups[-1].append(x)
        else:
            groups.append([x])
    if span:                                       # under the body only: not a hammer lying in front
        under = [g for g in groups if g[-1] >= span[0] - 0.2 * height and g[0] <= span[1] + 0.2 * height]
        groups = under or groups
    if prev_x is not None:                         # and near the feet before: feet don't jump
        near = [g for g in groups if min(abs(x - prev_x) for x in g) < 0.3 * height]
        if not near:
            return prev_x, bottom + 1
        groups = near
    return (groups[0][0] + groups[-1][-1] + 1) / 2, bottom + 1


def ground(rows, height, body):
    """Where the fighter stands: x — the middle of the body's columns (the torso with the legs: a weapon,
    a hammer on the floor, dust or a lifted foot don't move it); y — the lowest solid row under the body."""
    x0, x1 = body[0] - 0.2 * height, body[2] + 0.2 * height
    lo, hi = max(0, int(x0)), int(x1) + 1
    bottom = next((i for i in range(len(rows) - 1, -1, -1) if rows[i][lo:hi].count(1) >= 2), None)
    return ((body[0] + body[2] + 1) / 2, bottom + 1) if bottom is not None else None


def track_take(ch, take):
    """Silhouette box and feet of every frame, in source pixels → clip.json `track`."""
    meta = ch.take(take)
    c = meta["crop"]
    frames, w, h = masks(ch, take)
    first = bbox(frames[0]) or (0, 0, w, h)
    boxes, feet_, prev = [], [], None
    for rows in frames:
        b = bbox(rows) or (prev and boxes[-1]) or first
        body = body_rect(rows, first[3], (prev or (first[0] + first[2] / 2,))[0])
        f = ground(rows, first[3], body) if body else None
        f = f or feet(rows, first[3], prev[0] if prev else None) or prev or (first[0] + first[2] / 2, first[1] + first[3])
        prev = f
        boxes.append([round(c["x"] + b[0] * STEP, 1), round(c["y"] + b[1] * STEP, 1), b[2] * STEP, b[3] * STEP])
        feet_.append([round(c["x"] + f[0] * STEP, 1), round(c["y"] + f[1] * STEP, 1)])
    meta["track"] = {"bbox": boxes, "feet": feet_}
    ch.save_take(take, meta)
    return meta["track"]


# ---------------------------------------------------------------- character space
def transform(meta):
    """(origin x, origin y, scale): source pixels of this take → character space."""
    a = meta.get("align")
    if a:
        return a["origin"][0], a["origin"][1], a["scale"]
    if "track" in meta:
        fx, fy = meta["track"]["feet"][0]
        return fx, fy, 1.0
    c = meta["crop"]
    return c["x"] + c["w"] / 2, c["y"] + c["h"], 1.0


def to_char(meta, x, y):
    ox, oy, s = transform(meta)
    return (x - ox) * s, (y - oy) * s


def from_char(meta, x, y):
    ox, oy, s = transform(meta)
    return ox + x / s, oy + y / s


def align_take(ch, take, frame=1, scale=None, origin=None):
    """Line a take up with the reference stance (auto), or set scale/origin by hand."""
    meta = ch.take(take)
    if "track" not in meta:
        track_take(ch, take)
    ref = ch.ref()
    rmeta = ch.take(ref)
    if "track" not in rmeta:
        track_take(ch, ref)
    auto = scale is None and origin is None
    if scale is None:
        scale = 1.0 if take == ref else rmeta["track"]["bbox"][0][3] / meta["track"]["bbox"][frame - 1][3]
    if origin is None:
        origin = meta["track"]["feet"][frame - 1]
    meta["align"] = {"scale": round(scale, 4), "origin": [round(origin[0], 1), round(origin[1], 1)],
                     "frame": frame, "auto": auto}
    meta["align"]["fit"] = fit(ch, take, frame)
    ch.save_take(take, meta)
    return meta["align"]


def fit(ch, take, frame=1):
    """How well this take's frame lies on the reference stance in character space: silhouette overlap
    (intersection over union) — 1 is perfect, under ~0.85 something is off."""
    ref = ch.ref()
    meta, rmeta = ch.take(take), ch.take(ref)
    if take == ref and frame == 1:
        return 1.0
    a, aw, ah = masks(ch, take)
    b, bw, bh = (a, aw, ah) if take == ref else masks(ch, ref)
    a, b = a[frame - 1], b[0]
    ca, cb = meta["crop"], rmeta["crop"]
    inter = union = 0
    # sample character space over the reference frame's box, grown a third each way
    rb = rmeta["track"]["bbox"][0]
    x0, y0 = to_char(rmeta, rb[0] - rb[2] / 3, rb[1] - rb[3] / 3)
    x1, y1 = to_char(rmeta, rb[0] + rb[2] * 4 / 3, rb[1] + rb[3] * 4 / 3)
    stepc = max(1.0, (x1 - x0) / 220)
    y = y0
    while y < y1:
        x = x0
        while x < x1:
            ax, ay = from_char(meta, x, y)
            bx, by = from_char(rmeta, x, y)
            ia, ja = int((ax - ca["x"]) / STEP), int((ay - ca["y"]) / STEP)
            ib, jb = int((bx - cb["x"]) / STEP), int((by - cb["y"]) / STEP)
            pa = 0 <= ja < ah and 0 <= ia < aw and a[ja][ia]
            pb = 0 <= jb < bh and 0 <= ib < bw and b[jb][ib]
            inter += pa and pb
            union += pa or pb
            x += stepc
        y += stepc
    return round(inter / union, 3) if union else 0.0


# ---------------------------------------------------------------- root motion
def smooth(xs):
    if len(xs) < 3:
        return xs[:]
    m = [xs[0]] + [median(xs[i - 1:i + 2]) for i in range(1, len(xs) - 1)] + [xs[-1]]
    return [m[0]] + [(m[i - 1] + m[i] + m[i + 1]) / 3 for i in range(1, len(m) - 1)] + [m[-1]]


def feet_travel(ch, rec):
    """Per kept source frame (in play order): the feet's (dx, dy) from the first played frame, in
    character space — whatever the root mode."""
    meta = ch.take(rec["take"])
    kept = kept_frames(rec)
    if "track" not in meta:
        return {f: (0.0, 0.0) for f in kept}
    s = transform(meta)[2]
    fe = meta["track"]["feet"]
    xs, ys = smooth([fe[f - 1][0] for f in kept]), smooth([fe[f - 1][1] for f in kept])
    return {f: ((x - xs[0]) * s, (y - ys[0]) * s) for f, x, y in zip(kept, xs, ys)}


def ground_path(ch, rec):
    """Per kept source frame: the ground point in character space (the stance's feet are 0, 0), smoothed
    over the frames as they play."""
    meta = ch.take(rec["take"])
    kept = kept_frames(rec)
    if "track" not in meta:
        return {f: (0.0, 0.0) for f in kept}
    fe = meta["track"]["feet"]
    pts = [to_char(meta, *fe[f - 1]) for f in kept]
    xs, ys = smooth([p[0] for p in pts]), smooth([p[1] for p in pts])
    return dict(zip(kept, zip(xs, ys)))


def root_path(ch, rec):
    """Per kept frame: where the root motion puts the fighter, in character space from the stance's
    ground point — not from the animation's own first frame, so a part that starts in the air (a jump's
    hang after its take-off) draws its feet at the fighter too, and parts chain without a jump. The game
    gets the steps between frames as `move`; the sprite is drawn back by the same amount."""
    mode = rec.get("root", "none")
    return {f: (x if "x" in mode else 0.0, y if "y" in mode else 0.0) for f, (x, y) in ground_path(ch, rec).items()}


def travel_note(ch, rec):
    """A line for `show`: how far the feet go, and a root mode if they go far."""
    meta = ch.take(rec["take"])
    if "track" not in meta:
        return None
    t = feet_travel(ch, rec)
    if not t:
        return None
    last = t[kept_frames(rec)[-1]]
    lo = min(v[1] for v in t.values())
    h = meta["track"]["bbox"][0][3] * transform(meta)[2]
    parts = [f"feet end {last[0]:+.0f} px across, {last[1]:+.0f} px down; highest {lo:+.0f} px"]
    if rec.get("root", "none") == "none" and abs(last[0]) > 0.08 * h:
        parts.append("they travel — root=x moves the fighter instead")
    return "; ".join(parts)


def need_track(ch, take):
    if "track" not in ch.take(take):
        print(f"tracking {take}…", flush=True)
        track_take(ch, take)


def check_ref(ch):
    if not ch.ref():
        sys.exit("no takes yet")
