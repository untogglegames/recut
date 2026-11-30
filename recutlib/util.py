"""Small helpers shared by every part of Recut: files, processes, frame lists."""
import json
import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
WORKERS = max(1, min(12, os.cpu_count() or 4))
SKIP_DIRS = {".git", ".recut", "node_modules", "build", ".godot", "__pycache__", "export"}
FONT = next((f for f in ("/System/Library/Fonts/Supplemental/Arial.ttf", "C:/Windows/Fonts/arial.ttf",
                         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf") if Path(f).exists()), None)


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def out(cmd):
    """A command's stdout as text."""
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, obj, indent=1):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=indent) if indent else json.dumps(obj, ensure_ascii=False)
    Path(path).write_text(text + "\n", encoding="utf-8")


def clear(folder, pattern):
    for f in Path(folder).glob(pattern):
        if not f.name.startswith("._"):
            f.unlink(missing_ok=True)


def files(folder, pattern):
    """Files matching a pattern, without the `._*` twins an exFAT drive grows."""
    return sorted(f for f in Path(folder).glob(pattern) if not f.name.startswith("._"))


def link_or_copy(src, dst):
    """A symlink where the system allows it (not on Windows without Developer Mode), else a copy."""
    try:
        os.symlink(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def rel(path, start):
    """A relative path with forward slashes — the same on a Mac and on Windows."""
    return Path(os.path.relpath(path, start)).as_posix()


def ranges(nums):
    nums, res, i = sorted(nums), [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        res.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ",".join(res)


def parse_list(s):
    res = []
    for part in s.replace(" ", "").split(","):
        if "-" in part:
            x, y = map(int, part.split("-"))
            res += range(x, y + 1)
        elif part:
            res.append(int(part))
    return res


def parse_range(s):
    x, _, y = s.partition("-")
    return int(x), int(y or x)


def parse_phases(s):
    res = []
    for part in s.split(","):
        name, r = part.rsplit(":", 1)
        x, y = parse_range(r)
        res.append({"name": name.strip(), "from": x, "to": y})
    return res


def truthy(v):
    return str(v).lower() not in ("0", "false", "no", "", "none")


def fmt_sec(s):
    return f"{s:.2f} s"


def median(xs):
    s = sorted(xs)
    return s[len(s) // 2] if s else 0
