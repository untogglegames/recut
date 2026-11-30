# Recut

Turns clips from a video generator (Google Flow, Kling, …) into a character's game animations: frames
without the background, every clip lined up with one stance, the dead frames cut, the tempo set per
phase, hit and body boxes, exported as atlases + JSON. Agent-first: an agent does everything through
`recut.py` and JSON files; a person corrects the same files on the page with the mouse. Not tied to
one genre or engine.

## Commands

- Everything: `python3 recut.py --help` (the docstring at the top of `recut.py` is the reference).
- Before generating clips: `recut.py screen <picture of the character>` — which screen colour (green,
  blue, magenta) its palette leaves alone; the key finds the screen by the corners (`--key auto`).
- A character is a folder: `recut.py init <char> facing=left|right` (import makes one too).
- A new clip: `recut.py import <video> <char> --take <name> [--anim <name> | --no-anim]` → the take's
  frames (background removed), analysis, track, align, an animation over the whole take, and a sheet
  with marks in `takes/<take>/.recut/sheet.png`. Look at the sheet before choosing in/out and phases.
  The first take becomes the reference stance (`ref`); make it the idle or any clip starting in stance.
- Animations: `recut.py anim <char> <anim> [take=…] in=… out=… drop=…|repeats hold=f:ticks speed="f:x …"
  phases=… loop=1 reverse=1 root=x next=<anim> group=<group> name=<new name> marks="28:contact 45:step"`;
  several over one take (a block's in / pose / out) cost nothing. Marks: named frames for sounds/effects.
- The tree (`recutlib/tree.py`): `tree <char> home=idle` — the base pose; `tree <char> add <anim>
  [label=attack]` — the action starts from it (a link from the base into its first frame) and every
  branch comes back (`next`); a loop in the chain is left by a link (`link … block_pose block_out
  label=release`). `tree <char> [--json]` shows it and what isn't in it. Universal: idle + run/jump,
  idle + talk/use, stance + moves — labels only name the game's events.
- Links (`recutlib/links.py`): `link <char> <anim> <to> [at=auto|N] [from=auto|end|any|phase:x|A-B]
  [label=…] [--dry] [--json]` — where the pose lets it go into `<to>` and the frame to enter; `auto`
  is found by comparing poses as drawn (0…1: ≤0.06 clean, ≤0.10 visible, more is a jump — two clips
  of a generator rarely meet under 0.06). `link <char> <anim>` lists them with their seams; `check`
  warns about jumps and prints the command that fixes them.
- Read: `show <char> [anim]`, `check <char> [anim] [--fast]` (exit 1 on errors), `ticks`; see: `sheet --marks`
  (ground point, feet, boxes drawn on), `preview` (mp4 at 60 fps).
- Lined up: `align <char>` (all takes, auto) prints scale and `fit` (silhouette overlap with the stance,
  under ~0.85 look at the sheet); by hand: `align <char> <take> scale=… origin=x,y`.
- Boxes: `boxes <char> <anim> auto [body] [hit=24-30|phase:<name>]`, then `add`, `key`, `span`, `del`.
  Character space: the reference stance's feet are (0, 0), units are its pixels, y down.
- Export: `export <char> [-o dir] [--height 360 | --scale 0.5] [--format webp|png] [--quality 90|lossless]
  [--from frames|video]` — `video` keys the sources again, losslessly (slower; for the final).
- The page: `recut.py serve <root> [--port 9310]` — every character under `<root>`; an export's viewer
  at `/files/<path>/index.html`. Run it from a terminal shell.
- `clean [root]` deletes work files; `migrate <old-clips-dir> <char>` converts Recut 1 clip folders.
- Tests: `node --test` — the page (`web/timing.js`) and the CLI (`recutlib/timing.py`) must give the
  same frame for every tick; `python3 -m unittest discover tests` — the whole way on a made-up clip
  with known answers (import, track, align, root, boxes, export); `tests/test_links.py` — links,
  marks, the tree (a sword out on known frames).

## The files

```
<char>/character.json         name, facing, ref (the stance take), home (the tree's base pose), groups, export
<char>/takes/<take>/clip.json source, fps, frames, size, crop, key, analysis, track {bbox, feet per frame},
                              align {scale, origin, fit}
<char>/takes/<take>/frames/   f_001.webp … every source frame, background removed, one crop for all
<char>/takes/<take>/.recut/   work files: sheets, previews — never in git
<char>/anims/<anim>.json      take, in, out, drop, hold, phases, speed, loop, reverse, root, next, boxes,
                              links [{to, at, from, label}], marks {frame: name}
<char>/export/                <name>_N.webp|png, <name>.anim.json, index.html (viewer), recut-player.js
```

- Code: `recut.py` (commands) over `recutlib/` — `model` (files), `timing`, `media` (import, key),
  `track` (silhouette, ground point, align, root), `boxes`, `links` (pose seams, links, marks), `tree`,
  `sheet`, `export`, `serve`; the page is
  `web/index.html` + `web/timing.js`; `web/player.js` is the reference player for engines.
- Frame numbers are the source clip's, always. Editing never renumbers; the same recipe fits an
  upscale of the same source video (an upscaler without frame interpolation keeps the frame count).
- Timing: display ticks at 60 fps; position += speed × clip_fps / 60 per tick; speed = monotone cubic
  spline in log(speed) through the points. Above ×(60 / clip_fps) frames get skipped — `check` warns.
- The ground point of a frame: x — the middle of the body's columns (the torso with the legs; a weapon,
  a hammer on the floor, dust or a lifted foot don't move it), y — the lowest solid row under them.
- The export format is documented at the top of `recutlib/export.py`; `web/player.js` plays it.

## Constraints (decided)

- Python: standard library only, 3.9+, works on macOS and Windows. Outside tools: `ffmpeg`/`ffprobe`
  and ImageMagick 7 (`magick`) on PATH. The page: plain HTML + ES modules, no build step, no packages.
- Default port 9310 (range 9310–9319). A project with its own port rules passes `--port`.
- Everything in the repo is English (UI, code, docs, commits). Clip data (phase names) can be any language.
- Exfat/AppleDouble: projects may live on exFAT drives that grow `._*` files — skip them everywhere.
- Windows: files are read and written as UTF-8 (phase names in any language), paths in JSON with `/`;
  no symlinks needed (Windows allows them only in Developer Mode).
- Screens: magenta, green, blue — one formula each for "screen-ness" (`recutlib/media.py` SCREENS);
  the rest of the key is the same for all.
- The key works from the video itself (smooth 4:2:0 colour); raw frames are extracted with
  `full_chroma_int`, never straight to PNG (2-pixel colour steps on every edge).

## Plan

1. ✅ Import, analysis, recipe (in/out, cut, hold, phases, speed curve, loop, backwards), sheet, preview, check, page.
2. ✅ Characters: takes + animations, groups, next and the chain on the page; lined up with one stance;
   root motion; hit/body boxes (auto + by hand); export (atlases + JSON, viewer, reference player).
3. Export from an upscale of the source (Topaz Video / Real-ESRGAN) under the same recipes.
4. Engine loaders (Godot, Unity) — ports of `web/player.js` (`start()` the base pose, `link(label)`,
   `onMark`; links map onto AnimationTree / Animator transitions with the label as the condition).
5. Notes on frames from the page for the agent; side-by-side versions; cleaning stray objects (connectivity).

## Checking work

- "Done" needs proof: the tests, `recut.py check`, a sheet with `--marks` or a preview looked at —
  not "the page loads".
- Use your own browser tab; don't click in a tab a person is working in.
