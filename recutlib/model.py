"""The files: a character with its takes (imported videos) and animations (recipes over a take).

    <character>/character.json    name, facing, the reference take, groups (the animation tree),
                                  export settings
    <character>/takes/<take>/     one imported video: clip.json (+ track, align), frames/f_001.webp …
    <character>/anims/<anim>.json a recipe over one take: in/out, drop, hold, phases, speed, loop,
                                  reverse, root, next, boxes

Many animations share one take's frames (a block's way in, its pose, its way out). Frame numbers
are always the source video's. Character space: the reference stance's feet are (0, 0), one unit is
one pixel of the reference take, y goes down; each take maps into it by its align (origin, scale).
"""
import re
import sys
from pathlib import Path

from .util import SKIP_DIRS, read_json, write_json, files, parse_list, parse_phases, parse_range, truthy
from .timing import repeats, summary

CHAR_FILE = "character.json"
NAME = re.compile(r"^[\w.-]+$")
ROOT_MODES = ("none", "x", "y", "xy")


def default_character(name):
    return {"name": name, "facing": "right", "ref": None, "groups": {},
            "export": {"scale": 0.5, "format": "webp", "quality": 90, "atlas": 2048}}


def default_anim(take, n):
    return {"take": take, "in": 1, "out": n, "drop": [], "hold": {}, "phases": [], "speed": [[1, 1], [n, 1]],
            "loop": False, "reverse": False, "root": "none", "next": None, "boxes": []}


class Character:
    def __init__(self, path, create=False):
        self.dir = Path(path).resolve()
        f = self.dir / CHAR_FILE
        if not f.exists():
            if not create:
                sys.exit(f"no character in {self.dir}: recut.py init {path}")
            write_json(f, default_character(self.dir.name))
        self.data = {**default_character(self.dir.name), **read_json(f)}
        self.data["export"] = {**default_character("")["export"], **self.data.get("export", {})}
        self._takes = {}

    @property
    def name(self):
        return self.data["name"]

    def save(self):
        write_json(self.dir / CHAR_FILE, self.data)

    # ---------------------------------------------------------------- takes
    def take_dir(self, take):
        return self.dir / "takes" / take

    def takes(self):
        d = self.dir / "takes"
        return sorted(p.name for p in d.iterdir() if (p / "clip.json").exists()) if d.exists() else []

    def take(self, take):
        if take not in self._takes:
            f = self.take_dir(take) / "clip.json"
            if not f.exists():
                sys.exit(f"no take {take} in {self.dir.name}: {', '.join(self.takes()) or 'none yet'}")
            meta = read_json(f)
            meta["source"] = meta["source"].replace("\\", "/")
            self._takes[take] = meta
        return self._takes[take]

    def save_take(self, take, meta):
        self._takes[take] = meta
        write_json(self.take_dir(take) / "clip.json", meta, indent=None)

    def frame(self, take, i):
        return self.take_dir(take) / "frames" / f"f_{i:03d}.webp"

    def ref(self):
        """The reference take: its first frame is the stance every other take is lined up with."""
        r = self.data.get("ref")
        return r if r in self.takes() else (self.takes() or [None])[0]

    # ---------------------------------------------------------------- animations
    def anims(self):
        return [f.stem for f in files(self.dir / "anims", "*.json")]

    def anim(self, name):
        f = self.dir / "anims" / f"{name}.json"
        if not f.exists():
            sys.exit(f"no animation {name} in {self.dir.name}: {', '.join(self.anims()) or 'none yet'}")
        rec = read_json(f)
        meta = self.take(rec["take"])
        return {**default_anim(rec["take"], meta["frames"]), **rec}

    def save_anim(self, name, rec):
        if not NAME.match(name):
            sys.exit(f"an animation name is letters, digits, _ . - : {name!r}")
        write_json(self.dir / "anims" / f"{name}.json", rec)

    def group_of(self, name):
        return next((g for g, names in self.data["groups"].items() if name in names), None)

    def set_group(self, name, group):
        for g in list(self.data["groups"]):
            self.data["groups"][g] = [n for n in self.data["groups"][g] if n != name]
            if not self.data["groups"][g]:
                del self.data["groups"][g]
        if group:
            self.data["groups"].setdefault(group, []).append(name)


def find_characters(root):
    import os
    root = Path(root).resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(n for n in dirnames if n not in SKIP_DIRS and not n.startswith("._")
                             and n not in ("takes", "anims"))
        if CHAR_FILE in filenames:
            yield Path(dirpath)


def problems(ch, rec):
    """Errors (the recipe can't be used) and warnings (it can, but look)."""
    err, warn = [], []
    if rec.get("take") not in ch.takes():
        return [f"no take {rec.get('take')}"], warn
    meta = ch.take(rec["take"])
    n = meta["frames"]
    if not (1 <= rec["in"] < rec["out"] <= n):
        err.append(f"in/out outside 1..{n} or in >= out")
    xs = [x for x, _ in rec["speed"]]
    if len(xs) < 1 or xs != sorted(xs) or len(set(xs)) != len(xs):
        err.append("speed points are not in order")
    if any(not 0.05 <= v <= 20 for _, v in rec["speed"]):
        err.append("speed outside 0.05..20")
    if rec.get("root", "none") not in ROOT_MODES:
        err.append(f"root is one of {', '.join(ROOT_MODES)}")
    last = None
    for ph in rec["phases"]:
        if ph["from"] > ph["to"]:
            err.append(f"phase {ph['name']}: starts after it ends")
        if last is not None and ph["from"] != last + 1:
            warn.append(f"phase {ph['name']} does not start right after the previous one ({last} → {ph['from']})")
        last = ph["to"]
    for b in rec.get("boxes", []):
        if b["from"] > b["to"] or not b.get("keys"):
            err.append(f"box {b['kind']}: no keys or starts after it ends")
    from .links import check as link_check                   # links and marks: see recutlib/links.py
    le, lw = link_check(ch, rec)
    err += le
    warn += lw
    if rec.get("next") and rec["next"] not in ch.anims():
        warn.append(f"next: no animation {rec['next']}")
    if rec.get("root", "none") != "none" and "track" not in meta:
        warn.append("root motion needs the take's track: recut.py track")
    if not err:
        s = summary(meta, rec)
        if s["skipped"]:
            from .util import ranges
            warn.append(f"frames {ranges(s['skipped'])} are never shown — speed above ×{60 / meta['fps']:g}")
    missing = [i for i in range(1, n + 1) if not ch.frame(rec["take"], i).exists()]
    if missing:
        from .util import ranges
        err.append(f"missing frames {ranges(missing)}")
    if not err:
        warn += edge_warnings(meta, rec) + seam_warnings(ch, rec)
    return err, warn


def edge_warnings(meta, rec):
    """The silhouette touching the edge of the video: something is cut off (a sword tip at the top)."""
    from .util import ranges
    from .timing import kept_frames
    tr = meta.get("track")
    if not tr:
        return []
    fw, fh = meta["size"]
    sides = {"top": [], "bottom": [], "left": [], "right": []}
    for f in kept_frames(rec):
        x, y, w, h = tr["bbox"][f - 1]
        if y <= 2: sides["top"].append(f)                                        # noqa: E701
        if y + h >= fh - 2: sides["bottom"].append(f)                            # noqa: E701
        if x <= 2: sides["left"].append(f)                                       # noqa: E701
        if x + w >= fw - 2: sides["right"].append(f)                             # noqa: E701
    return [f"cut off at the {side} of the video on frames {ranges(fs)}" for side, fs in sides.items() if fs]


def seam_warnings(ch, rec):
    """Where this animation ends and its `next` begins, the fighter should stand the same: ground point
    and silhouette box in character space (after this one's root motion), within 4% of the stance."""
    nxt = rec.get("next")
    if not nxt or nxt not in ch.anims():
        return []
    from .track import to_char, root_path
    from .timing import kept_frames
    b = ch.anim(nxt)
    ma, mb = ch.take(rec["take"]), ch.take(b["take"])
    if "track" not in ma or "track" not in mb:
        return []
    fa, fb = kept_frames(rec)[-1], kept_frames(b)[0]
    rx, ry = root_path(ch, rec)[fa]
    qx, qy = root_path(ch, b)[fb]

    def box(meta, f, dx=0, dy=0):
        x, y, w, h = meta["track"]["bbox"][f - 1]
        x0, y0 = to_char(meta, x, y)
        x1, y1 = to_char(meta, x + w, y + h)
        return x0 - dx, y0 - dy, x1 - dx, y1 - dy
    ba, bb = box(ma, fa, rx, ry), box(mb, fb, qx, qy)   # both as drawn around the fighter
    jump = max(abs(p - q) for p, q in zip(ba, bb))
    ref = ch.take(ch.ref())
    limit = 0.04 * ref["track"]["bbox"][0][3]
    if jump > limit:
        return [f"into {nxt}: the silhouette jumps {jump:.0f} px (frame {fa} → {nxt} frame {fb})"]
    return []


def frames_arg(v, meta):
    """A frame list ("5,10-12"), or "repeats" — the frames drawn twice (see timing.repeats)."""
    return repeats(meta) if v.strip() == "repeats" else parse_list(v)


def apply_pairs(ch, name, rec, pairs):
    """`key=value` edits from the command line onto a recipe (and the character, for group)."""
    for kv in pairs:
        if "=" not in kv:
            sys.exit(f"expected key=value, got {kv!r}")
        k, v = kv.split("=", 1)
        meta = ch.take(rec["take"])
        if k in ("in", "out"):
            rec[k] = int(v)
        elif k == "take":
            n = ch.take(v)["frames"]
            rec.update(take=v, **{"in": 1, "out": n, "speed": [[1, 1], [n, 1]], "drop": [], "hold": {}})
        elif k == "drop":
            rec["drop"] = sorted(set(rec["drop"]) | set(frames_arg(v, meta)))
        elif k == "undrop":
            rec["drop"] = sorted(set(rec["drop"]) - set(frames_arg(v, meta)))
        elif k == "drop!":
            rec["drop"] = sorted(set(frames_arg(v, meta)))
        elif k == "hold":
            for part in v.split(","):
                f, t = part.split(":")
                if int(t):
                    rec["hold"][str(int(f))] = int(t)
                else:
                    rec["hold"].pop(str(int(f)), None)
        elif k == "speed":
            rec["speed"] = [[float(x) if "." in x else int(x), float(s)] for x, s in (p.split(":") for p in v.split())]
        elif k == "phases":
            rec["phases"] = parse_phases(v) if v else []
        elif k in ("loop", "reverse"):
            rec[k] = truthy(v)
        elif k == "root":
            rec["root"] = v
        elif k == "next":
            rec["next"] = v if truthy(v) else None
        elif k == "group":
            ch.set_group(name, v if truthy(v) else None)
        elif k in ("marks", "mark"):                   # marks="28:contact 45:step" (all) · mark=28:contact (one)
            m = {} if k == "marks" else dict(rec.get("marks") or {})
            for part in v.replace(",", " ").split():
                f, _, mname = part.partition(":")
                if not mname:
                    sys.exit(f"a mark is frame:name, got {part!r}")
                m[str(int(f))] = mname
            rec["marks"] = m
        elif k == "unmark":
            rec["marks"] = {f: n for f, n in (rec.get("marks") or {}).items() if int(f) not in set(parse_list(v))}
        else:
            sys.exit(f"unknown field {k}")
    rec["drop"] = [f for f in rec["drop"] if rec["in"] <= f <= rec["out"]]
    return rec


def range_arg(s, rec):
    """'24-30' → (24, 30); 'phase:<name>' → the phase's frames; 'all' → in..out."""
    if s == "all":
        return rec["in"], rec["out"]
    if s.startswith("phase:"):
        ph = next((p for p in rec["phases"] if p["name"] == s[6:]), None)
        if not ph:
            sys.exit(f"no phase {s[6:]}: {', '.join(p['name'] for p in rec['phases']) or 'none'}")
        return ph["from"], ph["to"]
    return parse_range(s)
