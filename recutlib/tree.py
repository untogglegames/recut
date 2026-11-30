"""The animation tree: a base pose the character keeps returning to, and what starts from it.

    character.json  "home": "idle"          the base pose (any animation; usually a loop)

Nothing else is new: the tree is read from what the animations already say —
    a link from the base pose   an action that starts from it   (its label: the game's event, "attack")
    next                        the action goes on into the next part when this one ends
    a link out of a loop        how a held part ends               (block_pose —release→ block_out)
    next / a link to the base   the action comes back

    idle ★ ↻
    ├─ attack: slash                     ⤶ back
    ├─ block: block_in → block_pose ↻
    │     release: block_out             ⤶ back
    └─ jump: jump_start → jump_air ↻
          land: jump_land                ⤶ back

It fits any game: a platformer's idle with run and jump, a top-down hero's idle with walk, talk and
use, a fighter's stance with its moves. When an action is taken is the game's business (the labels
name the events); Recut keeps which part follows which and where the poses meet (links.py).

`add` starts an animation from the base pose — a link from the base into its first frame (the clips of a
generator start in the stance), labelled with its name unless told otherwise — and, with `back`, ends
the action's chain in the base pose (`next`), unless that chain ends in a loop: a loop needs a way out,
and that is said, not guessed.
"""
from .timing import kept_frames


def home(ch):
    h = ch.data.get("home")
    return h if h in ch.anims() else None


def _edges(recs, a):
    rec = recs[a]
    out = [(ln["to"], ln.get("label"), "link") for ln in rec.get("links") or [] if ln.get("to") in recs]
    if rec.get("next") in recs:
        out.append((rec["next"], None, "next"))
    return out


def build(ch, recs=None):
    """{home, nodes: [{anim, depth, via (link|next|None), label, loop, back, ref}], loose: [names]}.
    `ref`: shown again where a second way leads to it (not walked twice); `back`: it returns to the base."""
    recs = recs or {n: ch.anim(n) for n in ch.anims()}
    h = home(ch)
    nodes, seen = [], set()

    def walk(a, depth, via, label):
        seen.add(a)
        kids, back = [], False
        for b, lab, kind in _edges(recs, a):
            if b == h and a != h:
                back = True
            elif b != a:
                kids.append((b, lab, kind))
        nodes.append({"anim": a, "depth": depth, "via": via, "label": label, "loop": bool(recs[a].get("loop")),
                      "back": back, "ref": False})
        for b, lab, kind in kids:
            if b in seen:
                nodes.append({"anim": b, "depth": depth + 1, "via": kind, "label": lab, "loop": bool(recs[b].get("loop")),
                              "back": False, "ref": True})
            else:
                walk(b, depth + 1, kind, lab)
    if h:
        walk(h, 0, None, None)
    return {"home": h, "nodes": nodes, "loose": [n for n in recs if n not in seen]}


def chain_end(recs, a, home=None):
    """Where an action's chain of `next` stops: the last part, or a loop (that has to be left by a link)."""
    seen = set()
    while a not in seen:
        seen.add(a)
        rec = recs[a]
        if rec.get("loop") or rec.get("next") not in recs or rec.get("next") == home:
            return a
        a = rec["next"]
    return a


def problems(ch, recs=None):
    """Loops in the tree with no way out but the base pose itself — the character would be stuck there."""
    recs = recs or {n: ch.anim(n) for n in ch.anims()}
    t = build(ch, recs)
    res = []
    for nd in t["nodes"]:
        a = nd["anim"]
        if nd["ref"] or a == t["home"] or not nd["loop"]:
            continue
        if not any(b != a for b, _, _ in _edges(recs, a)):
            res.append(f"{a} loops with no way out: recut.py link <char> {a} <next part> label=<event>")
    return res


def set_home(ch, anim):
    if anim not in ch.anims():
        raise SystemExit(f"no animation {anim}: {', '.join(ch.anims())}")
    ch.data["home"] = anim
    ch.save()


def add(ch, anim, label=None, back=True, skip=()):
    """Start `anim` from the base pose; with `back`, come back to it at the end of the chain. Returns
    [(what was done or said)]. `skip`: animations not to write (the page has unsaved changes there)."""
    from .links import suggest
    h = home(ch)
    if not h:
        raise SystemExit("no base pose: recut.py tree <char> home=<anim>")
    if anim == h:
        raise SystemExit(f"{anim} is the base pose itself")
    recs = {n: ch.anim(n) for n in ch.anims()}
    if anim not in recs:
        raise SystemExit(f"no animation {anim}")
    writes, said = {}, []
    hr = recs[h]
    links = hr.setdefault("links", [])
    old = next((ln for ln in links if ln["to"] == anim), None)
    label = label or (old or {}).get("label") or anim
    if old:
        old["label"] = label
        said.append(f"{h} —{label}→ {anim} (was there; label set)")
    else:
        first = kept_frames(recs[anim])[0]
        s = suggest(ch, hr, anim, at=first)
        links.append({"to": anim, "at": first, "label": label})
        said.append(f"{h} —{label}→ {anim}: from any frame of {h}, enters on {first} (seam: worst {s['fit']:.3f})")
    writes[h] = hr
    if back:                                       # every branch of the action ends in the base pose
        seen = set()

        def close(a):
            end = chain_end(recs, a, h)
            if end in seen:
                return
            seen.add(end)
            er = writes.get(end, recs[end])
            if er.get("loop"):                     # a held part: its ways out end the action
                outs = [ln["to"] for ln in er.get("links") or [] if ln["to"] in recs and ln["to"] not in (h, end)]
                if not outs and h not in [ln["to"] for ln in er.get("links") or []]:
                    said.append(f"{end} loops with no way out: recut.py link <char> {end} <next part> label=<event>")
                for b in outs:
                    close(b)
            elif er.get("next") == h:
                said.append(f"{end} already comes back to {h}")
            else:
                er["next"] = h
                writes[end] = er
                said.append(f"{end} comes back to {h} when it ends (next)")
        close(anim)
    blocked = [n for n in writes if n in skip]
    if blocked:
        raise SystemExit(f"unsaved changes in {', '.join(blocked)}: save or revert first")
    for n, r in writes.items():
        ch.save_anim(n, r)
    return said


def cut(ch, anim, skip=()):
    """Not started from the base pose any more (its own links and next stay)."""
    h = home(ch)
    if not h:
        raise SystemExit("no base pose")
    hr = ch.anim(h)
    before = len(hr.get("links") or [])
    hr["links"] = [ln for ln in hr.get("links") or [] if ln["to"] != anim]
    if len(hr["links"]) == before:
        raise SystemExit(f"{anim} does not start from {h}")
    if h in skip:
        raise SystemExit(f"unsaved changes in {h}: save or revert first")
    if not hr["links"]:
        del hr["links"]
    ch.save_anim(h, hr)
    return [f"{anim} no longer starts from {h}"]


def describe(ch):
    """The tree as text, with what isn't in it."""
    t = build(ch)
    if not t["home"]:
        return ["no base pose yet: recut.py tree <char> home=<anim>  (the pose the character keeps returning to, e.g. idle)"]
    lines = []
    for nd in t["nodes"]:
        pad = "   " * nd["depth"]
        head = "" if nd["via"] is None else (f"{nd['label']}: " if nd["label"] else "→ ")
        lines.append(f"{pad}{head}{nd['anim']}" + (" ★ base" if nd["depth"] == 0 else "") + (" ↻" if nd["loop"] else "")
                     + (" (also above)" if nd["ref"] else "") + ("   ⤶ back" if nd["back"] else ""))
    if t["loose"]:
        lines.append("not in the tree: " + ", ".join(t["loose"]) + "   → recut.py tree <char> add <anim> [label=…]")
    lines += ["warning: " + p for p in problems(ch)]
    return lines
