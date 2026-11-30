"""The page's server: characters, their takes' frames and animations under a folder; saves recipes."""
import json
import mimetypes
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

from .util import HERE
from .model import Character, find_characters, problems
from .timing import summary, repeats

STATIC = {"/": "index.html", "/index.html": "index.html", "/timing.js": "timing.js", "/player.js": "player.js"}


def character_json(ch, root):
    takes = {}
    for t in ch.takes():
        m = ch.take(t)
        takes[t] = {k: m.get(k) for k in ("fps", "frames", "crop", "size", "analysis", "track", "align", "source")}
        takes[t]["repeats"] = repeats(m)
    anims = {}
    for a in ch.anims():
        rec = ch.anim(a)
        anims[a] = {"recipe": rec, "summary": summary(ch.take(rec["take"]), rec)}
    from .tree import home
    return {"id": ch.dir.relative_to(root).as_posix() or ".", "name": ch.name, "facing": ch.data["facing"],
            "ref": ch.ref(), "home": home(ch), "groups": ch.data["groups"], "takes": takes, "anims": anims}


def serve(root, port):
    root = Path(root).resolve()
    web = HERE / "web"
    cache = [{}]
    import threading
    lock = threading.Lock()                               # the pose caches in links.py are not for two threads

    def chars(cid=None):
        """Characters by id: walked afresh for the list, from the last walk for a frame or a save."""
        if cid is None or cid not in cache[0]:
            cache[0] = {(d.relative_to(root).as_posix() or "."): d for d in find_characters(root)}
        return cache[0]

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_bytes(self, body, ctype, code=200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, code=200):
            self.send_bytes(json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", code)

        def do_GET(self):
            path = unquote(urlparse(self.path).path)
            if path in STATIC:
                f = web / STATIC[path]
                return self.send_bytes(f.read_bytes(), mimetypes.guess_type(f.name)[0] + "; charset=utf-8")
            if path == "/api/characters":
                return self.send_json({"root": str(root), "characters": [character_json(Character(d), root)
                                                                         for d in chars().values()]})
            if path.startswith("/frames/"):           # /frames/<character id>/<take>/f_001.webp
                cid, take, name = path[len("/frames/"):].rsplit("/", 2)
                d = chars(cid).get(cid)
                if d and name.startswith("f_") and name.endswith(".webp") and "/" not in take and ".." not in take:
                    f = d / "takes" / take / "frames" / name
                    if f.exists():
                        return self.send_bytes(f.read_bytes(), "image/webp")
            if path.startswith("/files/"):            # an export's viewer and atlases, under the root only
                f = (root / path[len("/files/"):]).resolve()
                if root in f.parents and f.is_file() and ".recut" not in f.parts:
                    return self.send_bytes(f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            return self.send_error(404)

        def do_POST(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            cid, name = q.get("char", [""])[0], q.get("anim", [""])[0]
            d = chars(cid).get(cid)
            if url.path not in ("/api/anim", "/api/link", "/api/tree") or not d:
                return self.send_json({"error": "no such character"}, 404)
            ch = Character(d)
            rec = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if url.path == "/api/link":                  # {rec, to?, at?, from?}: the same answers as `recut.py link`
                return self.link(ch, rec)
            if url.path == "/api/tree":                  # {op: home|add|cut, anim, label?, back?, unsaved: [names]}
                return self.tree(ch, rec)
            err, warn = problems(ch, rec)
            if err:
                return self.send_json({"error": "; ".join(err)}, 400)
            ch.save_anim(name, rec)
            return self.send_json({"ok": True, "file": f"anims/{name}.json", "summary": summary(ch.take(rec["take"]), rec),
                                   "warnings": warn})

        def tree(self, ch, body):
            """The same edits as `recut.py tree`, written to the files at once; animations with unsaved
            changes on the page are not touched (the edit is refused instead)."""
            from . import tree
            op, anim, skip = body.get("op"), body.get("anim"), set(body.get("unsaved") or [])
            try:
                with lock:
                    if op == "home":
                        tree.set_home(ch, anim)
                        said = [f"base pose: {anim}"]
                    elif op == "add":
                        said = tree.add(ch, anim, label=body.get("label"), back=body.get("back", True), skip=skip)
                    elif op == "cut":
                        said = tree.cut(ch, anim, skip=skip)
                    else:
                        return self.send_json({"error": f"unknown op {op}"}, 400)
            except SystemExit as e:
                return self.send_json({"error": str(e)}, 400)
            return self.send_json({"said": said, "character": character_json(Character(ch.dir), root)})

        def link(self, ch, body):
            """With `to`: a link filled in (at/from null = auto). Without: the seams of `next` and every link."""
            from .links import suggest, TOL, JUMP
            from .timing import kept_frames
            rec, names = body["rec"], set(ch.anims())
            try:
                with lock:
                    if body.get("to"):
                        if body["to"] not in names:
                            return self.send_json({"error": f"no animation {body['to']}"}, 400)
                        return self.send_json({"tol": TOL, "jump": JUMP, **suggest(ch, rec, body["to"], at=body.get("at"),
                                                                              spec=body.get("from"))})
                    res = {"tol": TOL, "jump": JUMP, "links": [], "next": None}
                    for ln in rec.get("links") or []:
                        res["links"].append(suggest(ch, rec, ln["to"], at=ln["at"], spec=ln.get("from"))
                                            if ln.get("to") in names else None)
                    if rec.get("next") in names:
                        res["next"] = suggest(ch, rec, rec["next"], at=kept_frames(ch.anim(rec["next"]))[0], spec="end")
                    return self.send_json(res)
            except SystemExit as e:                        # the CLI's messages (no frames there, …)
                return self.send_json({"error": str(e)}, 400)

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Recut: http://127.0.0.1:{port}/  (characters under {root})", flush=True)
    srv.serve_forever()
