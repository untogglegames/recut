#!/usr/bin/env python3
"""Recut — clips from a video generator → a character's game animations.

Agent-first: every step is a command and a JSON file; the page (`recut.py serve`) edits the same files
by hand. Standard Python 3.9+, ffmpeg and ImageMagick 7 (`magick`) on PATH.

A character is a folder (see recutlib/model.py):
    character.json            name, facing, ref (the take whose first frame is the stance), home (the base
                              pose of the animation tree), groups, export
    takes/<take>/             one imported video: clip.json (analysis, track, align), frames/f_001.webp …
    anims/<anim>.json         a recipe over a take: in/out, drop, hold, phases, speed, loop, reverse,
                              root (none|x|y|xy), next, boxes, links, marks

    recut.py init     <char> [name=… facing=left|right ref=<take> scale=0.5 height=… format=webp|png quality=90|lossless atlas=2048]
    recut.py import   <video> <char> [--take NAME] [--anim NAME | --no-anim] [--key auto|magenta|green|blue|none] [--keyed DIR] [--phases …]
    recut.py screen   <picture> […]           which screen colour suits this character (before generating clips)
    recut.py loops    <char> <take> <A-B frames long> [--within A-B]   the cleanest cycles (a walk, a breath, a held pose)
    recut.py fix      <char> <take> [islands=A-B[:keep]] [erase=A-B:x,y,w,h] [grey=A-B:x,y,w,h[:hue-hue]]
                             [neutral=A-B:x,y,w,h[:keep %][:soft]]
                                             stray pieces off / a rectangle cleared / a hue made grey / colour toned down
    recut.py anim     <char> <anim> [take=<take>] in=17 out=70 drop=5,10-12 drop=repeats undrop=11 hold=30:4 \\
                                    speed="1:2.5 22:2.5 24:1 30:1" phases="windup:1-23,strike:24-30" loop=1 reverse=1 \\
                                    root=x next=<anim> group=<group>          (a new name needs take=)
                                    marks="28:contact 45:step" mark=50:swish unmark=45   (named frames for sounds, effects)
    recut.py link     <char> <anim> [<to> [at=auto|N] [from=auto|end|any|phase:<name>|A-B,C-D] [label=…] [del]] [--json] [--dry]
                                             where the pose lets the fighter go into <to>, and the frame to enter it
                                             at; no <to>: the links with their seams
    recut.py tree     <char> [home=<anim>] [add <anim> [label=…] [back=0] | cut <anim>] [--json]
                                             the animation tree: the base pose (idle), the actions that start from
                                             it (links from it), their parts (next, links out of loops), the way back
    recut.py show     <char> [<anim>]          the character (takes, animations, problems) or one animation
    recut.py check    <char> [<anim>] [--fast] errors → exit code 1; warnings for links whose pose jumps
    recut.py sheet    <char> <anim> [--marks] [--from A --to B --every K] [-o file.png]
    recut.py preview  <char> <anim> [-o file.mp4] [--loops 3] [--watch 0.5]
    recut.py track    <char> [<take> …]        silhouette box and feet per frame (import does it)
    recut.py align    <char> [<take>] [scale=… origin=x,y frame=K]   line takes up with the reference stance
    recut.py boxes    <char> <anim> [auto [body] [hit=24-30|phase:<name>] | add <kind> <range> x,y,w,h |
                                    key <#n> <frame> x,y,w,h | span <#n> <range> | del <#n|kind>]
    recut.py export   <char> [-o dir] [--anims a,b] [--format webp|png] [--quality 90|lossless]
                             [--scale 0.5 | --height 360] [--from frames|video] [--atlas 2048]
    recut.py ticks    <char> <anim>            source frame for every display tick (JSON)
    recut.py list     [root]                   every character and animation under a folder
    recut.py clean    [root]                   delete work files (.recut/raw, keyed, previews)
    recut.py migrate  <old-clips-dir> <char>   clip folders of Recut 1 → takes + animations
    recut.py serve    [root] [--port 9310]     the page: http://127.0.0.1:9310/

Frame numbers are always the source video's (1…N): editing never renumbers anything, and a recipe fits
an upscale of the same video. Character space: the reference stance's feet are (0, 0), one unit is a
pixel of the reference take, y down — boxes are given in it.
"""
import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from recutlib.util import read_json, write_json, files, ranges, fmt_sec, truthy, parse_range, SKIP_DIRS  # noqa: E402
from recutlib.timing import DISPLAY_FPS, ticks, summary  # noqa: E402
from recutlib.model import (Character, default_anim, find_characters, problems, apply_pairs, range_arg,  # noqa: E402
                            NAME)
from recutlib import media, track, boxes as bx, sheet, export, links  # noqa: E402


def char(a):
    return Character(a.char)


# ---------------------------------------------------------------- init / import / anim
def cmd_init(a):
    ch = Character(a.char, create=True)
    for kv in a.pairs:
        k, v = kv.split("=", 1)
        if k in ("name", "facing", "ref"):
            if k == "facing" and v not in ("left", "right"):
                sys.exit("facing is left or right")
            ch.data[k] = v
        elif k in ("scale", "height", "atlas"):
            ch.data["export"][k] = float(v) if k == "scale" else int(v)
            if k == "height":
                ch.data["export"].pop("scale", None)
        elif k in ("format", "quality"):
            ch.data["export"][k] = v if k == "format" or v == "lossless" else int(v)
        else:
            sys.exit(f"unknown field {k}")
    ch.save()
    print(f"{ch.dir / 'character.json'}: {ch.data}")


def cmd_import(a):
    ch = Character(a.char, create=True)
    video = Path(a.video)
    take = a.take or video.stem
    if not NAME.match(take):
        sys.exit(f"a take name is letters, digits, _ . - : {take!r}")
    old = ch.take(take).get("fixes", []) if take in ch.takes() else []
    meta = media.import_take(video, ch.take_dir(take), key=a.key, keyed_from=a.keyed, keep_work=a.keep_work, fixes=old)
    if old:                                            # a take imported again keeps its fixes (done before encoding)
        meta["fixes"] = old
        print(f"fixes done: {len(old)}")
    ch.save_take(take, meta)
    print("tracking…", flush=True)
    track.track_take(ch, take)
    if not ch.data.get("ref"):
        ch.data["ref"] = take
        ch.save()
        print(f"{take} is the reference stance (its first frame); change it with recut.py init {a.char} ref=<take>")
    al = track.align_take(ch, take)
    print(f"lined up with {ch.ref()}: scale {al['scale']}, fit {al['fit']}" + ("  ← low: look at the sheet with --marks" if al["fit"] < 0.85 else ""))
    anim = None if a.no_anim else (a.anim or take)
    if anim:
        if (ch.dir / "anims" / f"{anim}.json").exists():
            print(f"anims/{anim}.json already there — left as is")
        else:
            rec = default_anim(take, meta["frames"])
            if a.phases:
                apply_pairs(ch, anim, rec, [f"phases={a.phases}"])
            ch.save_anim(anim, rec)
        show_anim(ch, anim)
    d = ch.take_dir(take) / ".recut"
    rec = ch.anim(anim) if anim else default_anim(take, meta["frames"])
    print(f"\nsheet: {sheet.make_sheet(ch, rec, 1, meta['frames'], 1 if meta['frames'] <= 96 else 2, d / 'sheet.png', marks=True)}")


def cmd_anim(a):
    ch = char(a)
    f = ch.dir / "anims" / f"{a.anim}.json"
    pairs = list(a.pairs)
    if f.exists():
        rec = ch.anim(a.anim)
    else:
        take = next((p.split("=", 1)[1] for p in pairs if p.startswith("take=")), None)
        if not take:
            sys.exit(f"a new animation needs take=<one of: {', '.join(ch.takes())}>")
        pairs = [p for p in pairs if not p.startswith("take=")]
        rec = default_anim(take, ch.take(take)["frames"])
    new = next((p.split("=", 1)[1] for p in pairs if p.startswith("name=")), a.anim)
    pairs = [p for p in pairs if not p.startswith("name=")]
    apply_pairs(ch, a.anim, rec, pairs)
    err, warn = problems(ch, rec)
    if err:
        sys.exit("not saved: " + "; ".join(err))
    if new != a.anim:                                  # rename: the file, the group, every `next` pointing here
        if (ch.dir / "anims" / f"{new}.json").exists():
            sys.exit(f"anims/{new}.json exists")
        g = ch.group_of(a.anim)
        ch.set_group(a.anim, None)
        ch.set_group(new, g)
        if ch.data.get("home") == a.anim:                # the base pose of the tree keeps its place
            ch.data["home"] = new
        for other in ch.anims():
            o = ch.anim(other)
            hit = o.get("next") == a.anim or any(ln.get("to") == a.anim for ln in o.get("links") or [])
            if hit:
                if o.get("next") == a.anim:
                    o["next"] = new
                for ln in o.get("links") or []:
                    if ln.get("to") == a.anim:
                        ln["to"] = new
                ch.save_anim(other, o)
        f.unlink(missing_ok=True)
    ch.save_anim(new, rec)
    ch.save()
    for w in warn:
        print("warning:", w)
    show_anim(ch, new)


# ---------------------------------------------------------------- show / check / list
def show_anim(ch, name):
    rec = ch.anim(name)
    meta = ch.take(rec["take"])
    s, an = summary(meta, rec), meta.get("analysis", {})
    print(f"{name}: take {rec['take']} — {meta['frames']} frames, {meta['fps']:g} fps, {fmt_sec(s['source_sec'])}"
          + (f", group {ch.group_of(name)}" if ch.group_of(name) else ""))
    print(f"recipe: frames {rec['in']}-{rec['out']}" + (f", dropped {ranges(rec['drop'])}" if rec["drop"] else "")
          + (", holds " + ",".join(f"{k}:{v}" for k, v in rec["hold"].items()) if rec["hold"] else "")
          + (", backwards" if rec.get("reverse") else "") + (", loops" if rec["loop"] else "")
          + (f", root {rec['root']}" if rec.get("root", "none") != "none" else "")
          + (f", then {rec['next']}" if rec.get("next") else ""))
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
        if s["repeats"]:
            print(f"  repeats (a frame drawn twice, 12 fps inside 24): {ranges(s['repeats'])} → drop=repeats")
        print(f"  seam last↔first: {an['seam_first_last']:.3f}; best loop {an['loop']['from']}→{an['loop']['to']} ({an['loop']['diff']:.3f})  (under ~0.02 is invisible)")
    note = track.travel_note(ch, rec)
    if note:
        print(f"  feet: {note}")
    if rec.get("boxes"):
        print("boxes (character space: feet at 0,0, y down):")
        print("\n".join(bx.describe(rec)))
    if rec.get("links") or rec.get("marks"):
        print("links (seams: recut.py link <char> <anim>):")
        print("\n".join(links.describe(ch, rec, with_fit=False)))


def show_character(ch):
    print(f"{ch.name} ({ch.dir}) — faces {ch.data['facing']}, reference stance: {ch.ref()}, "
          f"export {ch.data['export']}")
    print("takes:")
    for t in ch.takes():
        m = ch.take(t)
        al = m.get("align")
        print(f"  {t:<28} {m['frames']:>4} frames {m['fps']:g} fps"
              + (f"  scale {al['scale']:<6} fit {al['fit']}" if al else "  not lined up")
              + ("" if "track" in m else "  no track"))
    names = ch.anims()
    grouped = {}
    for n in names:
        grouped.setdefault(ch.group_of(n) or "—", []).append(n)
    print("animations:")
    bad = 0
    for g, ns in grouped.items():
        print(f"  {g}")
        for n in ns:
            rec = ch.anim(n)
            s = summary(ch.take(rec["take"]), rec)
            err, warn = problems(ch, rec)
            bad += bool(err)
            kinds = ",".join(sorted({b["kind"] for b in rec.get("boxes", [])}))
            print(f"    {n:<24} {fmt_sec(s['sec']):>7}" + (" ↻" if rec["loop"] else "  ")
                  + f"  {rec['take']}" + (f" → {rec['next']}" if rec.get("next") else "")
                  + (f"  root {rec['root']}" if rec.get("root", "none") != "none" else "")
                  + (f"  boxes {kinds}" if kinds else "")
                  + ("  ERROR: " + "; ".join(err) if err else "") + ("  (" + "; ".join(warn) + ")" if warn else ""))
    return bad


def cmd_show(a):
    ch = char(a)
    if a.anim:
        show_anim(ch, a.anim)
    else:
        show_character(ch)


def cmd_check(a):
    ch = char(a)
    names = [a.anim] if a.anim else ch.anims()
    bad = 0
    for n in names:
        err, warn = problems(ch, ch.anim(n))
        for e in err:
            print(f"ERROR {n}: {e}")
        for w in warn:
            print(f"warning {n}: {w}")
        bad += bool(err)
        if not err and not a.fast:                     # links: does the pose jump where they are taken?
            rec = ch.anim(n)
            for i, ln in enumerate(rec.get("links") or [], 1):
                if ln["to"] not in ch.anims():
                    continue
                s = links.suggest(ch, rec, ln["to"], at=ln["at"], spec=ln.get("from"))
                jumps = [f for f, d in s["per"].items() if d > links.JUMP]
                if jumps:
                    best = links.suggest(ch, rec, ln["to"], spec=ln.get("from"))
                    print(f"warning {n}: link #{i} → {ln['to']} jumps on {ranges(jumps)} (worst {s['fit']:.3f})"
                          + (f" — at={best['at']} gives {best['fit']:.3f}: recut.py link {a.char} {n} {ln['to']} at={best['at']}"
                             if best["fit"] < s["fit"] - 0.005 else "")
                          + f" — or keep only the clean frames: recut.py link {a.char} {n} {ln['to']} at={ln['at']} from=auto")
    if not a.anim:
        from recutlib import tree
        for w in tree.problems(ch):
            print(f"warning tree: {w}")
    for t in ch.takes():
        al = ch.take(t).get("align")
        if al and al["fit"] < 0.85:
            print(f"warning take {t}: lines up with the stance poorly (fit {al['fit']}) — recut.py sheet --marks, or align it by hand")
    if not bad:
        print("ok")
    sys.exit(1 if bad else 0)


def cmd_list(a):
    root = Path(a.root).resolve()
    for d in find_characters(root):
        ch = Character(d)
        print(f"{d.relative_to(root).as_posix() or '.'}: {ch.name}, {len(ch.takes())} takes")
        for n in ch.anims():
            rec = ch.anim(n)
            s = summary(ch.take(rec["take"]), rec)
            print(f"  {n:<26} {fmt_sec(s['source_sec'])} → {fmt_sec(s['sec'])}")


def cmd_ticks(a):
    import json
    ch = char(a)
    rec = ch.anim(a.anim)
    print(json.dumps(ticks(rec, ch.take(rec["take"])["fps"])))


# ---------------------------------------------------------------- pictures
def cmd_sheet(a):
    ch = char(a)
    rec = ch.anim(a.anim)
    meta = ch.take(rec["take"])
    first, last = a.from_ or 1, a.to or meta["frames"]
    dest = a.o or ch.take_dir(rec["take"]) / ".recut" / f"sheet_{a.anim}_{first}-{last}.png"
    print(sheet.make_sheet(ch, rec, first, last, a.every, dest, marks=a.marks))


def cmd_preview(a):
    ch = char(a)
    rec = ch.anim(a.anim)
    print(sheet.make_preview(ch, rec, a.o or ch.take_dir(rec["take"]) / ".recut" / f"preview_{a.anim}.mp4",
                             a.loops, a.watch, a.bg))


# ---------------------------------------------------------------- track / align / boxes
def cmd_track(a):
    ch = char(a)
    for t in a.takes or ch.takes():
        track.track_take(ch, t)
        print(f"{t}: tracked")
    for t in a.takes or ch.takes():
        al = track.align_take(ch, t)
        print(f"{t}: scale {al['scale']}, fit {al['fit']}")


def cmd_align(a):
    ch = char(a)
    if not a.take:
        for t in ch.takes():
            al = track.align_take(ch, t)
            print(f"{t:<28} scale {al['scale']:<7} origin {al['origin']}  fit {al['fit']}")
        return
    kw = {}
    for kv in a.pairs:
        k, v = kv.split("=", 1)
        if k == "scale":
            kw["scale"] = float(v)
        elif k == "origin":
            kw["origin"] = [float(x) for x in v.split(",")]
        elif k == "frame":
            kw["frame"] = int(v)
        else:
            sys.exit(f"unknown field {k}")
    al = track.align_take(ch, a.take, **kw)
    print(f"{a.take}: scale {al['scale']}, origin {al['origin']}, fit {al['fit']}" + ("" if al["auto"] else " (by hand)"))


def cmd_boxes(a):
    ch = char(a)
    rec = ch.anim(a.anim)
    args = list(a.args)
    if args:
        op = args.pop(0)
        if op == "auto":
            hit = next((range_arg(x.split("=", 1)[1], rec) for x in args if x.startswith("hit=")), None)
            body = "body" in args or not hit or "body=1" in args
            track.need_track(ch, rec["take"])
            bx.auto(ch, rec, body=body, hit=hit)
        elif op == "add":
            kind, rng, r = args[0], range_arg(args[1], rec), [float(x) for x in args[2].split(",")]
            rec.setdefault("boxes", []).append({"kind": kind, "from": rng[0], "to": rng[1], "keys": {str(rng[0]): r}})
        elif op in ("key", "span", "del"):
            b = bx.pick(rec, args[0])
            if not b:
                sys.exit(f"no box {args[0]}")
            if op == "key":
                b["keys"][str(int(args[1]))] = [float(x) for x in args[2].split(",")]
                b["from"], b["to"] = min(b["from"], int(args[1])), max(b["to"], int(args[1]))
            elif op == "span":
                b["from"], b["to"] = range_arg(args[1], rec)
            else:
                rec["boxes"] = [x for x in rec["boxes"] if x is not b]
        else:
            sys.exit(f"unknown: boxes {op}")
        err, _ = problems(ch, rec)
        if err:
            sys.exit("not saved: " + "; ".join(err))
        ch.save_anim(a.anim, rec)
    print("\n".join(bx.describe(rec)) or "no boxes")


# ---------------------------------------------------------------- export / clean / migrate
def cmd_export(a):
    ch = char(a)
    names = a.anims.split(",") if a.anims else None
    r = export.export(ch, a.o, names, a.format, a.quality, a.scale, a.height, a.source, a.atlas)
    print(f"{r['dir']}: {r['anims']} animations, {r['frames']} frames in "
          + ", ".join(f"{f} {w}×{h}" for f, w, h in r["atlases"])
          + f" ({r['bytes'] / 1024:.0f} KB, atlas fill {r['fill']:.0%}), scale {r['scale']:.3f}")
    try:
        where = Path(r["dir"]).relative_to(Path.cwd()).as_posix()
        print(f"look: recut.py serve (here), then http://127.0.0.1:9310/files/{where}/index.html")
    except ValueError:
        print("look: recut.py serve <a folder above it>, then /files/<path from there>/index.html")


def cmd_clean(a):
    root = Path(a.root).resolve()
    freed = 0
    for w in root.rglob(".recut"):
        if any(p in SKIP_DIRS - {".recut"} for p in w.parts):
            continue
        for sub in ("raw", "keyed", "preview_seq", "sheet_tmp"):
            d = w / sub
            if d.exists():
                freed += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                shutil.rmtree(d, ignore_errors=True)
    print(f"freed {freed / 2**20:.0f} MB")


def cmd_migrate(a):
    """Recut 1 kept one clip folder per animation (clip.json + recipe.json + frames/; a fork copied
    the frames). Each original becomes a take, each folder an animation; forks lose their copies."""
    old = Path(a.old).resolve()
    ch = Character(a.char, create=True)
    dirs = [p for p in sorted(old.iterdir()) if (p / "clip.json").exists()]
    origin = {}
    for p in dirs:
        meta = read_json(p / "clip.json")
        origin[p.name] = Path(meta["forked_from"]).name if meta.get("forked_from") else p.name
    for p in dirs:                                    # originals first: they become takes
        if origin[p.name] != p.name:
            continue
        dest = ch.take_dir(p.name)
        if dest.exists():
            sys.exit(f"{dest} exists")
        dest.parent.mkdir(parents=True, exist_ok=True)
        rec = read_json(p / "recipe.json") if (p / "recipe.json").exists() else None
        shutil.move(str(p), str(dest))
        (dest / "recipe.json").unlink(missing_ok=True)
        meta = read_json(dest / "clip.json")
        meta["source"] = Path(str(Path(meta["source"].replace("\\", "/")))).as_posix()
        meta["source"] = _rebase(meta["source"], old / p.name, dest)
        write_json(dest / "clip.json", meta, indent=None)
        ch._takes.pop(p.name, None)
        if rec is not None:
            ch.save_anim(p.name, {**default_anim(p.name, meta["frames"]), **rec, "take": p.name})
        print(f"take {p.name}" + (f" + animation {p.name}" if rec is not None else ""))
    for p in dirs:                                    # forks: only their recipe stays
        if origin[p.name] == p.name or not p.exists():
            continue
        take = origin[p.name]
        rec = read_json(p / "recipe.json")
        ch.save_anim(p.name, {**default_anim(take, ch.take(take)["frames"]), **rec, "take": take})
        shutil.rmtree(p)
        print(f"animation {p.name} over take {take}")
    if not ch.data.get("ref") and ch.takes():
        ch.data["ref"] = ch.takes()[0]
    ch.save()
    for t in ch.takes():
        track.track_take(ch, t)
    for t in ch.takes():
        al = track.align_take(ch, t)
        print(f"{t}: scale {al['scale']}, fit {al['fit']}")
    for junk in old.glob("._*"):                      # what macOS leaves on an exFAT drive
        junk.unlink(missing_ok=True)
    try:
        old.rmdir()
    except OSError:
        pass


def _rebase(source, old_dir, new_dir):
    """A source path relative to the old folder → relative to the new one."""
    import os
    return Path(os.path.relpath((old_dir / source).resolve(), new_dir)).as_posix()


def cmd_fix(a):
    """Fixes on a take's frames: islands=A-B[:keep] erases what isn't joined to the character,
    erase=A-B:x,y,w,h clears a rectangle, grey=A-B:x,y,w,h[:hue-hue] turns a hue grey,
    neutral=A-B:x,y,w,h[:keep][:soft] tones colour down (source pixels); unfix=N[,M] takes fixes off.
    The take is imported again with all its fixes, done on the lossless keyed frames before they are
    encoded once — fixes never pile up compression. No fixes given: list them."""
    ch = char(a)
    meta = ch.take(a.take)
    fixes = list(meta.get("fixes", []))
    for kv in a.pairs:
        k, v = kv.split("=", 1)
        if k == "unfix":
            gone = {int(x) for x in v.split(",")}
            fixes = [fx for i, fx in enumerate(fixes, 1) if i not in gone]
            continue
        if k == "grade":                               # grade=A-B[:ref frame]
            rng, _, ref = v.partition(":")
            f0, f1 = parse_range(rng)
            fixes.append({"type": "grade", "from": f0, "to": f1, "ref": int(ref or f0)})
            continue
        if k == "islands":
            rng, _, keep = v.partition(":")
            f0, f1 = parse_range(rng)
            fx = {"type": "islands", "from": f0, "to": f1, "keep": float(keep or 0.15)}
        elif k in ("erase", "grey", "neutral"):
            rng, rect, *more = v.split(":")
            f0, f1 = parse_range(rng)
            fx = {"type": k, "from": f0, "to": f1, "rect": [float(x) for x in rect.split(",")]}
            if k == "grey" and more:                   # a hue range in degrees: 40-120 (olive), 280-15 (pink)
                fx["hue"] = [float(x) for x in more[0].split("-")]
            if k == "neutral":                         # neutral=A-B:x,y,w,h[:keep %][:soft — see-through only]
                fx["keep"] = float(more[0]) if more and more[0] else 25
                fx["soft"] = len(more) > 1 and more[1] == "soft"
        else:
            sys.exit(f"unknown fix {k}: islands, erase, grey, neutral or unfix")
        fixes.append(fx)
    if a.pairs:
        meta["fixes"] = fixes
        ch.save_take(a.take, meta)
        video = (ch.take_dir(a.take) / meta["source"]).resolve()
        print(f"importing {a.take} again with {len(fixes)} fixes…", flush=True)
        cmd_import(argparse.Namespace(video=str(video), char=a.char, take=a.take, anim=None, no_anim=True, phases=None,
                                      key=meta.get("key") if meta.get("key") in media.SCREENS else "auto",
                                      keyed=None, keep_work=False))
    for i, fx in enumerate(fixes, 1):
        print(f"  #{i} {fx['type']} frames {fx['from']}-{fx['to']}"
              + (f" rect {fx['rect']}" if "rect" in fx else "") + (f" keep {fx['keep']}" if "keep" in fx else "")
              + (" see-through only" if fx.get("soft") else "") + (f" hue {fx['hue']}" if "hue" in fx else ""))
    if not fixes:
        print("no fixes")


def cmd_loops(a):
    """The cleanest cycles of a length inside a take: for a walk (two steps), a breath, a pose to hold."""
    from recutlib.loops import best_loops
    ch = char(a)
    lo, hi = parse_range(a.length)
    first, last = parse_range(a.within) if a.within else (1, None)
    for d, x, y in best_loops(ch, a.take, lo, hi, first, last):
        print(f"  in={x} out={y - 1} loop=1   ({y - x} frames, {(y - x) / ch.take(a.take)['fps']:.2f} s; seam {d:.3f}"
              + (" — invisible)" if d < 0.02 else ")"))


def cmd_link(a):
    """Links (recutlib/links.py): with no target, list them with their seams; with one, add or change
    the link to it (at/from "auto": found from the poses), or delete it."""
    import json
    ch = char(a)
    rec = ch.anim(a.anim)
    rec.setdefault("links", [])
    if not a.to:
        if a.json:
            res = [{**ln, **{k: v for k, v in links.suggest(ch, rec, ln["to"], at=ln["at"], spec=ln.get("from")).items()
                              if k in ("fit", "mean", "per")}} for ln in rec["links"] if ln["to"] in ch.anims()]
            print(json.dumps({"anim": a.anim, "next": rec.get("next"), "links": res, "marks": rec.get("marks") or {},
                              "tol": links.TOL}, ensure_ascii=False))
        else:
            print("\n".join(links.describe(ch, rec)) or f"no links: recut.py link {a.char} {a.anim} <to> [at=auto] [from=auto]")
        return
    kv = dict(p.split("=", 1) for p in a.pairs if "=" in p)
    flags = [p for p in a.pairs if "=" not in p]
    unknown = set(kv) - {"at", "from", "label", "tol"} | set(flags) - {"del"}
    if unknown:
        sys.exit(f"unknown: {', '.join(sorted(unknown))} — at=auto|N from=auto|end|any|phase:<name>|A-B,C-D label=… tol=0.06, or del")
    if a.to not in ch.anims():
        sys.exit(f"no animation {a.to}: {', '.join(ch.anims())}")
    same = [ln for ln in rec["links"] if ln["to"] == a.to and ("label" not in kv or ln.get("label") == kv["label"])]
    if len(same) > 1:
        sys.exit(f"{len(same)} links to {a.to}: say which with label=…")
    old = same[0] if same else None
    if "del" in flags:
        if not old:
            sys.exit(f"no link to {a.to}")
        rec["links"].remove(old)
        ch.save_anim(a.anim, rec)
        print(f"deleted the link {a.anim} → {a.to}")
        return
    at = kv.get("at", str(old["at"]) if old else "auto")
    spec = kv.get("from", (old.get("from") or "any") if old else "auto")
    s = links.suggest(ch, rec, a.to, at=None if at == "auto" else int(at), spec=None if spec == "any" else spec,
                      tol=float(kv.get("tol", links.TOL)))
    ln = {"to": a.to, "at": s["at"]}
    if s["from"]:
        ln["from"] = s["from"]
    label = kv.get("label", old.get("label") if old else None)
    if label:
        ln["label"] = label
    if old:
        rec["links"][rec["links"].index(old)] = ln
    else:
        rec["links"].append(ln)
    err, warn = problems(ch, rec)
    if err:
        sys.exit("not saved: " + "; ".join(err))
    if not a.dry:
        ch.save_anim(a.anim, rec)
    if a.json:
        print(json.dumps({**ln, "fit": s["fit"], "mean": s["mean"], "per": s["per"], "alternatives": s["alternatives"],
                          "note": s["note"], "saved": not a.dry}, ensure_ascii=False))
        return
    n = len(s["per"])
    print(f"{a.anim} → {a.to}: at {s['at']}, from {s['from'] or 'any frame'} ({n} frame{'s' if n != 1 else ''}), "
          f"worst {s['fit']:.3f} ({links.level(s['fit'])}), mean {s['mean']:.3f}"
          + ("" if s["fit"] <= links.JUMP else f"  ← over {links.JUMP}: the pose jumps"))
    if s["note"]:
        print("  " + s["note"])
    alts = [x for x in s["alternatives"] if x[1] != s["at"]][:3]
    if alts:
        print("  other entry frames: " + ", ".join(f"at={g} ({d:.3f})" for d, g in alts))
    for w in warn:
        print("warning:", w)
    print("not saved (--dry)" if a.dry else f"saved anims/{a.anim}.json")


def cmd_tree(a):
    """The animation tree (recutlib/tree.py): the base pose, what starts from it, how each action goes
    on and comes back. home=<anim> sets the base pose; add <anim> [label=…] [back=0] starts one from it;
    cut <anim> stops that."""
    import json
    from recutlib import tree
    ch = char(a)
    args = list(a.args)
    kv = dict(x.split("=", 1) for x in args if "=" in x)
    words = [x for x in args if "=" not in x]
    if "home" in kv:
        tree.set_home(ch, kv.pop("home"))
        print(f"base pose: {ch.data['home']}")
    if words:
        op, *rest = words
        if op not in ("add", "cut") or len(rest) != 1:
            sys.exit("tree <char> [home=<anim>] [add <anim> [label=…] [back=0] | cut <anim>] [--json]")
        said = tree.add(ch, rest[0], label=kv.get("label"), back=truthy(kv.get("back", "1"))) if op == "add" else tree.cut(ch, rest[0])
        print("\n".join(said))
    if a.json:
        print(json.dumps({**tree.build(ch), "warnings": tree.problems(ch)}, ensure_ascii=False))
    else:
        print("\n".join(tree.describe(ch)))


def cmd_screen(a):
    """Before generating: which screen colour this character's palette leaves alone."""
    for path in a.pictures:
        r = media.screen_report(path)
        print(f"{path}: {r['pixels']} character pixels" + (f", on a {r['background']} background" if r["background"] else ""))
        rank = sorted(r["screens"].items(), key=lambda kv: (kv[1]["see_through"] * 20 + kv[1]["tinted"]))
        for name, v in rank:
            note = "  (its own background: pockets of it count — a picture on another colour tells better)" if name == r["background"] else ""
            print(f"  {name:<8} see-through {100 * v['see_through']:6.2f}%   near it {100 * v['tinted']:6.2f}%{note}")
        print(f"  → {rank[0][0]}")


def cmd_serve(a):
    from recutlib.serve import serve
    serve(a.root, a.port)


# ---------------------------------------------------------------- main
def main():
    for stream in (sys.stdout, sys.stderr):                # a Windows pipe defaults to the ANSI code page
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="recut.py", description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def p(name, fn, help_, *args):
        s = sub.add_parser(name, help=help_)
        for x in args:
            s.add_argument(x) if not x.endswith("?") else s.add_argument(x[:-1], nargs="?")
        s.set_defaults(fn=fn)
        return s

    s = p("init", cmd_init, "create or set up a character", "char"); s.add_argument("pairs", nargs="*")
    s = p("import", cmd_import, "video → a take (+ an animation over it)", "video", "char")
    s.add_argument("--take"); s.add_argument("--anim"); s.add_argument("--no-anim", action="store_true")
    s.add_argument("--phases", help='"name:from-to,name:from-to"')
    s.add_argument("--key", choices=["auto", "magenta", "green", "blue", "none"], default="auto",
                   help="the screen colour (auto: by the corners), or none to keep the background")
    s.add_argument("--keyed", help="ready keyed frames (f_NNN.png) instead of keying")
    s.add_argument("--keep-work", action="store_true", help="keep the raw and keyed PNGs in .recut/")
    s = p("anim", cmd_anim, "create or edit an animation", "char", "anim"); s.add_argument("pairs", nargs="*")
    p("show", cmd_show, "the character, or one animation", "char", "anim?")
    s = p("check", cmd_check, "problems; exit 1 on errors", "char", "anim?")
    s.add_argument("--fast", action="store_true", help="skip the link seams (they read the frames)")
    s = p("tree", cmd_tree, "the animation tree: the base pose and what starts from it", "char")
    s.add_argument("args", nargs="*"); s.add_argument("--json", action="store_true")
    s = p("link", cmd_link, "links between animations: where the pose lets you go, and the frame to enter", "char", "anim", "to?")
    s.add_argument("pairs", nargs="*"); s.add_argument("--json", action="store_true"); s.add_argument("--dry", action="store_true")
    p("ticks", cmd_ticks, "source frame per display tick", "char", "anim")
    p("list", cmd_list, "characters under a folder", "root?").set_defaults(root=".")
    s = p("sheet", cmd_sheet, "contact sheet", "char", "anim")
    s.add_argument("--from", dest="from_", type=int); s.add_argument("--to", type=int)
    s.add_argument("--every", type=int, default=1); s.add_argument("--marks", action="store_true"); s.add_argument("-o")
    s = p("preview", cmd_preview, "mp4 at 60 fps", "char", "anim")
    s.add_argument("-o"); s.add_argument("--loops", type=int, default=3)
    s.add_argument("--watch", type=float, default=1); s.add_argument("--bg", default="0x2a2a30")
    s = p("track", cmd_track, "silhouette and feet per frame", "char"); s.add_argument("takes", nargs="*")
    s = p("align", cmd_align, "line takes up with the reference stance", "char", "take?"); s.add_argument("pairs", nargs="*")
    s = p("boxes", cmd_boxes, "hit and body boxes", "char", "anim"); s.add_argument("args", nargs="*")
    s = p("export", cmd_export, "atlases + JSON for a game", "char")
    s.add_argument("-o"); s.add_argument("--anims"); s.add_argument("--format", choices=["webp", "png"])
    s.add_argument("--quality"); s.add_argument("--scale", type=float); s.add_argument("--height", type=int)
    s.add_argument("--from", dest="source", choices=["frames", "video"], default="frames")
    s.add_argument("--atlas", type=int)
    p("clean", cmd_clean, "delete work files", "root?").set_defaults(root=".")
    s = p("screen", cmd_screen, "which screen colour suits a character"); s.add_argument("pictures", nargs="+")
    s = p("loops", cmd_loops, "the cleanest cycles of a length inside a take", "char", "take", "length")
    s.add_argument("--within", help="A-B: look only inside these frames")
    s = p("fix", cmd_fix, "fixes on a take's frames: stray pieces, a rectangle", "char", "take"); s.add_argument("pairs", nargs="*")
    p("migrate", cmd_migrate, "Recut 1 clip folders → a character", "old", "char")
    s = p("serve", cmd_serve, "the page", "root?"); s.add_argument("--port", type=int, default=9310)
    s.set_defaults(root=".")
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
