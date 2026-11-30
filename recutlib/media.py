"""Video in, keyed frames out: frame extraction, the magenta key, the crop, motion analysis."""
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .util import WORKERS, run, out, clear, files

PAD = 24
# straight to PNG ffmpeg upsamples 4:2:0 colour by repeating it — edges in 2-pixel steps; this doesn't
SMOOTH_RGB = "scale=flags=bicubic+full_chroma_int+accurate_rnd,format=rgb24"


def probe_fps(video):
    s = out(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
             "-of", "csv=p=0", str(video)]).strip()
    num, den = (s.split("/") + ["1"])[:2]
    return round(int(num) / int(den), 3)


def probe_size(video):
    return tuple(map(int, out(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=width,height", "-of", "csv=p=0", str(video)]).strip().split(",")))


def background(video):
    """The screen colour: the average of three 40×40 corners of the first frame."""
    w, h = probe_size(video)
    rgb = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-frames:v", "1", "-vf", SMOOTH_RGB,
                          "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
    acc, px = [0, 0, 0], 0
    for x0, y0 in ((0, 0), (w - 40, 0), (0, h - 40)):
        for y in range(y0, y0 + 40):
            for x in range(x0, x0 + 40):
                j = (y * w + x) * 3
                acc[0] += rgb[j]; acc[1] += rgb[j + 1]; acc[2] += rgb[j + 2]
                px += 1
    return [int(c / px) for c in acc]


# A screen: how much a colour looks like it ("screen-ness" m — the screen ≈ 200+, a character ≈ 0 or
# below), as a geq expression and as a number, and the channels its spill tints.
SCREENS = {
    "magenta": (lambda r, g, b: f"(min({r},{b})-{g})", lambda r, g, b: min(r, b) - g, "rb"),
    "green": (lambda r, g, b: f"({g}-max({r},{b}))", lambda r, g, b: g - max(r, b), "g"),
    "blue": (lambda r, g, b: f"({b}-max({r},{g}))", lambda r, g, b: b - max(r, g), "b"),
}
# The screen's opposite colour (green for magenta…), left where too much screen is taken out of a
# see-through pixel — a blurred blade that mirrors the screen comes out green on magenta.
OPPOSITE = {
    "magenta": (lambda r, g, b: f"({g}-max({r},{b}))", "g"),
    "green": (lambda r, g, b: f"(min({r},{b})-{g})", "rb"),
    "blue": (lambda r, g, b: f"(min({r},{g})-{b})", "rg"),
}
EDGE_LO = 25                   # screen-ness under this is the character, solid


def which_screen(rgb):
    return max(SCREENS, key=lambda s: SCREENS[s][1](*rgb))


def key_screen(video, dest, screen="auto", softness=0.85):
    """Cut a character off a magenta, green or blue screen (auto: by the corners): solid edges without
    a rim of the screen's colour, see-through matter (dust, smoke, a blur) without a rim of the opposite
    one, the character's own colours untouched.

    Per pixel, screen-ness m (magenta: min(R,B) − G; green: G − max(R,B); blue: B − max(R,G)) gives two
    alphas: the edge curve — steep, so an edge is solid — and the linear one, 1 − m/M (M: the screen's
    own), exact for anything see-through. The screen's share is un-mixed, C = (I − (1−a)·bg) / a, with
    the larger of the two: the edge curve alone is too low in dust, over-subtracts the screen and leaves
    its opposite colour. Shown alpha: the edge curve, or the linear one less a noise floor if larger.
    Spill left after that is pressed down only where the screen is near (3 px around) or the pixel is
    see-through, so a costume close to the screen's colour keeps it. Keyed straight from the video,
    where ffmpeg upsamples 4:2:0 colour smoothly. Each expression stores its parts (st/ld) once.
    Measured on two magenta Kling clips: opaque pixels change 0.3/255 on average (the edge pixels), the
    opposite colour in soft pixels 0.1 (was 36 with the edge curve alone), no character pixel turns
    see-through. Returns (screen, background colour).
    """
    br, bg, bb = background(video)
    if screen == "auto":
        screen = which_screen((br, bg, bb))
    expr, num, tints = SCREENS[screen]
    big = num(br, bg, bb)
    hi, lo = round(big * softness, 1), EDGE_LO
    if hi <= lo + 10:
        sys.exit(f"background {br},{bg},{bb} is not a {screen} screen: --key magenta|green|blue|none")
    m_at = lambda x, y: expr(f"r({x},{y})", f"g({x},{y})", f"b({x},{y})")  # noqa: E731
    # registers: 0 m · 7 edge alpha · 8 linear alpha · 1 un-mix alpha · 2 its floor · 3/4/5 un-mixed R G B
    alphas = (f"st(0,{m_at('X', 'Y')});st(7,clip(({hi}-ld(0))/({hi}-{lo}),0,1));"
              f"st(8,clip(1-ld(0)/{big},0,1));st(1,max(ld(7),ld(8)));st(2,max(ld(1),0.02));")
    unmix = (f"st(3,clip((r(X,Y)-(1-ld(1))*{br})/ld(2),0,255));"
             f"st(4,clip((g(X,Y)-(1-ld(1))*{bg})/ld(2),0,255));"
             f"st(5,clip((b(X,Y)-(1-ld(1))*{bb})/ld(2),0,255));")
    near = f"max(max({m_at('X-3', 'Y')},{m_at('X+3', 'Y')}),max({m_at('X', 'Y-3')},{m_at('X', 'Y+3')}))"
    weight = f"max(clip(({near}-{lo})/({hi}-{lo}),0,1),1-ld(7))"
    excess = expr("ld(3)", "ld(4)", "ld(5)")
    spill = f"if(gt({excess},0)*gt(ld(1),0.06),{weight}*{excess},0)"
    # the opposite colour: pressed down in see-through pixels, the more the clearer they are (an
    # opaque pixel — linear alpha 1 — is left as it is)
    opp_expr, opp_ch = OPPOSITE[screen]
    opp = opp_expr("ld(3)", "ld(4)", "ld(5)")
    unopp = f"if(gt({opp},0),clip((1-ld(8))*2,0,1)*{opp},0)"
    r, g, b = (alphas + unmix + f"ld({reg})" + (f"-{spill}" if ch in tints else "") + (f"-{unopp}" if ch in opp_ch else "")
               for ch, reg in (("r", 3), ("g", 4), ("b", 5)))
    a = alphas + "st(6,max(ld(7),clip((ld(8)-0.1)/0.9,0,1)));if(lt(ld(6),0.06),0,255*ld(6))"
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    clear(dest, "f_*.png")
    run(["ffmpeg", "-v", "error", "-i", str(video), "-vf",
         f"format=gbrap,geq=r='{r}':g='{g}':b='{b}':a='{a}'", str(dest / "f_%03d.png")])
    return screen, [br, bg, bb]


def screen_report(path, longest=700):
    """How each screen colour would treat a character in this picture: the share of its pixels the key
    would make partly see-through (screen-ness over 25) and the share near enough to be tinted by spill
    removal (0…25). The picture: with transparency, or on a flat background (removed by filling from
    the corners; 3 px of edge dropped as half background). Pockets of the picture's own background
    that the fill can't reach (between an arm and the body) count as the character for that colour."""
    w, h = map(int, out(["magick", "identify", "-format", "%w %h", str(path)]).split())
    fills = [arg for x, y in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)) for arg in ("-draw", f"color {x},{y} floodfill")]
    raw = subprocess.run(["magick", str(path), "-alpha", "set", "-fuzz", "25%", "-fill", "none", *fills,
                          "-channel", "A", "-morphology", "Erode", "Disk:3", "+channel",
                          "-resize", f"{longest}x{longest}>", "-depth", "8", "rgba:-"],
                         check=True, capture_output=True).stdout
    corner = out(["magick", str(path), "-format", "%[fx:int(255*p{2,2}.r)] %[fx:int(255*p{2,2}.g)] %[fx:int(255*p{2,2}.b)] %[fx:p{2,2}.a]",
                  "info:"]).split()
    own = None if float(corner[3]) < 0.5 else which_screen(tuple(map(int, corner[:3])))
    px = [(raw[j], raw[j + 1], raw[j + 2]) for j in range(0, len(raw), 4) if raw[j + 3] >= 200]
    res = {}
    for name, (_, num, _) in SCREENS.items():
        vals = [num(*p) for p in px]
        res[name] = {"see_through": sum(v > EDGE_LO for v in vals) / max(1, len(vals)),
                     "tinted": sum(0 < v <= EDGE_LO for v in vals) / max(1, len(vals))}
    return {"pixels": len(px), "background": own, "screens": res}


# ---------------------------------------------------------------- motion analysis
def read_small(folder, n, width=160):
    """Frames shrunk and laid on mid grey, as luminance 0…255."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-start_number", "1", "-i", str(Path(folder) / "f_%03d.png"),
                          "-vf", f"scale={width}:-2:flags=area,format=rgba", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    size = len(raw) // n
    res = []
    for k in range(n):
        b = raw[k * size:(k + 1) * size]
        px = bytearray(size // 4)
        for j in range(0, size, 4):
            a = b[j + 3] / 255
            px[j // 4] = int((b[j] * 0.3 + b[j + 1] * 0.59 + b[j + 2] * 0.11) * a + 128 * (1 - a))
        res.append(px)
    return res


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
def import_take(video, take_dir, key="auto", keyed_from=None, keep_work=False, fixes=None):
    """A video → a take folder: keyed frames cropped to the character (WebP for the page and a quick
    export), clip.json with the analysis. The raw and keyed PNGs are deleted after (keep_work keeps them)."""
    from .util import rel
    video, d = Path(video).resolve(), Path(take_dir).resolve()
    if not video.exists():
        sys.exit(f"no file {video}")
    work = d / ".recut"
    raw, keyed = work / "raw", work / "keyed"
    raw.mkdir(parents=True, exist_ok=True)
    fps = probe_fps(video)
    clear(raw, "f_*.png")
    print("frames…", flush=True)
    run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", SMOOTH_RGB, str(raw / "f_%03d.png")])
    n = len(files(raw, "f_*.png"))
    bg = None
    if keyed_from:
        got = files(keyed_from, "f_*.png")
        if len(got) != n:
            sys.exit(f"{keyed_from} has {len(got)} frames, the video {n}")
        keyed.mkdir(parents=True, exist_ok=True)
        clear(keyed, "f_*.png")
        for f in got:
            shutil.copy2(f, keyed / f.name)
    elif key == "none":
        keyed.mkdir(parents=True, exist_ok=True)
        clear(keyed, "f_*.png")
        for f in files(raw, "f_*.png"):
            shutil.copy2(f, keyed / f.name)
    else:
        print("removing the background…", flush=True)
        key, bg = key_screen(video, keyed, key)

    if fixes:                                          # on the lossless keyed frames, before the crop and the encode
        from .fix import apply_all
        apply_all({i: keyed / f"f_{i:03d}.png" for i in range(1, n + 1)}, fixes, (0, 0))
    names = [str(keyed / f"f_{i:03d}.png") for i in range(1, n + 1)]
    bb = out(["magick", *names, "-background", "none", "-flatten", "-alpha", "extract",
              "-threshold", "5%", "-format", "%@ %w %h", "info:"]).split()
    w, rest = bb[0].split("x", 1)
    h, x, y = rest.split("+")
    fw, fh = int(bb[1]), int(bb[2])
    x, y = max(0, int(x) - PAD), max(0, int(y) - PAD)
    w, h = min(fw - x, int(w) + 2 * PAD), min(fh - y, int(h) + 2 * PAD)
    (d / "frames").mkdir(parents=True, exist_ok=True)
    clear(d / "frames", "f_*.webp")
    print("frames for the page…", flush=True)

    def webp(i):
        run(["magick", str(keyed / f"f_{i:03d}.png"), "-crop", f"{w}x{h}+{x}+{y}", "+repage",
             "-quality", "92", "-define", "webp:alpha-quality=100", "-define", "webp:method=4",
             str(d / "frames" / f"f_{i:03d}.webp")])
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(webp, range(1, n + 1)))

    print("motion…", flush=True)
    meta = {"source": rel(video, d), "fps": fps, "frames": n, "size": [fw, fh],
            "crop": {"x": x, "y": y, "w": w, "h": h}, "key": "keyed-dir" if keyed_from else key,
            "background": bg, "analysis": analyse(read_small(keyed, n))}
    if not keep_work:
        shutil.rmtree(raw, ignore_errors=True)
        shutil.rmtree(keyed, ignore_errors=True)
    return meta
