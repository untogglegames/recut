"""Fixes on a take's frames, for what keying leaves: things that fly into the shot (a thrown object,
blood splatter, crumbs) and drawn effects (a white arc behind a blade).

    islands  frames A–B: keep the character — the largest solid piece and any piece at least `keep`
             of its size (an arm or a weapon cut off by a gap) — erase the rest, soft edges and all
    erase    frames A–B: clear a rectangle (source pixels)
    grey     frames A–B: in a rectangle, one range of hues turned grey (a blade painted olive → steel)
    grade    frames A–B: each frame's tint (Lab a*, b* of the solid pixels) moved onto frame `ref`'s — a
             generator that relights the character frame by frame (warmer, pinker) evens out
    neutral  frames A–B: in a rectangle, colour toned down (pink dust → earthy), see-through pixels only or all

Fixes are kept in clip.json (`fixes`) and done on the frames at once; `export --from video` keys the
source again and does them again. To take one back, import the take again and redo the others.
"""
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .util import WORKERS, run, out


def islands_cmd(src, dst, keep=0.15):
    """ImageMagick: erase the solid pieces smaller than `keep` × the largest one (and their soft rims)."""
    # areas of the pieces (anything over 8% — a faint trail of splatter is a piece too), largest first
    lines = out(["magick", str(src), "-alpha", "extract", "-threshold", "8%", "-define", "connected-components:verbose=true",
                 "-define", "connected-components:exclude-header=true", "-connected-components", "8", "null:"]).splitlines()
    pieces = []
    for ln in lines:
        parts = ln.split()
        if len(parts) >= 5 and parts[-1] in ("gray(255)", "srgb(255,255,255)", "white", "#FFFFFF", "gray(100%)"):
            pieces.append((int(parts[3]), int(parts[0].rstrip(":"))))
    if len(pieces) < 2:
        return None
    pieces.sort(reverse=True)
    drop = [i for area, i in pieces if area < keep * pieces[0][0]]
    if not drop:
        return None
    return ["magick", str(src), "(", "+clone", "-alpha", "extract", "-threshold", "8%",
            "-define", f"connected-components:keep-ids={','.join(map(str, drop))}", "-define", "connected-components:mean-color=true",
            "-connected-components", "8", "-threshold", "50%", "-morphology", "Dilate", "Disk:4", "-negate", ")",
            "(", "-clone", "0", "-alpha", "extract", ")", "-delete", "0", "-compose", "multiply", "-composite",
            "(", str(src), ")", "+swap", "-compose", "copy-opacity", "-composite", *webp_args(dst), str(dst)], len(drop)


def erase_cmd(src, dst, rect):
    x, y, w, h = rect
    return ["magick", str(src), "(", "+clone", "-alpha", "extract", "-fill", "black", "-draw",
            f"rectangle {x},{y} {x + w - 1},{y + h - 1}", ")",
            # alpha off: with it on, copy-opacity takes a palette picture's colour instead of the mask
            "-alpha", "off", "-compose", "copy-opacity", "-composite", *webp_args(dst), str(dst)]


def grey_cmd(src, dst, rect, hue=(40, 120), light=120):
    """In a rectangle, the pixels of a hue range (degrees) turned grey and lit by `light` %: a steel
    blade the generator painted olive comes back to steel; brown gloves and the red cloak (other hues)
    stay as they are."""
    x, y, w, h = rect
    lo, hi = hue[0] / 360, hue[1] / 360
    pick = f"(u>{lo:.4f})*(u<{hi:.4f})" if lo < hi else f"max(u>{lo:.4f},u<{hi:.4f})"   # pink: 280–15, across 0
    return ["magick", str(src), "(", "+clone", "-alpha", "off", "-modulate", f"{light},0", ")",
            # the mask: picked hue × the rectangle × the pixel being there at all (a clear pixel is black,
            # hue 0 — inside the pink range)
            "(", "-clone", "0", "-alpha", "off", "-colorspace", "HSL", "-channel", "R", "-separate", "+channel",
            "-fx", pick, "(", "+clone", "-fill", "black", "-colorize", "100",
            "-fill", "white", "-draw", f"rectangle {x},{y} {x + w - 1},{y + h - 1}", ")",
            "-compose", "multiply", "-composite", ")",
            "(", "-clone", "0", "-alpha", "extract", "-threshold", "1%", ")",
            "(", "-clone", "2,3", "-compose", "multiply", "-composite", ")", "-delete", "2,3",
            "-compose", "over", "-composite",
            # the colour changes, the see-through stays exactly the source's
            "(", str(src), "-alpha", "extract", ")", "-alpha", "off", "-compose", "copy-opacity", "-composite",
            *webp_args(dst), str(dst)]


def neutral_cmd(src, dst, rect, keep=25, see_through_only=False):
    """In a rectangle, colour toned down to `keep` % of its saturation: dust or smoke the generator
    painted pink on a magenta screen comes out earthy grey. With see_through_only the opaque pixels
    (the body, the feet in the dust) stay as they are."""
    x, y, w, h = rect
    # masks, all at the top level (a -clone inside nested parentheses would read the inner list):
    # 2 the rectangle · 3 the pixel there at all · 4 (see-through only) not solid
    masks = ["(", "-clone", "0", "-alpha", "off", "-fill", "black", "-colorize", "100",
             "-fill", "white", "-draw", f"rectangle {x},{y} {x + w - 1},{y + h - 1}", "-colorspace", "gray", ")",
             "(", "-clone", "0", "-alpha", "extract", "-threshold", "1%", ")"]
    if see_through_only:
        masks += ["(", "-clone", "0", "-alpha", "extract", "-threshold", "97%", "-negate", ")"]
    last = 4 if see_through_only else 3
    return ["magick", str(src), "(", "+clone", "-alpha", "off", "-modulate", f"100,{keep}", ")", *masks,
            # their product, grey and without alpha: a colour mask with alpha is taken by its alpha (everywhere)
            "(", "-clone", f"2-{last}", "-compose", "multiply", "-flatten", "-alpha", "off", "-colorspace", "gray", ")",
            "-delete", f"2-{last}",
            "-compose", "over", "-composite",
            "(", str(src), "-alpha", "extract", ")", "-alpha", "off", "-compose", "copy-opacity", "-composite",
            *webp_args(dst), str(dst)]


def lab_mean(path):
    """Mean Lab a*, b* (−128…127) of the solid pixels of a picture."""
    raw = subprocess.run(["magick", str(path), "-resize", "50%", "-colorspace", "Lab", "-depth", "8", "rgba:-"],
                         check=True, capture_output=True).stdout
    n = sa = sb = 0
    for j in range(0, len(raw), 4):
        if raw[j + 3] >= 250:
            n += 1; sa += raw[j + 1] - 128; sb += raw[j + 2] - 128
    return (sa / n, sb / n) if n else (0.0, 0.0)


def grade_cmd(src, dst, da, db):
    """Shift a picture's colour by (da, db) in Lab — the tint only, lightness and see-through untouched."""
    return ["magick", str(src), "-colorspace", "Lab", "-channel", "G", "-evaluate", "add", f"{100 * da / 255:.3f}%",
            "-channel", "B", "-evaluate", "add", f"{100 * db / 255:.3f}%", "+channel", "-colorspace", "sRGB",
            *webp_args(dst), str(dst)]


def webp_args(dst):
    return (["-quality", "92", "-define", "webp:alpha-quality=100", "-define", "webp:method=4"]
            if str(dst).endswith(".webp") else [])


def apply(paths_by_frame, fix, origin=(0, 0)):
    """Do one fix on frame files {frame: path} in place. origin: the files' top-left in source pixels
    (the crop for frames/, (0, 0) for whole keyed frames). Returns what was done, per frame."""
    a, b = fix["from"], fix["to"]
    done = {}
    tmpdir = Path(tempfile.mkdtemp(prefix="recut-fix-"))

    if fix["type"] == "grade":                         # every frame's tint onto the reference frame's
        ref = lab_mean(paths_by_frame[fix.get("ref", a)])
        def one_grade(f):
            p = paths_by_frame.get(f)
            if not p:
                return
            ma, mb = lab_mean(p)
            da, db = ref[0] - ma, ref[1] - mb
            if abs(da) < 0.3 and abs(db) < 0.3:
                return
            tmp = tmpdir / (f"{f:03d}" + Path(p).suffix)
            run(grade_cmd(p, tmp, da, db))
            tmp.replace(p)
            done[f] = f"tint {da:+.1f},{db:+.1f}"
        with ThreadPoolExecutor(WORKERS) as ex:
            list(ex.map(one_grade, range(a, b + 1)))
        return done

    def one(f):
        p = paths_by_frame.get(f)
        if not p:
            return
        tmp = tmpdir / (f"{f:03d}" + Path(p).suffix)
        if fix["type"] == "islands":
            r = islands_cmd(p, tmp, fix.get("keep", 0.15))
            if not r:
                return
            cmd, n = r
            run(cmd)
            done[f] = f"{n} piece{'s' if n > 1 else ''}"
        else:
            x, y, w, h = fix["rect"]
            r = [round(x - origin[0]), round(y - origin[1]), round(w), round(h)]
            if fix["type"] == "neutral":
                run(neutral_cmd(p, tmp, r, fix.get("keep", 25), fix.get("soft", False)))
                done[f] = "toned down"
            elif fix["type"] == "grey":
                run(grey_cmd(p, tmp, r, fix.get("hue", (40, 120)), fix.get("light", 120)))
                done[f] = "greyed"
            else:
                run(erase_cmd(p, tmp, r))
                done[f] = "erased"
        tmp.replace(p)
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, range(a, b + 1)))
    try:
        tmpdir.rmdir()
    except OSError:
        pass
    return done


def recrop(ch, take, pad=24):
    """Crop a take's frames again to what is left in them (after fixes took off splatter that had
    stretched the crop at import): the union of every frame's silhouette, plus a margin."""
    from .util import out as run_out
    meta = ch.take(take)
    c = meta["crop"]
    names = [str(ch.frame(take, i)) for i in range(1, meta["frames"] + 1)]
    geo = run_out(["magick", *names, "-background", "none", "-flatten", "-alpha", "extract",
                   "-threshold", "10%", "-format", "%@", "info:"]).strip()
    w, rest = geo.split("x", 1)
    h, x, y = rest.split("+")
    x, y = max(0, int(x) - pad), max(0, int(y) - pad)
    w, h = min(c["w"] - x, int(w) + 2 * pad), min(c["h"] - y, int(h) + 2 * pad)
    if (x, y, w, h) == (0, 0, c["w"], c["h"]):
        return c

    def one(p):
        run(["magick", p, "-crop", f"{w}x{h}+{x}+{y}", "+repage", *webp_args(p), p])
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, names))
    meta["crop"] = {"x": c["x"] + x, "y": c["y"] + y, "w": w, "h": h}
    ch.save_take(take, meta)
    return meta["crop"]


def take_frames(ch, take):
    meta = ch.take(take)
    return {i: ch.frame(take, i) for i in range(1, meta["frames"] + 1)}, (meta["crop"]["x"], meta["crop"]["y"])


def apply_all(paths_by_frame, fixes, origin):
    for fx in fixes:
        apply(paths_by_frame, fx, origin)
