# Recut

**Clips from a video generator in, a character's game animations out.**

Video models draw beautiful motion, but slow, with dead frames at both ends and a background to
remove. Recut cuts the clips into frames, removes the background, lines every clip of a character up
with one stance, lets you set the tempo per phase — a fast wind-up, the strike as shot, a quick
return — marks where the weapon hits and the body can be hit, and exports atlases and one JSON any
engine can read. An AI agent does the work through commands; you fine-tune on a page.

## What it does

- **Import** — frames, the screen removed (magenta, green or blue, found by itself): solid edges
  without a rim of its colour, dust and blur without a rim of the opposite one, the character's own
  colours untouched; one crop for all frames. `screen` tells which colour suits a character before
  you generate anything.
- **A character** — many clips (takes) and many animations over them: a block's way in, its pose and
  its way out from one clip, a step played backwards as a step back. Groups and "what plays next".
- **Lined up** — every take is scaled and placed onto the reference stance by itself (each generated
  clip starts in the stance); the feet are tracked, so a hop back can move the fighter in the game
  (root motion) instead of drifting inside the picture.
- **Recipe** — start and end, cut frames (frames a generator drew twice are found for you), holds,
  phases, a speed curve, backwards. Source frame numbers always, so a recipe fits an upscale too.
- **Game tempo** — played in 60 fps ticks, exactly as the game will; frames that can't be shown at
  that speed are marked.
- **Animation tree** — a base pose (an idle, a stance) and the actions that start from it, their parts
  and the way back; links say where one animation can go into another without a jump in the pose and
  on which frame to enter, found by comparing the poses. When to take them stays the game's: labels
  name its events. Marks name frames for sounds and effects.
- **Hit and body boxes** — proposed from the silhouette, moved and resized on the page, keyed per frame.
- **Export** — atlases (WebP or PNG, quality or size) + `<name>.anim.json` (format "recut-anim" 1):
  per step the frame, its ticks, where to draw it, how far the fighter moves, the boxes. A reference
  player (`web/player.js`) and a viewer come with it.

## Quick start

Needs Python 3.9+, `ffmpeg` and ImageMagick 7.

```bash
python3 recut.py import idle.mp4 art/anim/hero --take idle          # the first take is the reference stance
python3 recut.py import strike.mp4 art/anim/hero --take strike
python3 recut.py anim art/anim/hero strike in=10 out=65 phases="windup:10-23,strike:24-30,back:31-65" next=idle
python3 recut.py boxes art/anim/hero strike auto hit=phase:strike
python3 recut.py tree art/anim/hero home=idle                  # the base pose the hero returns to
python3 recut.py tree art/anim/hero add strike label=attack    # starts from idle, comes back to it
python3 recut.py link art/anim/hero strike idle from=auto      # where the poses meet: leave early cleanly
python3 recut.py serve .        # http://127.0.0.1:9310/
python3 recut.py export art/anim/hero --height 360
```

On the page: the character (pick it by its picture) and its animation tree on the left — the base
pose, what starts from it, how each action goes on and comes back; **+** puts an animation in the tree,
**/** finds one. Click the timeline to go to a frame; drag curve points, the start/end handles, phase
borders and box spans; click a phase's time to set it in seconds. **Start** (I), **End** (O), **Cut**
(X), **Hold** (H), **Phase** (P), **Mark** (M). Links: **+ Link to…** finds where the poses meet; ▶ plays
the link as the game would. **B** shows the ground point and boxes, **G** the frames around. ⌘Z undoes,
`?` lists the rest. **Save** (⌘S) writes `anims/<name>.json`.

## Status

Early, in development. Next: export from an upscale of the source; engine loaders (Godot, Unity).

## License

[MIT](LICENSE)
