# Recut

**A clip from a video generator in, a game animation out.**

Video models draw beautiful motion, but slow, with dead frames at both ends and a background to
remove. Recut cuts the clip into frames, removes the background, finds where nothing happens, and
lets you set the tempo per phase — a fast wind-up, the strike as shot, a quick return — without
losing a frame. An AI agent does the work through commands; you fine-tune on a page.

## What it does

- **Import** — frames, magenta background removed without a pink rim, one crop for all frames.
- **Motion analysis** — quiet start and end, slow stretches, the fastest moment, the best loop point.
- **Recipe** — start and end, cut frames, holds, phases, a speed curve. The source is never touched:
  the recipe keeps source frame numbers, so it fits an upscale of the same video too.
- **Game tempo** — played in 60 fps ticks, exactly as the game will; frames that can't be shown
  at that speed are marked.
- **For the agent** — a contact sheet with frame numbers and motion, an mp4 preview, checks.

## Quick start

Needs Python 3.9+, `ffmpeg` and ImageMagick 7.

```bash
python3 recut.py import strike.mp4 art/anim/hero/strike
python3 recut.py show art/anim/hero/strike
python3 recut.py serve .        # http://127.0.0.1:9310/
```

On the page: click anywhere on the timeline to go to a frame, drag curve points and the start/end
handles, then **Start** (I), **End** (O), **Cut** (X), **Hold** (H). ⌘Z undoes, `?` lists the rest.
**Save** (⌘S) writes `recipe.json`.

## Status

Early, in development. Next: the final step — upscale the source, apply the recipe, export for the engine.

## License

[MIT](LICENSE)
