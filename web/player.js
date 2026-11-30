// Recut animation player — the reference for engines reading "recut-anim" 1 (see recutlib/export.py).
// No packages: canvas 2D. A port to Godot / Unity is this file's tick(), link() and draw() in their language.
//
//   const lib = await loadRecut('knight.anim.json');
//   const k = new RecutSprite(lib); k.x = 400; k.y = 500; k.start();   // the base pose (lib.data.home)
//   k.link('attack');                             // an action from it: a link of the base pose, by label
//   k.onMark = (mark, anim) => sfx(mark);        // 'contact', 'step' … on the step they are drawn
//   on input:  k.link('release') || buffer('release');   // false: not inside a link's window now
//   every display tick (60 a second): k.tick();   every frame: k.draw(ctx, { boxes: true });

export async function loadRecut(url) {
  const data = await (await fetch(url)).json();
  if (data.format !== 'recut-anim') throw new Error(`${url} is not a recut-anim file`);
  const base = new URL('.', new URL(url, location.href));
  const images = await Promise.all(data.atlases.map(a => new Promise((res, rej) => {
    const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = new URL(a.file, base).href;
  })));
  return { data, images };
}

export class RecutSprite {
  constructor(lib) {
    this.lib = lib; this.x = 0; this.y = 0;
    this.facing = lib.data.facing;     // 'left' | 'right': where it should look; the art looks lib.data.facing
    this.name = null; this.i = 0; this.left = 0; this.finished = false;
    this.onEnd = null;                 // (name) => called when a one-shot ends (before `next` starts)
    this.onMark = null;                // (mark, name) => a named frame is drawn: a contact, a footstep
    this.followNext = true;            // a one-shot goes on to its `next` animation
  }
  get flip() { return this.facing !== this.lib.data.facing; }
  get anim() { return this.lib.data.anims[this.name]; }
  get step() { return this.anim?.seq[this.i]; }

  /** The base pose of the animation tree (or the first animation when there is none). */
  start() { this.play(this.lib.data.home || Object.keys(this.lib.data.anims)[0]); }
  get atHome() { return this.name === this.lib.data.home; }
  /** Start an animation on step `at` (0: the beginning). The fighter stays where it is. */
  play(name, at = 0) {
    if (!this.lib.data.anims[name]) throw new Error(`no animation ${name}`);
    this.name = name; this.finished = false; this.enter(at, false);
  }
  enter(i, move = true) {
    this.i = i; const s = this.step; this.left = s.t;
    if (move) { this.x += this.flip ? -s.move[0] : s.move[0]; this.y += s.move[1]; }
    for (const m of s.marks || []) this.onMark?.(m, this.name);
  }
  /** The links that may be taken now: the current step is inside their window. */
  links() {
    return (this.anim?.links || []).filter(l => !l.from || l.from.some(([a, b]) => this.i >= a && this.i <= b));
  }
  /** Take a link by its label or its target's name; false when none is open on this step. */
  link(labelOrName) {
    const l = this.links().find(l => l.label === labelOrName) || this.links().find(l => l.to === labelOrName);
    if (!l || !this.lib.data.anims[l.to]) return false;
    this.play(l.to, l.at);
    return true;
  }
  canLink(labelOrName) { return this.links().some(l => l.label === labelOrName || l.to === labelOrName); }
  /** One display tick (1/60 s). */
  tick() {
    if (!this.name || this.finished) return;
    if (--this.left > 0) return;
    const a = this.anim;
    if (this.i + 1 < a.seq.length) return this.enter(this.i + 1);
    if (a.loop) return this.enter(0);
    this.onEnd?.(this.name);
    if (this.followNext && a.next && this.lib.data.anims[a.next]) this.play(a.next); else this.finished = true;
  }
  /** Boxes on the current step in world coordinates: [{kind, x, y, w, h}]. */
  boxes() {
    const bx = this.step?.boxes || {}, res = [];
    for (const [kind, list] of Object.entries(bx)) for (const [x, y, w, h] of list)
      res.push({ kind, x: this.x + (this.flip ? -x - w : x), y: this.y + y, w, h });
    return res;
  }
  draw(ctx, { boxes = false } = {}) {
    const s = this.step; if (!s) return;
    const fr = this.lib.data.frames[s.f], img = this.lib.images[fr.a];
    const dx = this.flip ? -s.x - fr.w : s.x;
    ctx.save();
    if (this.flip) { ctx.translate(this.x + dx + fr.w, this.y + s.y); ctx.scale(-1, 1); ctx.drawImage(img, fr.x, fr.y, fr.w, fr.h, 0, 0, fr.w, fr.h); }
    else ctx.drawImage(img, fr.x, fr.y, fr.w, fr.h, this.x + dx, this.y + s.y, fr.w, fr.h);
    ctx.restore();
    if (boxes) for (const b of this.boxes()) {
      ctx.strokeStyle = b.kind === 'hit' ? '#ff5a4a' : b.kind === 'body' ? '#5aa9ff' : '#e8a64e';
      ctx.lineWidth = 2; ctx.strokeRect(b.x, b.y, b.w, b.h);
    }
  }
}
