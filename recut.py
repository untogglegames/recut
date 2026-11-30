#!/usr/bin/env python3
"""Recut — turn a clip from a video generator into a game animation.

Agent-first: every step is a command and a JSON file; the page (`recut.py serve`) edits the same
recipe by hand. Standard Python 3.9+, ffmpeg and ImageMagick 7 (`magick`) on PATH.

    recut.py import  <video> <clip-dir> [--phases "windup:1-23,strike:24-30"] [--key magenta|none] [--keyed dir]
    recut.py show    <clip-dir>                 summary: frames, recipe, durations, motion hints
    recut.py sheet   <clip-dir> [--from A --to B --every K] [-o file.png]
    recut.py set     <clip-dir> in=17 out=70 drop=5,10-12 undrop=11 hold=30:4 \\
                                speed="1:2.5 22:2.5 24:1 30:1 32:2.5 72:2.5" phases="windup:1-23,..." loop=1
    recut.py preview <clip-dir> [-o file.mp4] [--loops 3] [--watch 0.5] [--bg 0x2a2a30]
    recut.py check   <clip-dir>                 errors → exit code 1
    recut.py ticks   <clip-dir>                 source frame for every display tick (JSON)
    recut.py list    [root]                     every clip under root
    recut.py serve   [root] [--port 9310]       the page: http://127.0.0.1:9310/

A clip is a folder:
    clip.json      written by import: source video, fps, frame count, crop, motion analysis
    recipe.json    the edit: in/out, dropped frames, holds, phases, speed curve, loop
    frames/        f_001.webp … — every source frame, background removed, one crop for all
    .recut/        work files (raw and keyed PNG, sheets, previews) — keep out of git

Frame numbers are always the source clip's (1…N), so editing never renumbers anything, and the same
recipe applies to an upscale of the same video (an upscaler without frame interpolation keeps the count).

Timing: the game runs in display ticks (60 a second). Each tick the position in the clip grows by
speed × clip_fps / 60; speed is a curve of [frame, multiplier] points (monotone spline in log speed).
×1 is the clip as shot; above display_fps / clip_fps (×2.5 for 24 fps) some frames are never shown.
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
DISPLAY_FPS = 60
PAD = 24
FONT = next((f for f in ("/System/Library/Fonts/Supplemental/Arial.ttf", "C:/Windows/Fonts/arial.ttf",
                         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf") if Path(f).exists()), None)
SKIP_DIRS = {".git", ".recut", "node_modules", "build", ".godot", "__pycache__"}


# ---------------------------------------------------------------- clip files
def clip_dir(path):
    return Path(path).resolve()


def load(path):
    d = clip_dir(path)
    if not (d / "clip.json").exists():
        sys.exit(f"no clip in {d}: run recut.py import first")
    meta = json.loads((d / "clip.json").read_text())
    rf = d / "recipe.json"
    rec = json.loads(rf.read_text()) if rf.exists() else default_recipe(meta["frames"])
    rec.setdefault("drop", [])
    rec.setdefault("hold", {})
    rec.setdefault("phases", [])
    rec.setdefault("loop", False)
    return d, meta, rec


def default_recipe(n):
    return {"in": 1, "out": n, "drop": [], "hold": {}, "phases": [], "speed": [[1, 1], [n, 1]], "loop": False}


def save_recipe(d, rec):
    (Path(d) / "recipe.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n")


def find_clips(root):
    root = Path(root).resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(n for n in dirnames if n not in SKIP_DIRS and not n.startswith("._"))
        if "clip.json" in filenames:
            yield Path(dirpath)
            dirnames[:] = []


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def frame(d, i):
    return Path(d) / "frames" / f"f_{i:03d}.webp"


def clear(folder, pattern):
    for f in Path(folder).glob(pattern):
        if not f.name.startswith("._"):
            f.unlink(missing_ok=True)


# ---------------------------------------------------------------- timing (same as web/timing.js)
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
    drop = set(rec.get("drop", []))
    return [f for f in range(rec["in"], rec["out"] + 1) if f not in drop]


def ticks(rec, clip_fps):
    """Source frame number for every display tick."""
    kept = kept_frames(rec)
    sp = spline(rec["speed"])
    hold = {int(k): int(v) for k, v in rec.get("hold", {}).items()}
    out, pos, step, last = [], 0.0, clip_fps / DISPLAY_FPS, None
    while pos < len(kept) and len(out) < 20000:
        i = int(pos)
        f = kept[i]
        out.append(f)
        if f != last:
            out += [f] * hold.get(f, 0)
            last = f
        x = f + (pos - i) * ((kept[i + 1] - f) if i + 1 < len(kept) else 1)
        pos += sp(x) * step
    return out


def summary(meta, rec):
    t = ticks(rec, meta["fps"])
    kept = kept_frames(rec)
    shown = set(t)
    phases = [{**ph,
               "sec": round(sum(1 for f in t if ph["from"] <= f <= ph["to"]) / DISPLAY_FPS, 3),
               "source_sec": round((ph["to"] - ph["from"] + 1) / meta["fps"], 3),
               "skipped": [f for f in kept if ph["from"] <= f <= ph["to"] and f not in shown]}
              for ph in rec.get("phases", [])]
    return {"ticks": len(t), "sec": round(len(t) / DISPLAY_FPS, 3),
            "source_sec": round(meta["frames"] / meta["fps"], 3),
            "kept": len(kept), "frames": meta["frames"],
            "skipped": [f for f in kept if f not in shown], "phases": phases}


# ---------------------------------------------------------------- background removal
def probe_fps(video):
    s = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                        "-of", "csv=p=0", str(video)], check=True, capture_output=True, text=True).stdout.strip()
    num, den = (s.split("/") + ["1"])[:2]
    return round(int(num) / int(den), 3)


def key_magenta(video, out, softness=0.85):
    """Cut a fighter off a magenta background without a pink rim.

    Per pixel: magenta-ness m = min(R,B) − G (background ~210, character ~0) gives alpha; the
    background share is un-mixed from edge pixels, C = (I − (1−a)·bg) / a; leftover pink spill
    (R and B both above G) is pressed down. Background colour = average of three corners of frame 1.
    """
    w, h = map(int, subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=width,height", "-of", "csv=p=0", str(video)],
                                   check=True, capture_output=True, text=True).stdout.strip().split(","))
    rgb = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    acc, n = [0, 0, 0], 0
    for x0, y0 in ((0, 0), (w - 40, 0), (0, h - 40)):
        for y in range(y0, y0 + 40):
            for x in range(x0, x0 + 40):
                j = (y * w + x) * 3
                acc[0] += rgb[j]; acc[1] += rgb[j + 1]; acc[2] += rgb[j + 2]
                n += 1
    br, bg, bb = (int(c / n) for c in acc)
    hi, lo = round((min(br, bb) - bg) * softness, 1), 25
    if hi <= lo + 10:
        sys.exit(f"background {br},{bg},{bb} is not magenta: use --key none")
    a = f"clip(({hi}-(min(r(X,Y),b(X,Y))-g(X,Y)))/({hi}-{lo}),0,1)"
    ur = f"clip((r(X,Y)-(1-{a})*{br})/max({a},0.02),0,255)"
    ug = f"clip((g(X,Y)-(1-{a})*{bg})/max({a},0.02),0,255)"
    ub = f"clip((b(X,Y)-(1-{a})*{bb})/max({a},0.02),0,255)"
    s = f"max(0,min({ur},{ub})-{ug})"
    out.mkdir(parents=True, exist_ok=True)
    clear(out, "f_*.png")
    run(["ffmpeg", "-v", "error", "-i", str(video), "-vf",
         f"format=gbrap,geq=r='{ur}-{s}':g='{ug}':b='{ub}-{s}':a='if(lt({a},0.06),0,255*{a})'",
         str(out / "f_%03d.png")])
    return [br, bg, bb]


# ---------------------------------------------------------------- motion analysis
def read_small(folder, n, width=160):
    """Frames shrunk and laid on mid grey, as luminance 0…255."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-start_number", "1", "-i", str(Path(folder) / "f_%03d.png"),
                          "-vf", f"scale={width}:-2:flags=area,format=rgba", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    size = len(raw) // n
    out = []
    for k in range(n):
        b = raw[k * size:(k + 1) * size]
        px = bytearray(size // 4)
        for j in range(0, size, 4):
            a = b[j + 3] / 255
            px[j // 4] = int((b[j] * 0.3 + b[j + 1] * 0.59 + b[j + 2] * 0.11) * a + 128 * (1 - a))
        out.append(px)
    return out


def diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) / 255


def analyse(small):
    n = len(small)
    motion = [0.0] + [diff(small[i - 1], small[i]) for i in range(1, n)]
    from_first = [diff(small[0], s) for s in small]
    from_last = [diff(small[-1], s) for s in small]
    ms = sorted(motion[1:])
    noise, med = ms[max(0, len(ms) // 10)], ms[len(ms) // 2]
    still = 1.6 * noise
    lead = 1                                          # quiet start: motion near noise and pose not moved away
    while lead < n and motion[lead] < still and from_first[lead] < 3 * still:
        lead += 1
    trail = n
    while trail > 1 and motion[trail - 1] < still and from_last[trail - 2] < 3 * still:
        trail -= 1
    slow, run_ = [], None                              # slow stretches: under a third of the median, 4+ frames
    for i in range(1, n):
        if motion[i] < med / 3:
            run_ = run_ or [i, i]
            run_[1] = i
        else:
            if run_ and run_[1] - run_[0] >= 3:
                slow.append([run_[0] + 1, run_[1] + 1])
            run_ = None
    if run_ and run_[1] - run_[0] >= 3:
        slow.append([run_[0] + 1, run_[1] + 1])
    best = max(range(1, max(2, n - 4)), key=lambda i: sum(motion[i:i + 5]))
    third = max(2, n // 3)
    loop = min(((i, j) for i in range(third) for j in range(n - third, n) if j - i >= n // 2),
               key=lambda ij: diff(small[ij[0]], small[ij[1]]))
    return {"motion": [round(v, 4) for v in motion], "from_first": [round(v, 4) for v in from_first],
            "noise": round(noise, 4), "median": round(med, 4),
            "suggest_in": lead, "suggest_out": trail, "slow": slow, "fastest": [best + 1, best + 5],
            "loop": {"from": loop[0] + 1, "to": loop[1] + 1, "diff": round(diff(small[loop[0]], small[loop[1]]), 4)},
            "seam_first_last": round(diff(small[0], small[-1]), 4)}


# ---------------------------------------------------------------- import
def cmd_import(a):
    video = Path(a.video).resolve()
    if not video.exists():
        sys.exit(f"no file {video}")
    d = clip_dir(a.clip)
    work = d / ".recut"
    raw, keyed = work / "raw", work / "keyed"
    raw.mkdir(parents=True, exist_ok=True)
    fps = probe_fps(video)
    clear(raw, "f_*.png")
    print("frames…", flush=True)
    run(["ffmpeg", "-v", "error", "-i", str(video), str(raw / "f_%03d.png")])
    n = len([f for f in raw.glob("f_*.png") if not f.name.startswith("._")])
    bg = None
    if a.keyed:
        src = Path(a.keyed)
        got = sorted(f for f in src.glob("f_*.png") if not f.name.startswith("._"))
        if len(got) != n:
            sys.exit(f"{src} has {len(got)} frames, the video {n}")
        keyed.mkdir(parents=True, exist_ok=True)
        clear(keyed, "f_*.png")
        for f in got:
            shutil.copy2(f, keyed / f.name)
    elif a.key == "none":
        keyed.mkdir(parents=True, exist_ok=True)
        clear(keyed, "f_*.png")
        for f in sorted(raw.glob("f_*.png")):
            if not f.name.startswith("._"):
                shutil.copy2(f, keyed / f.name)
    else:
        print("removing the background (≈2 min per 3 s of 720p)…", flush=True)
        bg = key_magenta(video, keyed)

    files = [str(keyed / f"f_{i:03d}.png") for i in range(1, n + 1)]
    bb = subprocess.run(["magick", *files, "-background", "none", "-flatten", "-alpha", "extract",
                         "-threshold", "5%", "-format", "%@ %w %h", "info:"],
                        check=True, capture_output=True, text=True).stdout.split()
    w, rest = bb[0].split("x", 1)
    h, x, y = rest.split("+")
    fw, fh = int(bb[1]), int(bb[2])
    x, y = max(0, int(x) - PAD), max(0, int(y) - PAD)
    w, h = min(fw - x, int(w) + 2 * PAD), min(fh - y, int(h) + 2 * PAD)
    (d / "frames").mkdir(parents=True, exist_ok=True)
    clear(d / "frames", "f_*.webp")
    print("frames for the page and the game…", flush=True)

    def webp(i):
        run(["magick", str(keyed / f"f_{i:03d}.png"), "-crop", f"{w}x{h}+{x}+{y}", "+repage",
             "-quality", "92", "-define", "webp:alpha-quality=100", "-define", "webp:method=6", str(frame(d, i))])
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(webp, range(1, n + 1)))

    print("motion…", flush=True)
    meta = {"source": os.path.relpath(video, d), "fps": fps, "frames": n, "size": [fw, fh],
            "crop": {"x": x, "y": y, "w": w, "h": h}, "key": "keyed-dir" if a.keyed else a.key,
            "background": bg, "analysis": analyse(read_small(keyed, n))}
    (d / "clip.json").write_text(json.dumps(meta, ensure_ascii=False) + "\n")
    if (d / "recipe.json").exists():
        print("recipe.json already there — left as is")
    else:
        rec = default_recipe(n)
        if a.phases:
            rec["phases"] = parse_phases(a.phases)
        save_recipe(d, rec)
    cmd_show(argparse.Namespace(clip=a.clip))
    print(f"\nsheet: {make_sheet(d, 1, n, 1 if n <= 96 else 2, work / 'sheet.png')}")


# ---------------------------------------------------------------- show / check / list
def fmt_sec(s):
    return f"{s:.2f} s"


def ranges(nums):
    nums, out, i = sorted(nums), [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ",".join(out)


def cmd_show(a):
    d, meta, rec = load(a.clip)
    s, an = summary(meta, rec), meta.get("analysis", {})
    print(f"{d.name}: {meta['frames']} frames, {meta['fps']:g} fps, {fmt_sec(s['source_sec'])} — {meta['source']}")
    print(f"recipe: frames {rec['in']}-{rec['out']}" + (f", dropped {ranges(rec['drop'])}" if rec["drop"] else "")
          + (", holds " + ",".join(f"{k}:{v}" for k, v in rec["hold"].items()) if rec["hold"] else "")
          + (", loops" if rec["loop"] else ""))
    print("speed: " + " ".join(f"{x:g}:{v:g}" for x, v in rec["speed"]))
    print(f"result: {fmt_sec(s['sec'])} ({s['ticks']} ticks at {DISPLAY_FPS} fps), shown {s['kept'] - len(s['skipped'])} of {s['kept']} frames"
          + (f", skipped {ranges(s['skipped'])}" if s["skipped"] else ""))
    for ph in s["phases"]:
        print(f"  {ph['name']:<10} {ph['from']}-{ph['to']}: {fmt_sec(ph['sec'])} (source {fmt_sec(ph['source_sec'])})"
              + (f", skipped {ranges(ph['skipped'])}" if ph["skipped"] else ""))
    if an:
        print("motion:")
        print(f"  quiet until frame {an['suggest_in']}, quiet from frame {an['suggest_out']} → in={an['suggest_in']} out={an['suggest_out']}")
        if an["slow"]:
            print("  slow: " + ", ".join(f"{x}-{y}" for x, y in an["slow"]))
        print(f"  fastest: {an['fastest'][0]}-{an['fastest'][1]}")
        print(f"  seam last↔first: {an['seam_first_last']:.3f}; best loop {an['loop']['from']}→{an['loop']['to']} ({an['loop']['diff']:.3f})  (under ~0.02 is invisible)")


def problems(d, meta, rec):
    n, err, warn = meta["frames"], [], []
    if not (1 <= rec["in"] < rec["out"] <= n):
        err.append(f"in/out outside 1..{n} or in >= out")
    for f in rec["drop"]:
        if not rec["in"] <= f <= rec["out"]:
            warn.append(f"dropped frame {f} is outside in/out anyway")
    xs = [x for x, _ in rec["speed"]]
    if len(xs) < 1 or xs != sorted(xs) or len(set(xs)) != len(xs):
        err.append("speed points are not in order")
    if any(not 0.05 <= v <= 20 for _, v in rec["speed"]):
        err.append("speed outside 0.05..20")
    last = None
    for ph in rec["phases"]:
        if ph["from"] > ph["to"]:
            err.append(f"phase {ph['name']}: starts after it ends")
        if last is not None and ph["from"] != last + 1:
            warn.append(f"phase {ph['name']} does not start right after the previous one ({last} → {ph['from']})")
        last = ph["to"]
    if not err:
        s = summary(meta, rec)
        if s["skipped"]:
            warn.append(f"frames {ranges(s['skipped'])} are never shown — speed above ×{DISPLAY_FPS / meta['fps']:g}")
    missing = [i for i in range(1, n + 1) if not frame(d, i).exists()]
    if missing:
        err.append(f"missing frames {ranges(missing)}")
    return err, warn


def cmd_check(a):
    d, meta, rec = load(a.clip)
    err, warn = problems(d, meta, rec)
    for e in err:
        print("ERROR:", e)
    for w in warn:
        print("warning:", w)
    if not err and not warn:
        print("ok")
    sys.exit(1 if err else 0)


def cmd_ticks(a):
    d, meta, rec = load(a.clip)
    print(json.dumps(ticks(rec, meta["fps"])))


def cmd_list(a):
    root = Path(a.root).resolve()
    for d in find_clips(root):
        _, meta, rec = load(d)
        s = summary(meta, rec)
        print(f"{d.relative_to(root).as_posix():<40} {meta['frames']:>4} frames  {fmt_sec(s['source_sec'])} → {fmt_sec(s['sec'])}")


# ---------------------------------------------------------------- set
def parse_list(s):
    out = []
    for part in s.replace(" ", "").split(","):
        if "-" in part:
            x, y = map(int, part.split("-"))
            out += range(x, y + 1)
        elif part:
            out.append(int(part))
    return out


def parse_phases(s):
    out = []
    for part in s.split(","):
        name, r = part.rsplit(":", 1)
        x, y = map(int, r.split("-"))
        out.append({"name": name.strip(), "from": x, "to": y})
    return out


def cmd_set(a):
    d, meta, rec = load(a.clip)
    for kv in a.pairs:
        k, v = kv.split("=", 1)
        if k in ("in", "out"):
            rec[k] = int(v)
        elif k == "drop":
            rec["drop"] = sorted(set(rec["drop"]) | set(parse_list(v)))
        elif k == "undrop":
            rec["drop"] = sorted(set(rec["drop"]) - set(parse_list(v)))
        elif k == "drop!":
            rec["drop"] = sorted(set(parse_list(v)))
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
            rec["phases"] = parse_phases(v)
        elif k == "loop":
            rec["loop"] = v.lower() not in ("0", "false", "no", "")
        else:
            sys.exit(f"unknown field {k}")
    err, warn = problems(d, meta, rec)
    if err:
        sys.exit("not saved: " + "; ".join(err))
    save_recipe(d, rec)
    for w in warn:
        print("warning:", w)
    cmd_show(argparse.Namespace(clip=a.clip))


# ---------------------------------------------------------------- sheet / preview
def make_sheet(d, first, last, every, out):
    d, meta, rec = load(d)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    kept = set(kept_frames(rec))
    tmp = d / ".recut" / "sheet_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    clear(tmp, "c_*.png")
    phase_of = {f: ph["name"] for ph in rec["phases"] for f in range(ph["from"], ph["to"] + 1)}
    motion = meta.get("analysis", {}).get("motion", [])
    mmax = max(motion[1:] or [1]) or 1
    font = ["-font", FONT] if FONT else []

    def cell(f):
        label = f"{f}" + (f" {phase_of[f]}" if f in phase_of else "") + ("" if f in kept else " — cut")
        bar = int(200 * motion[f - 1] / mmax) if f - 1 < len(motion) else 0
        run(["magick", str(frame(d, f)), "-resize", "200x200", "-background", "#2a2a30", "-gravity", "center",
             "-extent", "200x200", *(["-fill", "#00000099", "-draw", "rectangle 0,0 200,200"] if f not in kept else []),
             "-gravity", "north", "-background", "#17171b", "-splice", "0x22", *font, "-pointsize", "15",
             "-fill", "#e8e6e3" if f in kept else "#d65a4a", "-annotate", "+0+3", label,
             "-gravity", "south", "-background", "#17171b", "-splice", "0x8",
             "-fill", "#f0c674", "-draw", f"rectangle 0,223 {max(1, bar)},229", str(tmp / f"c_{f:03d}.png")])
    frames_ = list(range(first, last + 1, every))
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(cell, frames_))
    run(["magick", "montage", *(str(tmp / f"c_{f:03d}.png") for f in frames_), "-tile", "12x",
         "-geometry", "+2+2", *font, "-background", "#111", str(out)])
    return out


def cmd_sheet(a):
    d, meta, _ = load(a.clip)
    first, last = a.from_ or 1, a.to or meta["frames"]
    print(make_sheet(d, first, last, a.every, a.o or d / ".recut" / f"sheet_{first}-{last}.png"))


def cmd_preview(a):
    d, meta, rec = load(a.clip)
    t = ticks(rec, meta["fps"])
    seq = []
    for _ in range(a.loops):
        seq += t + ([] if rec["loop"] else [t[-1]] * (DISPLAY_FPS // 2))
    if a.watch != 1:
        seq = [f for f in seq for _ in range(round(1 / a.watch))]
    tmp = d / ".recut" / "preview_seq"
    tmp.mkdir(parents=True, exist_ok=True)
    clear(tmp, "s_*")
    for i, f in enumerate(seq, 1):
        os.symlink(frame(d, f), tmp / f"s_{i:05d}.webp")
    out = Path(a.o) if a.o else d / ".recut" / "preview.mp4"
    c = meta["crop"]
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         f"color=c={a.bg}:s={c['w'] + c['w'] % 2}x{c['h'] + c['h'] % 2}:r={DISPLAY_FPS}",
         "-framerate", str(DISPLAY_FPS), "-i", str(tmp / "s_%05d.webp"),
         "-filter_complex", "[0:v][1:v]overlay=shortest=1,format=yuv420p", "-c:v", "libx264", "-crf", "18", str(out)])
    print(f"{out}  ({fmt_sec(summary(meta, rec)['sec'])} × {a.loops}" + (f", slowed ×{a.watch:g}" if a.watch != 1 else "") + ")")


# ---------------------------------------------------------------- serve
def cmd_serve(a):
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse, parse_qs, unquote

    root = Path(a.root).resolve()
    web = HERE / "web"

    def clips():
        return {d.relative_to(root).as_posix(): d for d in find_clips(root)}

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_bytes(self, body, ctype, code=200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, code=200):
            self.send_bytes(json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", code)

        def do_GET(self):
            url = urlparse(self.path)
            path = unquote(url.path)
            if path in ("/", "/index.html"):
                return self.send_bytes((web / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/timing.js":
                return self.send_bytes((web / "timing.js").read_bytes(), "text/javascript; charset=utf-8")
            if path == "/api/clips":
                out = []
                for cid, d in clips().items():
                    _, meta, rec = load(d)
                    out.append({"id": cid, "meta": meta, "recipe": rec, "summary": summary(meta, rec)})
                return self.send_json({"root": str(root), "clips": out})
            if path.startswith("/frames/"):           # /frames/<clip id>/f_001.webp
                cid, _, name = path[len("/frames/"):].rpartition("/")
                d = clips().get(cid)
                if d and name.startswith("f_") and name.endswith(".webp") and "/" not in name:
                    f = d / "frames" / name
                    if f.exists():
                        return self.send_bytes(f.read_bytes(), "image/webp")
            return self.send_error(404)

        def do_POST(self):
            url = urlparse(self.path)
            if url.path != "/api/recipe":
                return self.send_error(404)
            cid = parse_qs(url.query).get("clip", [""])[0]
            d = clips().get(cid)
            if not d:
                return self.send_json({"error": "no such clip"}, 404)
            rec = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            _, meta, _ = load(d)
            err, warn = problems(d, meta, rec)
            if err:
                return self.send_json({"error": "; ".join(err)}, 400)
            save_recipe(d, rec)
            return self.send_json({"ok": True, "file": (d / "recipe.json").relative_to(root).as_posix(),
                                   "summary": summary(meta, rec), "warnings": warn})

    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"Recut: http://127.0.0.1:{a.port}/  (clips under {root})", flush=True)
    srv.serve_forever()


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(prog="recut.py", description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import", help="video → clip folder: frames, background removed, motion analysis")
    s.add_argument("video"); s.add_argument("clip")
    s.add_argument("--phases", help='"name:from-to,name:from-to"')
    s.add_argument("--key", choices=["magenta", "none"], default="magenta", help="background removal")
    s.add_argument("--keyed", help="take ready keyed frames (f_NNN.png) instead of keying")
    s.set_defaults(fn=cmd_import)
    for name, fn, h in (("show", cmd_show, "summary"), ("check", cmd_check, "problems; exit 1 on errors"),
                        ("ticks", cmd_ticks, "source frame per display tick")):
        s = sub.add_parser(name, help=h); s.add_argument("clip"); s.set_defaults(fn=fn)
    s = sub.add_parser("list", help="clips under a folder"); s.add_argument("root", nargs="?", default=".")
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser("set", help="edit the recipe"); s.add_argument("clip"); s.add_argument("pairs", nargs="+")
    s.set_defaults(fn=cmd_set)
    s = sub.add_parser("sheet", help="contact sheet with frame numbers, phases and motion")
    s.add_argument("clip"); s.add_argument("--from", dest="from_", type=int); s.add_argument("--to", type=int)
    s.add_argument("--every", type=int, default=1); s.add_argument("-o"); s.set_defaults(fn=cmd_sheet)
    s = sub.add_parser("preview", help="mp4 of the recipe at 60 fps")
    s.add_argument("clip"); s.add_argument("-o"); s.add_argument("--loops", type=int, default=3)
    s.add_argument("--watch", type=float, default=1, help="0.5 = half speed"); s.add_argument("--bg", default="0x2a2a30")
    s.set_defaults(fn=cmd_preview)
    s = sub.add_parser("serve", help="the page for editing by hand")
    s.add_argument("root", nargs="?", default="."); s.add_argument("--port", type=int, default=9310)
    s.set_defaults(fn=cmd_serve)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
