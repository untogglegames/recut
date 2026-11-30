"""The whole way on a made-up clip whose answers are known: import → track → align → root motion →
boxes → export. Run: python3 -m unittest discover tests  (needs ffmpeg and magick, like Recut itself).

The clip: 48 frames at 24 fps, 320×240, the magenta of a generator's screen. A "fighter" — a 40×100
block, its feet at y 220 — walks left 2 px a frame from x 200; on frames 21–29 a "sword" 60×6 sticks
out in front of it (to the left, where it faces) at the chest.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RECUT = [sys.executable, str(ROOT / "recut.py")]


def make_clip(path):
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=0xF70AF5:s=320x240:r=24",
                    "-f", "lavfi", "-i", "color=c=0x8a6a50:s=40x100:r=24",
                    "-f", "lavfi", "-i", "color=c=0xd0d0d0:s=60x6:r=24",
                    "-filter_complex", "[0][1]overlay=x='200-2*n':y=120[a];[a][2]overlay=x='140-2*n':y=150:enable='between(n,20,28)'",
                    "-frames:v", "48", "-pix_fmt", "yuv420p", "-crf", "12", str(path)], check=True)


def recut(*args):
    r = subprocess.run([*RECUT, *map(str, args)], capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise AssertionError(f"recut {' '.join(map(str, args))} failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="recut-test-"))
        cls.video = cls.tmp / "walk.mp4"
        make_clip(cls.video)
        cls.char = cls.tmp / "block"
        recut("init", cls.char, "facing=left")
        cls.import_out = recut("import", cls.video, cls.char, "--take", "walk", "--anim", "walk")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def take(self):
        return json.loads((self.char / "takes" / "walk" / "clip.json").read_text(encoding="utf-8"))

    def test_import_and_track(self):
        meta = self.take()
        self.assertEqual(meta["frames"], 48)
        self.assertEqual(meta["fps"], 24)
        self.assertFalse((self.char / "takes" / "walk" / ".recut" / "raw").exists(), "work PNGs are deleted")
        feet = meta["track"]["feet"]
        for n in (1, 10, 30, 48):                      # feet: middle of the block's bottom (x 198…237 on frame 1), y 220
            self.assertAlmostEqual(feet[n - 1][0], 218 - 2 * (n - 1), delta=3, msg=f"feet x on {n}")
            self.assertAlmostEqual(feet[n - 1][1], 220, delta=3, msg=f"feet y on {n}")
        self.assertEqual(meta["align"]["scale"], 1.0)
        self.assertEqual(meta["align"]["fit"], 1.0)

    def test_root_motion(self):
        recut("anim", self.char, "walk", "root=x")
        self.assertAlmostEqual(self.feet_end("walk"), -94, delta=3)   # 47 steps of 2 px; masks are 2 px coarse
        recut("anim", self.char, "back", "take=walk", "reverse=1", "root=x")
        self.assertAlmostEqual(self.feet_end("back"), 94, delta=3)

    def feet_end(self, anim):
        import re
        return float(re.search(r"feet end ([+-]\d+) px across", recut("show", self.char, anim)).group(1))

    def test_boxes_and_export(self):
        recut("anim", self.char, "slash", "take=walk", "in=15", "out=35", "phases=strike:21-29")
        recut("boxes", self.char, "slash", "auto", "body", "hit=phase:strike")
        rec = json.loads((self.char / "anims" / "slash.json").read_text(encoding="utf-8"))
        kinds = {b["kind"]: b for b in rec["boxes"]}
        # character space is fixed to the take's first feet (x 220): on frame 15 the block has walked
        # 28 px left — x −48…−8, y −100…0
        body = kinds["body"]["keys"]["15"]
        self.assertAlmostEqual(body[0], -48, delta=4)
        self.assertAlmostEqual(body[2], 40, delta=5)
        self.assertAlmostEqual(body[1], -100, delta=3)
        hit = kinds["hit"]
        self.assertEqual((hit["from"], hit["to"]), (21, 29))
        hx, b21 = hit["keys"]["21"], kinds["body"]["keys"]["21"]   # the sword: left of the body, 70 px up, from x −120
        self.assertLessEqual(hx[0] + hx[2], b21[0] + 1)
        self.assertAlmostEqual(hx[0], -120, delta=4)
        self.assertAlmostEqual(hx[1], -70, delta=4)

        out = self.tmp / "export"
        recut("anim", self.char, "walk", "root=x")
        recut("anim", self.char, "cycle", "take=walk", "loop=1", "root=x")
        recut("export", self.char, "-o", out, "--scale", "1", "--quality", "lossless")
        data = json.loads((out / "block.anim.json").read_text(encoding="utf-8"))
        self.assertEqual(data["format"], "recut-anim")
        self.assertEqual(data["facing"], "left")
        atlas = out / data["atlases"][0]["file"]
        self.assertTrue(atlas.exists())
        px = subprocess.run(["magick", str(atlas), "-alpha", "off", "-scale", "1x1!", "-format", "%[fx:abs(r-g)+abs(g-b)]", "info:"],
                            capture_output=True, text=True, check=True).stdout
        self.assertGreater(float(px), 0.05, "the atlas keeps colour (the block is brown, not grey)")
        self.assertTrue((out / "index.html").exists() and (out / "recut-player.js").exists())
        walk = data["anims"]["walk"]
        self.assertAlmostEqual(sum(s["move"][0] for s in walk["seq"]), -94, delta=3)
        first = walk["seq"][0]                         # the sprite sits over the feet: top-left ≈ (−20, −100)
        self.assertAlmostEqual(first["x"], -20, delta=3)
        self.assertAlmostEqual(first["y"], -100, delta=3)
        last = walk["seq"][-1]                         # root x: the sprite stays put, the fighter moves
        self.assertAlmostEqual(last["x"], first["x"], delta=3)
        cycle = data["anims"]["cycle"]                # a loop with root motion closes on itself: no drift
        self.assertAlmostEqual(sum(s["move"][0] for s in cycle["seq"]), 0, delta=0.5)
        self.assertAlmostEqual(cycle["seq"][0]["move"][0], 94, delta=3)
        slash = data["anims"]["slash"]
        self.assertTrue(any("hit" in s.get("boxes", {}) for s in slash["seq"]))
        self.assertEqual(sum(s["t"] for s in slash["seq"]), slash["ticks"])
        used = {s["f"] for a in data["anims"].values() for s in a["seq"]}
        self.assertEqual(len(used), len(data["frames"]), "every frame stored once and used")


if __name__ == "__main__":
    unittest.main()


class Screens(unittest.TestCase):
    """The same fighter on a green and a blue screen: found by the corners, keyed, its colour kept;
    and `screen` steering a pink-trimmed fighter away from magenta."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="recut-screens-"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_green_and_blue(self):
        for name, colour in (("green", "0x10E020"), ("blue", "0x1830F0")):
            video = self.tmp / f"{name}.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s=320x240:r=24",
                            "-f", "lavfi", "-i", "color=c=0x8a6a50:s=40x100:r=24",
                            "-filter_complex", "[0][1]overlay=x='200-2*n':y=120", "-frames:v", "24",
                            "-pix_fmt", "yuv420p", "-crf", "12", str(video)], check=True)
            char = self.tmp / name
            recut("import", video, char, "--take", "t")
            meta = json.loads((char / "takes" / "t" / "clip.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["key"], name)
            self.assertAlmostEqual(meta["track"]["feet"][0][0], 218, delta=3)
            c = meta["crop"]                           # the block's middle on frame 1, keyed: brown and solid
            px = subprocess.run(["magick", str(char / "takes" / "t" / "frames" / "f_001.webp"), "-crop",
                                 f"1x1+{218 - c['x']}+{170 - c['y']}", "-depth", "8", "rgba:-"],
                                capture_output=True, check=True).stdout
            self.assertEqual(px[3], 255)
            for got, want in zip(px[:3], (0x8a, 0x6a, 0x50)):
                self.assertAlmostEqual(got, want, delta=6, msg=f"{name}: colour kept")

    def test_screen_advice(self):
        pic = self.tmp / "pink.png"
        subprocess.run(["magick", "-size", "200x200", "xc:#F70AF5", "-fill", "#8a6a50", "-draw", "rectangle 70,40 130,180",
                        "-fill", "#E070D0", "-draw", "rectangle 80,60 120,90", str(pic)], check=True)
        out = recut("screen", pic)
        self.assertIn("on a magenta background", out)
        self.assertNotIn("→ magenta", out)


class Fixes(unittest.TestCase):
    """islands: a stray piece and its soft rim go, the body and a weapon joined to it stay; erase: a rectangle."""

    def test_islands_and_erase(self):
        from recutlib.fix import islands_cmd, erase_cmd
        from recutlib.util import run
        tmp = Path(tempfile.mkdtemp(prefix="recut-fix-"))
        try:
            pic, out1, out2 = tmp / "a.png", tmp / "b.png", tmp / "c.png"
            subprocess.run(["magick", "-size", "200x200", "xc:none", "-fill", "#8a6a50", "-draw", "rectangle 60,40 120,180",
                            "-draw", "rectangle 120,90 190,96", "-fill", "#c03030", "-draw", "rectangle 10,20 30,40",
                            "-fill", "#c0303080", "-draw", "rectangle 7,17 33,43", str(pic)], check=True)
            cmd, n = islands_cmd(pic, out1)
            run(cmd)
            self.assertEqual(n, 1)

            def alpha(p, x, y):
                return float(subprocess.run(["magick", str(p), "-format", f"%[fx:p{{{x},{y}}}.a]", "info:"],
                                            capture_output=True, text=True, check=True).stdout)
            self.assertEqual(alpha(out1, 20, 30), 0)       # the piece
            self.assertEqual(alpha(out1, 8, 18), 0)        # its soft rim
            self.assertEqual(alpha(out1, 90, 100), 1)      # the body
            self.assertEqual(alpha(out1, 185, 93), 1)      # the weapon joined to it
            run(erase_cmd(out1, out2, [80, 60, 20, 20]))
            self.assertEqual(alpha(out2, 90, 70), 0)
            self.assertEqual(alpha(out2, 90, 100), 1)
            # grey: pink in the rectangle → grey, half see-through stays half; red and outside untouched
            pk, out3 = tmp / "pk.png", tmp / "pk2.png"
            subprocess.run(["magick", "-size", "200x120", "xc:none", "-fill", "#e070d0", "-draw", "rectangle 20,20 120,40",
                            "-fill", "#a02030", "-draw", "rectangle 20,60 120,100", "-fill", "#e070d080",
                            "-draw", "rectangle 130,20 180,40", str(pk)], check=True)
            from recutlib.fix import grey_cmd
            run(grey_cmd(pk, out3, [0, 0, 200, 50], (280, 20)))

            def px(p, x, y):
                return subprocess.run(["magick", str(p), "-format", f"%[pixel:p{{{x},{y}}}]", "info:"],
                                      capture_output=True, text=True, check=True).stdout
            self.assertEqual(px(out3, 50, 30), "srgba(202,202,202,1)")
            self.assertTrue(px(out3, 150, 30).startswith("srgba(202,202,202,0.5"))
            self.assertEqual(px(out3, 50, 80), px(pk, 50, 80))
            self.assertEqual(alpha(out3, 190, 110), 0)
            # neutral: colour toned down in the rectangle; soft — see-through pixels only
            from recutlib.fix import neutral_cmd
            out4, out5 = tmp / "n1.png", tmp / "n2.png"
            run(neutral_cmd(pk, out4, [0, 0, 200, 50], 25, False))
            run(neutral_cmd(pk, out5, [0, 0, 200, 50], 25, True))
            self.assertNotEqual(px(out4, 50, 30), px(pk, 50, 30))
            self.assertEqual(px(out4, 50, 80), px(pk, 50, 80))                       # outside: as it was
            self.assertEqual(px(out5, 50, 30), px(pk, 50, 30))                       # solid stays (soft)
            self.assertEqual(px(out5, 150, 30), px(out4, 150, 30))                   # see-through toned down
            self.assertEqual(alpha(out5, 150, 30), alpha(pk, 150, 30))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
