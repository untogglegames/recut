"""Links and marks on the made-up clip of test_pipeline (a block walking left, a "sword" out on frames
21–29): where the pose lets the fighter go, the entry frame, marks that survive skipped frames, the
export and its checks. Run: python3 -m unittest discover tests
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_pipeline import make_clip, recut, RECUT

SWORD = set(range(21, 30))


class Links(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="recut-links-"))
        make_clip(cls.tmp / "walk.mp4")
        cls.char = cls.tmp / "block"
        recut("init", cls.char, "facing=left")
        recut("import", cls.tmp / "walk.mp4", cls.char, "--take", "walk", "--no-anim")
        # root x: the walk moves the fighter, so the block itself stands still — only the sword changes the pose
        recut("anim", cls.char, "strike", "take=walk", "in=10", "out=40", "root=x", "phases=wind:10-20,hit:21-29,back:30-40")
        recut("anim", cls.char, "rest", "take=walk", "in=30", "out=48", "root=x", "loop=1")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def anim(self, name):
        return json.loads((self.char / "anims" / f"{name}.json").read_text(encoding="utf-8"))

    def link(self, *args):
        return json.loads(recut("link", self.char, *args, "--json"))

    def test_auto_window_leaves_out_the_sword(self):
        r = self.link("strike", "rest", "tol=0.015", "--dry")
        frames = set(r["per"])
        self.assertTrue(frames, r)
        self.assertFalse({int(f) for f in frames} & SWORD, f"the window takes no frame with the sword out: {r['from']}")
        self.assertLessEqual(r["fit"], 0.015)
        self.assertFalse(r["saved"])
        self.assertNotIn("links", self.anim("strike"), "--dry saves nothing")

    def test_sword_frames_measure_worse(self):
        r = self.link("strike", "rest", "at=35", "from=phase:hit", "--dry")
        clean = self.link("strike", "rest", "at=35", "from=12-18", "--dry")
        self.assertGreater(min(r["per"].values()), 2 * max(clean["per"].values()),
                           f"sword frames {r['per']} vs clean ones {clean['per']}")

    def test_saved_link_export_and_player_data(self):
        recut("link", self.char, "strike", "rest", "at=35", "from=phase:back", "label=recover")
        recut("anim", self.char, "strike", "marks=25:contact 33:step", "speed=1:6 48:6")   # ×6: frames are skipped
        a = self.anim("strike")
        self.assertEqual(a["links"], [{"to": "rest", "at": 35, "from": "phase:back", "label": "recover"}])
        self.assertEqual(a["marks"], {"25": "contact", "33": "step"})
        out = recut("show", self.char, "strike")
        self.assertIn("→ rest at 35", out)
        exp = self.tmp / "export"
        recut("export", self.char, "-o", exp, "--format", "png")
        data = json.loads((exp / "block.anim.json").read_text(encoding="utf-8"))
        st = data["anims"]["strike"]
        names = [m for step in st["seq"] for m in step.get("marks", [])]
        self.assertEqual(sorted(names), ["contact", "step"], "a mark on a skipped frame fires on the next step shown")
        (ln,) = st["links"]
        self.assertEqual((ln["to"], ln["label"]), ("rest", "recover"))
        first, last = ln["from"][0][0], ln["from"][-1][1]
        self.assertTrue(0 <= first <= last < len(st["seq"]))
        self.assertTrue(0 <= ln["at"] < len(data["anims"]["rest"]["seq"]))
        js = (exp / "recut-player.js").read_text(encoding="utf-8")
        self.assertIn("link(labelOrName)", js)

    def test_checks(self):
        r = subprocess.run([*RECUT, "anim", str(self.char), "rest", "marks=99:late"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("never fires", r.stdout)
        recut("anim", self.char, "rest", "marks=")
        bad = self.anim("rest")
        bad["links"] = [{"to": "nowhere", "at": 3}]
        (self.char / "anims" / "rest.json").write_text(json.dumps(bad), encoding="utf-8")
        r = subprocess.run([*RECUT, "check", str(self.char), "rest", "--fast"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no such animation", r.stdout)
        bad.pop("links")
        (self.char / "anims" / "rest.json").write_text(json.dumps(bad), encoding="utf-8")

    def test_tree(self):
        t = json.loads(recut("tree", self.char, "--json"))
        self.assertIsNone(t["home"])
        recut("anim", self.char, "guard", "take=walk", "in=1", "out=8", "loop=1")
        recut("anim", self.char, "guard_out", "take=walk", "in=8", "out=12")
        recut("link", self.char, "guard", "guard_out", "at=8", "from=end", "label=release")
        recut("tree", self.char, "home=rest")
        out = recut("tree", self.char, "add", "strike", "label=attack")
        self.assertIn("strike comes back to rest", out)
        recut("tree", self.char, "add", "guard", "label=block")          # a held part: the branch after it comes back
        rest, strike = self.anim("rest"), self.anim("strike")
        start = next(ln for ln in rest["links"] if ln["to"] == "strike")
        self.assertEqual((start["at"], start["label"]), (10, "attack"), "an action starts on its first frame")
        self.assertEqual(strike["next"], "rest")
        self.assertEqual(self.anim("guard_out")["next"], "rest")
        self.assertNotEqual(self.anim("guard").get("next"), "rest", "a loop is left by its link, not by next")
        t = json.loads(recut("tree", self.char, "--json"))
        rows = [(n["anim"], n["depth"], n["label"], n["back"]) for n in t["nodes"]]
        self.assertEqual(rows[0], ("rest", 0, None, False))
        self.assertIn(("strike", 1, "attack", True), rows)
        self.assertIn(("guard", 1, "block", False), rows)
        self.assertIn(("guard_out", 2, "release", True), rows)
        recut("anim", self.char, "rest", "name=idle")                     # the base pose keeps its place
        self.assertEqual(json.loads((self.char / "character.json").read_text(encoding="utf-8"))["home"], "idle")
        self.assertEqual(self.anim("strike")["next"], "idle")
        recut("tree", self.char, "cut", "guard")
        self.assertNotIn("guard", [ln["to"] for ln in self.anim("idle")["links"]])
        recut("anim", self.char, "idle", "name=rest")

    def test_rename_follows_links(self):
        recut("anim", self.char, "pose", "take=walk", "in=1", "out=10")
        recut("link", self.char, "pose", "strike", "at=10", "from=end")
        recut("anim", self.char, "strike", "name=strike2")
        self.assertEqual(self.anim("pose")["links"][0]["to"], "strike2")
        recut("anim", self.char, "strike2", "name=strike")


if __name__ == "__main__":
    unittest.main()
