"""Export a character for a game: atlases + one JSON, engine-agnostic (format "recut-anim" 1).

    <name>.anim.json  {format, version, name, facing, fps (60), home, scale, atlases: [{file, w, h}],
                       frames: [{a, x, y, w, h}]          — a rectangle in an atlas
                       anims: {<anim>: {loop, next, ticks, group, links,
                               seq: [{f, t, x, y, move, phase, boxes, marks}]}}}
    <name>_0.webp …   atlases (or .png)
    index.html        a viewer: every animation played as the game will, boxes on/off

Everything is relative to the fighter: the point between the feet of the reference stance is (0, 0),
y goes down, pixels at this export's scale. A seq step shows frame `f` for `t` display ticks; draw
its rectangle with the top-left at fighter + (x, y). `move` [dx, dy]: how far the fighter moves when
the step begins (root motion; the sprite is already put back by the same amount). `boxes`:
{kind: [[x, y, w, h], …]} relative to the fighter on that step. `facing`: where the art looks —
mirror x (x → −x − w) to face the other way. A source frame used by several animations is stored once.

`home`: the base pose of the animation tree (tree.py) — where the character starts and what its
actions come back to through `next`. `links`: [{to, at, from: [[first step, last step], …], label}] — while the animation is on a step inside
`from`, the game may switch to `to`, starting on its step `at` (that step's `move` is not applied: the
fighter stays where it is). `label` names the event; when to take it is the game's. `marks`: names on
the step where a named frame shows (a contact, a footstep) — for sounds and effects. See links.py.
"""
import json
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .util import WORKERS, HERE, run, out, write_json, files
from .timing import ticks, runs, kept_frames
from .track import transform, root_path, need_track, align_take
from .boxes import boxes_at
from .media import key_screen, SCREENS

PAD = 2


def plan(ch, names, scale):
    """Every animation as steps over source frames; the frames each one needs (each once)."""
    needed, anims, recs = {}, {}, {}
    for name in names:
        rec = recs[name] = ch.anim(name)
        meta = ch.take(rec["take"])
        root = root_path(ch, rec)
        phase_of = {f: ph["name"] for ph in rec["phases"] for f in range(ph["from"], ph["to"] + 1)}
        seq, prev = [], root[kept_frames(rec)[0]]       # the first step moves nothing: chained parts meet
        for f, n in runs(ticks(rec, meta["fps"])):
            idx = needed.setdefault((rec["take"], f), len(needed))
            rx, ry = root[f]
            step = {"f": idx, "t": n, "src": f, "root": (rx * scale, ry * scale),
                    "move": [round((rx - prev[0]) * scale, 2), round((ry - prev[1]) * scale, 2)]}
            prev = (rx, ry)
            if f in phase_of:
                step["phase"] = phase_of[f]
            bx = {}
            for kind, r in boxes_at(rec, f):
                bx.setdefault(kind, []).append([round((r[0] - rx) * scale, 1), round((r[1] - ry) * scale, 1),
                                                round(r[2] * scale, 1), round(r[3] * scale, 1)])
            if bx:
                step["boxes"] = bx
            seq.append(step)
        if rec["loop"] and seq:                        # a loop's first step closes the cycle (taken on every
            last, first = seq[-1]["root"], seq[0]["root"]  # repeat, not on the start): it doesn't drift away
            seq[0]["move"] = [round(first[0] - last[0], 2), round(first[1] - last[1], 2)]
        anims[name] = {"loop": rec["loop"], "next": rec.get("next"), "group": ch.group_of(name),
                       "ticks": sum(s["t"] for s in seq), "seq": seq}
    from .links import export_parts                    # links and marks need every animation's steps
    export_parts(ch, recs, anims, {n: [st.pop("src") for st in a["seq"]] for n, a in anims.items()})
    return needed, anims


def render(ch, needed, scale, work, source):
    """Each needed frame scaled into the export and trimmed: [(png, x, y, w, h)] by index; x, y is the
    sprite's top-left relative to the fighter (before root motion)."""
    keyed = {}
    if source == "video":                              # lossless: key the source again, whole frames
        for take in sorted({t for t, _ in needed}):
            meta = ch.take(take)
            print(f"keying {take} again from its video…", flush=True)
            key_screen((ch.take_dir(take) / meta["source"]).resolve(), work / f"keyed_{take}",
                       meta["key"] if meta.get("key") in SCREENS else "auto")
            keyed[take] = work / f"keyed_{take}"
            if meta.get("fixes"):                      # the take's fixes, again on the whole frames
                from .fix import apply_all
                apply_all({i: keyed[take] / f"f_{i:03d}.png" for i in range(1, meta["frames"] + 1)}, meta["fixes"], (0, 0))
    res = [None] * len(needed)

    def one(item):
        (take, f), idx = item
        meta = ch.take(take)
        ox, oy, s = transform(meta)
        if take in keyed:
            src, x0, y0 = keyed[take] / f"f_{f:03d}.png", 0, 0
        else:
            src, x0, y0 = ch.frame(take, f), meta["crop"]["x"], meta["crop"]["y"]
        k = s * scale
        png = work / f"s_{idx:05d}.png"
        geo = out(["magick", str(src), "-filter", "Lanczos", "-resize", f"{100 * k:.4f}%", "-trim",
                   "-format", "%w %h %X %Y", "-write", "info:-", "+repage", str(png)]).split()
        w, h, tx, ty = int(geo[0]), int(geo[1]), int(geo[2]), int(geo[3])
        bx, by = (x0 - ox) * k, (y0 - oy) * k
        res[idx] = (png, round(bx + tx), round(by + ty), w, h)
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, needed.items()))
    return res


def pack(sizes, size):
    """Shelf packing, tallest first: [(page, x, y)] per sprite and the pages' sizes."""
    order = sorted(range(len(sizes)), key=lambda i: (-sizes[i][1], -sizes[i][0]))
    place, pages = [None] * len(sizes), []
    page, x, y, shelf, used_w = 0, 0, 0, 0, 0
    for i in order:
        w, h = sizes[i][0] + PAD, sizes[i][1] + PAD
        if w > size or h > size:
            raise SystemExit(f"a frame {sizes[i][0]}×{sizes[i][1]} is larger than the atlas {size}: lower --scale or raise --atlas")
        if x + w > size:
            x, y, shelf = 0, y + shelf, 0
        if y + h > size:
            pages.append((used_w, y + shelf))
            page, x, y, shelf, used_w = page + 1, 0, 0, 0, 0
        place[i] = (page, x, y)
        x += w
        shelf = max(shelf, h)
        used_w = max(used_w, x)
    pages.append((used_w, y + shelf))
    return place, [(max(4, (w + 3) // 4 * 4), max(4, (h + 3) // 4 * 4)) for w, h in pages]


def encode_args(fmt, quality):
    if fmt == "png":
        return ["-define", "png:compression-level=9"]
    if str(quality) == "lossless":
        return ["-define", "webp:lossless=true", "-define", "webp:method=6"]
    return ["-quality", str(quality), "-define", "webp:alpha-quality=100", "-define", "webp:method=6"]


def export(ch, dest=None, names=None, fmt=None, quality=None, scale=None, height=None, source="frames", atlas=None):
    cfg = ch.data["export"]
    fmt = fmt or cfg["format"]
    quality = quality or cfg["quality"]
    atlas = atlas or cfg["atlas"]
    names = names or ch.anims()
    if not names:
        raise SystemExit("no animations to export")
    dest = Path(dest or ch.dir / "export").resolve()
    for take in {ch.anim(n)["take"] for n in names} | {ch.ref()}:
        need_track(ch, take)
        if "align" not in ch.take(take):
            a = align_take(ch, take)
            print(f"lined up {take}: scale {a['scale']}, fit {a['fit']}")
    ref_h = ch.take(ch.ref())["track"]["bbox"][0][3]
    if height:
        scale = height / ref_h
    scale = scale or cfg.get("scale") or 0.5
    needed, anims = plan(ch, names, scale)
    dest.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="recut-export-"))
    try:
        sprites = render(ch, needed, scale, work, source)
        place, pages = pack([(s[3], s[4]) for s in sprites], atlas)
        ext = "png" if fmt == "png" else "webp"
        name = ch.name
        for old in files(dest, f"{name}_*.{ext}"):
            old.unlink()
        atlases = []
        for p, (pw, ph) in enumerate(pages):
            canvas = work / f"page_{p}.png"
            # PNG32: an empty transparent canvas would be saved as grey, and everything put on it after
            run(["magick", "-size", f"{pw}x{ph}", "xc:none", f"PNG32:{canvas}"])
            items = [i for i in range(len(sprites)) if place[i][0] == p]
            for b in range(0, len(items), 60):
                cmd = ["magick", str(canvas)]
                for i in items[b:b + 60]:
                    cmd += [str(sprites[i][0]), "-geometry", f"+{place[i][1]}+{place[i][2]}", "-composite"]
                run(cmd + [f"PNG32:{canvas}"])
            fname = f"{name}_{p}.{ext}"
            run(["magick", str(canvas), *encode_args(fmt, quality), str(dest / fname)])
            atlases.append({"file": fname, "w": pw, "h": ph})
        frames = [{"a": place[i][0], "x": place[i][1], "y": place[i][2], "w": sprites[i][3], "h": sprites[i][4]}
                  for i in range(len(sprites))]
        for a in anims.values():
            for st in a["seq"]:
                sp = sprites[st["f"]]
                rx, ry = st.pop("root")
                st["x"], st["y"] = round(sp[1] - rx), round(sp[2] - ry)
        from .tree import home
        data = {"format": "recut-anim", "version": 1, "name": name, "facing": ch.data["facing"], "fps": 60, "home": home(ch),
                "scale": round(scale, 5), "atlases": atlases, "frames": frames, "groups": ch.data["groups"],
                "anims": anims}
        write_json(dest / f"{name}.anim.json", data, indent=None)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    shutil.copyfile(HERE / "web" / "player.js", dest / "recut-player.js")
    (dest / "index.html").write_text((HERE / "web" / "viewer.html").read_text(encoding="utf-8")
                                     .replace("__DATA__", json.dumps(f"{name}.anim.json")), encoding="utf-8")
    size = sum((dest / a["file"]).stat().st_size for a in atlases)
    used = sum(f["w"] * f["h"] for f in frames)
    area = sum(a["w"] * a["h"] for a in atlases)
    return {"dir": dest, "anims": len(anims), "frames": len(frames), "steps": sum(len(a["seq"]) for a in anims.values()),
            "atlases": [(a["file"], a["w"], a["h"]) for a in atlases], "bytes": size,
            "fill": round(used / area, 2) if area else 0, "scale": scale}
