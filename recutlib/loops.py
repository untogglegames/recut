"""Loop points: the pair of frames (a, b) that makes the cleanest cycle of a given length.

The import's analysis gives one best loop over the whole clip; a walk or an idle often needs a cycle of
a certain length inside it (two steps, one breath), after a start the generator redrew. This compares
every pair whose length is in a range on frames laid on grey, so semi-transparent cloth counts too.
"""
import subprocess

from .media import diff


def small_frames(ch, take, width=96):
    meta = ch.take(take)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-start_number", "1", "-i", str(ch.take_dir(take) / "frames" / "f_%03d.webp"),
                          "-vf", f"scale={width}:-2:flags=area,format=rgba", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    n = meta["frames"]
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


def best_loops(ch, take, shortest, longest, first=1, last=None, top=5):
    """[(seam difference, a, b)] — playing a…b−1 and back to a; the seam is frame b against frame a."""
    fr = small_frames(ch, take)
    last = last or len(fr)
    res = []
    for a in range(first, last + 1):
        for b in range(a + shortest, min(last, a + longest) + 1):
            res.append((round(diff(fr[a - 1], fr[b - 1]), 4), a, b))
    res.sort()
    picked = []
    for r in res:                                       # distinct answers, not the same seam shifted by a frame
        if all(abs(r[1] - p[1]) > 2 or abs(r[2] - p[2]) > 2 for p in picked):
            picked.append(r)
        if len(picked) == top:
            break
    return picked
