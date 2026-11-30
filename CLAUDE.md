# Recut

Turns a clip from a video generator (Google Flow, Kling, …) into a game animation: frames without
the background, the dead frames cut, the tempo set per phase, checked and previewed. Agent-first:
an agent does everything through `recut.py` and JSON files; a person corrects the same recipe on
the page with the mouse. Not tied to one genre or engine.

## Commands

- Everything: `python3 recut.py --help` (the docstring at the top of `recut.py` is the reference).
- A new clip: `recut.py import <video> <clip-dir> [--phases "windup:1-23,strike:24-30"]` → frames,
  background removed, motion analysis, a contact sheet in `<clip-dir>/.recut/sheet.png`. Look at the
  sheet before choosing in/out and phases.
- Edit: `recut.py set <clip-dir> in=… out=… drop=… hold=f:ticks speed="f:x …" phases=… loop=1`;
  read: `show`, `check` (exit 1 on errors), `ticks`; see: `sheet`, `preview` (mp4 at 60 fps).
- The page: `recut.py serve <root> [--port 9310]` — every clip under `<root>`. Run it from a terminal
  shell; it reads clips straight from the project's folder.
- Tests: `node --test` — the page (`web/timing.js`) and the CLI (`ticks()` in `recut.py`) must give the
  same frame for every tick; any change to timing changes both and the test proves it.

## The clip (format)

```
<clip-dir>/clip.json     import: source (path relative to the clip), fps, frames, size, crop, key, analysis
<clip-dir>/recipe.json   in, out, drop [frames], hold {frame: extra ticks}, phases [{name, from, to}],
                         speed [[frame, ×], …], loop
<clip-dir>/frames/       f_001.webp … every source frame, background removed, one crop for all
<clip-dir>/.recut/       work files: raw/keyed PNG, sheets, previews — never in git
```

- Frame numbers are the source clip's, always. Editing never renumbers; the same recipe fits an
  upscale of the same source video (an upscaler without frame interpolation keeps the frame count).
- Timing: display ticks at 60 fps; position += speed × clip_fps / 60 per tick; speed = monotone cubic
  spline in log(speed) through the points. Above ×(60 / clip_fps) frames get skipped — `check` warns.

## Constraints (decided)

- Python: standard library only, 3.9+, works on macOS and Windows. Outside tools: `ffmpeg`/`ffprobe`
  and ImageMagick 7 (`magick`) on PATH. The page: plain HTML + ES modules, no build step, no packages.
- Default port 9310 (range 9310–9319). A project with its own port rules passes `--port`.
- Everything in the repo is English (UI, code, docs, commits). Clip data (phase names) can be any language.
- Exfat/AppleDouble: projects may live on exFAT drives that grow `._*` files — skip them everywhere.

## Plan

1. ✅ Import, analysis, recipe (in/out, cut, hold, phases, speed curve, loop), sheet, preview, check, page.
2. Final: upscale the **source** video (Topaz Video / Real-ESRGAN), key it, apply the recipe → frames
   for the engine (PNG/WebP sequence or sheet + JSON with ticks) and a preview.
3. One scale and one ground point for all clips of a character; seams between clips (idle → strike → idle).
4. Notes on frames from the page for the agent; side-by-side versions; optional frame interpolation.

## Checking work

- "Done" needs proof: `node --test`, `recut.py check`, a sheet or preview looked at — not "the page loads".
- Use your own browser tab; don't click in a tab a person is working in.
