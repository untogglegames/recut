"""Pictures for looking: a contact sheet of an animation's frames (with the feet, the ground point and
the boxes drawn on, for checking) and an mp4 preview at game speed."""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .util import WORKERS, FONT, run, clear, link_or_copy, fmt_sec
from .timing import DISPLAY_FPS, kept_frames, ticks, summary
from .track import from_char
from .boxes import boxes_at

CELL = 200
COLORS = {"body": "#5aa9ff", "hit": "#ff5a4a"}


def make_sheet(ch, rec, first, last, every, dest, marks=False):
    take = rec["take"]
    meta = ch.take(take)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    kept = set(kept_frames(rec))
    tmp = ch.take_dir(take) / ".recut" / "sheet_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    clear(tmp, "c_*.png")
    phase_of = {f: ph["name"] for ph in rec["phases"] for f in range(ph["from"], ph["to"] + 1)}
    motion = meta.get("analysis", {}).get("motion", [])
    mmax = max(motion[1:] or [1]) or 1
    font = ["-font", FONT] if FONT else []
    c = meta["crop"]
    k = min(CELL / c["w"], CELL / c["h"])
    offx, offy = (CELL - c["w"] * k) / 2, (CELL - c["h"] * k) / 2

    def px(x, y):                                     # character space → cell pixels
        sx, sy = from_char(meta, x, y)
        return offx + (sx - c["x"]) * k, offy + (sy - c["y"]) * k

    def cell(f):
        label = f"{f}" + (f" {phase_of[f]}" if f in phase_of else "") + ("" if f in kept else " — cut")
        bar = int(CELL * motion[f - 1] / mmax) if f - 1 < len(motion) else 0
        draw = []
        if marks:
            gx, gy = px(0, 0)
            draw += ["-stroke", "#f2c46d", "-strokewidth", "1", "-fill", "none",
                     "-draw", f"line {gx - 6:.1f},{gy:.1f} {gx + 6:.1f},{gy:.1f}", "-draw", f"line {gx:.1f},{gy - 6:.1f} {gx:.1f},{gy + 6:.1f}"]
            fe = meta.get("track", {}).get("feet")
            if fe:
                fx, fy = offx + (fe[f - 1][0] - c["x"]) * k, offy + (fe[f - 1][1] - c["y"]) * k
                draw += ["-stroke", "none", "-fill", "#6fbf73", "-draw", f"circle {fx:.1f},{fy:.1f} {fx + 2.5:.1f},{fy:.1f}"]
            for kind, r in boxes_at(rec, f):
                x0, y0 = px(r[0], r[1])
                x1, y1 = px(r[0] + r[2], r[1] + r[3])
                draw += ["-stroke", COLORS.get(kind, "#e8a64e"), "-strokewidth", "1.5", "-fill", "none",
                         "-draw", f"rectangle {x0:.1f},{y0:.1f} {x1:.1f},{y1:.1f}"]
        run(["magick", str(ch.frame(take, f)), "-resize", f"{CELL}x{CELL}", "-background", "#2a2a30", "-gravity", "center",
             "-extent", f"{CELL}x{CELL}", "-gravity", "northwest", *draw,
             *(["-fill", "#00000099", "-stroke", "none", "-draw", f"rectangle 0,0 {CELL},{CELL}"] if f not in kept else []),
             "-gravity", "north", "-background", "#17171b", "-splice", "0x22", *font, "-pointsize", "15",
             "-stroke", "none", "-fill", "#e8e6e3" if f in kept else "#d65a4a", "-annotate", "+0+3", label,
             "-gravity", "south", "-background", "#17171b", "-splice", "0x8",
             "-fill", "#f0c674", "-draw", f"rectangle 0,{CELL + 23} {max(1, bar)},{CELL + 29}", str(tmp / f"c_{f:03d}.png")])
    frames_ = list(range(first, last + 1, every))
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(cell, frames_))
    run(["magick", "montage", *(str(tmp / f"c_{f:03d}.png") for f in frames_), "-tile", "12x",
         "-geometry", "+2+2", *font, "-background", "#111", str(dest)])
    return dest


def make_preview(ch, rec, dest, loops=3, watch=1.0, bg="0x2a2a30"):
    take = rec["take"]
    meta = ch.take(take)
    t = ticks(rec, meta["fps"])
    seq = []
    for _ in range(loops):
        seq += t + ([] if rec["loop"] else [t[-1]] * (DISPLAY_FPS // 2))
    if watch != 1:
        seq = [f for f in seq for _ in range(round(1 / watch))]
    tmp = ch.take_dir(take) / ".recut" / "preview_seq"
    tmp.mkdir(parents=True, exist_ok=True)
    clear(tmp, "s_*")
    for i, f in enumerate(seq, 1):
        link_or_copy(ch.frame(take, f), tmp / f"s_{i:05d}.webp")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    c = meta["crop"]
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         f"color=c={bg}:s={c['w'] + c['w'] % 2}x{c['h'] + c['h'] % 2}:r={DISPLAY_FPS}",
         "-framerate", str(DISPLAY_FPS), "-i", str(tmp / "s_%05d.webp"),
         "-filter_complex", "[0:v][1:v]overlay=shortest=1,format=yuv420p", "-c:v", "libx264", "-crf", "18", str(dest)])
    return f"{dest}  ({fmt_sec(summary(meta, rec)['sec'])} × {loops}" + (f", slowed ×{watch:g}" if watch != 1 else "") + ")"
