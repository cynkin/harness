// The New task screen's run (docs/designs/app-site-design.md, section 3): the cuse website's
// type-to-pixel hero, box-dragged take. A crosshair drags a selection box, "cuse" is typed in
// JetBrains Mono, selected and switched to Silkscreen; the box snaps tight and the last log lines
// stay, dimmed. It plays once per app start; later visits and reduced motion show the end frame.
// Ported from design-system/mockups/round-7/c-stage.html; decorative (aria-hidden), never focusable.

const SVGNS = 'http://www.w3.org/2000/svg';
const PLAYED = 'cuse.hero-played';

const MARKUP = `<defs>
  <pattern id="hero-dots" width="10" height="10" patternUnits="userSpaceOnUse"><circle cx="5" cy="5" r=".55" class="dot"/></pattern>
  <radialGradient id="hero-fadeG" cx="50%" cy="50%" r="55%"><stop offset="0" stop-color="white"/><stop offset="1" stop-color="white" stop-opacity="0"/></radialGradient>
  <mask id="hero-fade"><rect x="-170" y="-95" width="340" height="190" fill="url(#hero-fadeG)"/></mask>
</defs>
<rect data-id="grid" x="-170" y="-95" width="340" height="190" fill="url(#hero-dots)" mask="url(#hero-fade)" opacity="0"/>
<g data-id="log" transform="translate(-162 58)"></g>
<rect data-id="hl" class="dot"/>
<path data-id="box" class="box"/>
<g data-id="hdls"></g>
<text data-id="size" class="readout" text-anchor="end"></text>
<g data-id="minis"></g>
<g data-id="word"></g>
<g data-id="chunks"></g>
<rect data-id="scan" class="acc-fill" width="1.2"/>
<rect data-id="caret" class="acc-fill"/>
<circle data-id="ripple" class="hair" r="0"/>
<g data-id="xhair">
  <path class="hair" d="M-11 0H-3M3 0H11M0 -11V-3M0 3V11"/>
  <rect class="dot" x="-.9" y="-.9" width="1.8" height="1.8"/>
  <text data-id="readout" class="readout" x="8" y="14"></text>
</g>`;

/** The run as an SVG element; it starts once its fonts are ready. */
export function hero() {
  const svg = document.createElementNS(SVGNS, 'svg');
  svg.setAttribute('class', 'hero-run');
  svg.setAttribute('viewBox', '-170 -72 340 176');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.innerHTML = MARKUP;
  // Played already in this app start, or reduced motion: the end frame only. Read when it starts.
  const still = () => {
    let played = false;
    try { played = sessionStorage.getItem(PLAYED) === '1'; sessionStorage.setItem(PLAYED, '1'); } catch { /* storage off: play */ }
    return played || matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.classList.contains('reduce-motion');
  };
  let REDUCED = true;
const clamp01 = t => Math.min(Math.max(t, 0), 1);
const lerp = (a, b, t) => a + (b - a) * t;
const seg = (ms, a, b) => clamp01((ms - a) / (b - a));
const f = n => (+n).toFixed(3);
function bezier(x1, y1, x2, y2) {
  const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
  const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
  const sx = t => ((ax * t + bx) * t + cx) * t, sy = t => ((ay * t + by) * t + cy) * t;
  const dx = t => (3 * ax * t + 2 * bx) * t + cx;
  return x => {
    if (x <= 0) return 0; if (x >= 1) return 1;
    let t = x;
    for (let i = 0; i < 8; i++) { const e = sx(t) - x, d = dx(t); if (Math.abs(e) < 1e-6 || Math.abs(d) < 1e-6) break; t -= e / d; }
    if (t < 0 || t > 1 || Math.abs(sx(t) - x) > 1e-4) { let lo = 0, hi = 1; t = x; for (let i = 0; i < 40; i++) { if (sx(t) < x) lo = t; else hi = t; t = (lo + hi) / 2; } }
    return sy(t);
  };
}
function spring(zeta, hz) {
  const w = 2 * Math.PI * hz, wd = w * Math.sqrt(1 - zeta * zeta);
  return (ms, start) => { const s = (ms - start) / 1000; return s <= 0 ? 0 : 1 - Math.exp(-zeta * w * s) * (Math.cos(wd * s) + (zeta * w / wd) * Math.sin(wd * s)); };
}
function rng(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
function mk(tag, attrs = {}, parent = svg) { const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent.appendChild(e); return e; }
const $ = id => svg.querySelector(`[data-id="${id}"]`);
const E = bezier(0.5, 0, 0.2, 1), E_HOP = bezier(0.2, 0, 0, 1), E_OUT = bezier(0.3, 0, 0, 1);
const FIT = spring(0.7, 3);

// ---------- type: two faces, sized to the same overall width ----------
const WORD = "cuse", BASE = 30, MONO = 0, PIX = 1;
const FACE = [{ family: "JetBrains Mono", size: 96, weight: 600, track: -2 }, { family: "Silkscreen", size: 74, weight: 400, track: 3 }];
const style = k => `font-family:"${FACE[k].family}";font-size:${f(FACE[k].size)}px;font-weight:${FACE[k].weight}`;
// x-height band of each face (ink top / bottom relative to the baseline), for the tight box
const INK = [[-0.54, 0.01], [-0.71, 0.01]];
let W = [[], []], letters = [];
function measure() {
  letters = [...WORD].map(ch => { const t = mk("text", { class: "ltr", x: 0, y: BASE, "text-anchor": "middle" }, $("word")); t.textContent = ch; return t; });
  const width = k => letters.map(t => { t.setAttribute("style", style(k)); return t.getComputedTextLength(); });
  W[MONO] = width(MONO);
  // Size the pixel face so the whole word is as wide in both faces: switching faces doesn't shove the layout.
  const sum = (w, k) => w.reduce((a, b) => a + b, 0) + FACE[k].track * 3;
  const pw = width(PIX); FACE[PIX].size *= sum(W[MONO], MONO) / sum(pw, PIX); W[PIX] = width(PIX);
}
// Centres and extent of the word for a given face per letter, centred on 0.
function layout(faces) {
  const w = faces.map((k, i) => W[k][i]);
  const L = w.reduce((a, b) => a + b, 0) + faces.slice(1).reduce((a, k, j) => a + Math.max(FACE[k].track, FACE[faces[j]].track), 0);
  let x = -L / 2; const x0 = x, c = [];
  faces.forEach((k, i) => { c.push(x + w[i] / 2); x += w[i] + (i < 3 ? Math.max(FACE[k].track, FACE[faces[i + 1]].track) : 0); });
  return { c, x0, x1: x0 + L };
}
const inkY = faces => [BASE + Math.min(...faces.map(k => INK[k][0] * FACE[k].size)), BASE + Math.max(...faces.map(k => INK[k][1] * FACE[k].size))];

// ---------- shared run pieces ----------
const box = $("box"), caret = $("caret"), xhair = $("xhair"), readout = $("readout"), ripple = $("ripple"), grid = $("grid"), sizeT = $("size"), hl = $("hl"), scan = $("scan");
const hdls = [...Array(4)].map(() => mk("rect", { class: "hdl", width: 3.4, height: 3.4 }, $("hdls")));
const minis = [...Array(4)].map(() => mk("rect", { class: "mini" }, $("minis")));
const scr = (x, y) => [Math.round((x + 170) * 4), Math.round((y + 95) * 4)];
const pad4 = n => String(n).padStart(4, "0");
let chunks = [];
function buildChunks() {
  const r = rng(11); $("chunks").replaceChildren(); chunks = [];
  letters.forEach((_, i) => { for (let k = 0; k < 4; k++) chunks.push({ i, el: mk("rect", {}, $("chunks")), dx: r() * 2 - 1, dy: r(), w: 4 + r() * 12, h: 3 + r() * 9, ph: Math.floor(r() * 4) }); });
}
let logEls = [], keepLog = true;
function setLog(lines) {
  $("log").replaceChildren();
  logEls = lines.map(([at, txt, acc], i) => { const t = mk("text", { class: "mono6" + (acc ? " acc" : ""), x: 0, y: i * 8.5 }, $("log")); t.textContent = "› " + txt; t._at = at; return t; });
}
// Crosshair: appears, then two decisive hops to `target`.
function crosshair(ms, target, hideAt, P1 = [30, 44]) {
  const P0 = [118, -60];
  const h1 = E_HOP(seg(ms, 420, 760)), h2 = E_HOP(seg(ms, 900, 1240));
  const x = lerp(lerp(P0[0], P1[0], h1), target[0], h2), y = lerp(lerp(P0[1], P1[1], h1), target[1], h2);
  return { x, y, o: seg(ms, 150, 300) * (1 - seg(ms, hideAt, hideAt + 80)) };
}
function drawXhair(x, y, o, press = 0) {
  xhair.setAttribute("transform", `translate(${f(x)} ${f(y)}) scale(${f(1 - 0.35 * press)})`);
  xhair.style.opacity = f(o);
  const [sx, sy] = scr(x, y); readout.textContent = `${pad4(sx)}, ${pad4(sy)}`;
}
// Selection box: opens from `from` to `loose`, later snaps to `tight`.
function drawBox(ms, from, loose, tight, openAt, fitAt, fadeAt) {
  const op = E_OUT(seg(ms, openAt, openAt + 240)), ft = ms < fitAt ? 0 : FIT(ms, fitAt);
  const b = {};
  for (const k of ["x0", "y0", "x1", "y1"]) b[k] = lerp(lerp(k[0] === "x" ? from[0] : from[1], loose[k], op), tight[k], ft);
  box.setAttribute("d", `M${f(b.x0)} ${f(b.y0)}H${f(b.x1)}V${f(b.y1)}H${f(b.x0)}Z`);
  box.style.opacity = f(ms < openAt ? 0 : 1 - seg(ms, fadeAt, fadeAt + 300));
  [[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]].forEach(([hx, hy], i) => {
    hdls[i].setAttribute("x", f(hx - 1.7)); hdls[i].setAttribute("y", f(hy - 1.7));
    hdls[i].style.opacity = f(seg(ms, openAt + 120, openAt + 240) * (1 - seg(ms, fadeAt - 100, fadeAt + 200)));
  });
  sizeT.setAttribute("x", f(b.x1)); sizeT.setAttribute("y", f(b.y1 + 9));
  sizeT.textContent = `${Math.round((b.x1 - b.x0) * 4)} × ${Math.round((b.y1 - b.y0) * 4)}`;
  sizeT.style.opacity = f(seg(ms, openAt + 160, openAt + 280) * (1 - seg(ms, fadeAt - 100, fadeAt + 200)));
  return b;
}
function drawRipple(ms, at, p) {
  ripple.setAttribute("cx", f(p[0])); ripple.setAttribute("cy", f(p[1]));
  const rp = E_OUT(seg(ms, at, at + 440));
  ripple.setAttribute("r", f(lerp(2, 60, rp))); ripple.style.opacity = ms < at ? 0 : f(0.5 * (1 - rp));
}
function common(ms, fadeAt) {
  grid.setAttribute("opacity", f(lerp(0.4 * seg(ms, 0, 400), 0.16, seg(ms, fadeAt, fadeAt + 500))));
  // The log scrolls: only the latest five lines stay, older ones slide up and out.
  // With "Log stays" the last lines remain, dimmed, instead of fading away.
  const shown = logEls.filter(t => ms >= t._at).length, top = Math.max(0, shown - 5);
  logEls.forEach((t, i) => {
    const slide = top > 0 ? E_OUT(seg(ms, logEls[shown - 1]._at, logEls[shown - 1]._at + 140)) : 1;
    const row = i - top + (top > 0 ? 1 - slide : 0);
    t.setAttribute("y", f(row * 8.5));
    const gone = i < top ? (i === top - 1 ? Math.max(0, 1 - slide * 2) : 0) : 1;
    t.style.opacity = f(seg(ms, t._at, t._at + 120) * gone * lerp(1, keepLog ? 0.55 : 0, seg(ms, fadeAt, fadeAt + 400)));
  });
}
// Select-all highlight between hx0 and hx1; letters under it invert. Pixel chunks break through around a face switch.
function drawHighlight(on, hx0, hx1, y0, y1) {
  hl.setAttribute("x", f(hx0)); hl.setAttribute("width", f(Math.max(0, hx1 - hx0)));
  hl.setAttribute("y", f(y0)); hl.setAttribute("height", f(y1 - y0));
  hl.style.opacity = on ? 1 : 0;
}
function drawChunks(ms, at, centers, faces, only, inverted) {
  chunks.forEach(c => {
    const on = (!only || only.includes(c.i)) && ms >= at - 120 && ms < at + 170 && (Math.floor(ms / 40) + c.ph) % 4 < 2;
    const w = W[faces[c.i]][c.i];
    c.el.setAttribute("x", f(centers[c.i] + c.dx * w * 0.4 - c.w / 2)); c.el.setAttribute("y", f(BASE - 50 + c.dy * 48));
    c.el.setAttribute("width", f(c.w)); c.el.setAttribute("height", f(c.h));
    c.el.setAttribute("fill", inverted ? "var(--bg)" : "currentColor");
    c.el.style.opacity = on ? 1 : 0;
  });
}
function drawLetter(i, face, x, opts = {}) {
  const t = letters[i], st = style(face);
  if (t._st !== st) { t._st = st; t.setAttribute("style", st); }
  t.style.fill = opts.inv ? "var(--bg)" : "";
  t.style.opacity = opts.o ?? 1;
  t.setAttribute("transform", `translate(${f(x)} ${f(opts.dy || 0)})`);
}
// Block caret, mono cell sized.
function drawCaret(x, o) {
  const cw = W[MONO][0];
  caret.setAttribute("x", f(x)); caret.setAttribute("y", f(BASE - 66));
  caret.setAttribute("width", f(cw * 0.6)); caret.setAttribute("height", "78");
  caret.style.opacity = o;
}
const reset = () => { [hl, scan, caret, ripple].forEach(e => e.style.opacity = 0); minis.forEach(m => m.style.opacity = 0); chunks.forEach(c => c.el.style.opacity = 0); };

// ---------- A · type → pixel ----------
// Two ways to make the selection box: it opens out of the crosshair, or the crosshair drags it corner to corner.
let dragMode = false;
const A = {
  get CLK() { return dragMode ? 2080 : 1560; },          // the click into the field
  get T() { return this.CLK + 3040; },
  get fade() { return this.CLK + 2340; },
  log() {
    const [x, y] = scr(L0.x0 + 2, MID0), C = this.CLK, tail = [[C, `click(${x}, ${y})`], [C + 140, 'type("cuse")'], [C + 820, "select_all()"], [C + 1140, 'set_font("Silkscreen")'], [C + 1940, "done", 1]];
    if (!dragMode) return [[120, "screenshot()"], [420, `move_to(${x}, ${y})`], ...tail];
    const [ax, ay] = scr(LOOSE().x0, LOOSE().y0), [bx, by] = scr(LOOSE().x1, LOOSE().y1);
    return [[120, "screenshot()"], [420, `move_to(${ax}, ${ay})`], [1280, `drag_to(${bx}, ${by})`], ...tail];
  },
  render(ms) {
    const C = this.CLK, KEY0 = C + 220, KEY = 115, SEL = C + 860, SW = C + 1220, REL = C + 1460, FITAT = C + 1780;
    const mono = layout([0, 0, 0, 0]), pix = layout([1, 1, 1, 1]);
    const tgt = [mono.x0 + 2, MID0], loose = LOOSE();
    const [iy0, iy1] = inkY([1, 1, 1, 1]);
    const tight = { x0: pix.x0 - 3, y0: iy0 - 3, x1: pix.x1 + 3, y1: iy1 + 3 };
    let x, y, o, press;
    if (!dragMode) {
      const ch = crosshair(ms, tgt, C); x = ch.x; y = ch.y; o = ch.o; press = seg(ms, C - 40, C + 40);
      drawBox(ms, [ch.x, ch.y], loose, tight, 1260, FITAT, this.fade);
      box.style.strokeDasharray = "none";
    } else {
      // Hop to the top-left corner, press, drag to the bottom-right, release, hop to the field and click.
      const ch = crosshair(ms, [loose.x0, loose.y0], C, [loose.x0 + 64, loose.y0 + 24]);
      const dr = E(seg(ms, 1320, 1760)), go = E_HOP(seg(ms, 1840, 2040));
      x = lerp(lerp(ch.x, loose.x1, dr), tgt[0], go); y = lerp(lerp(ch.y, loose.y1, dr), tgt[1], go); o = ch.o;
      const held = ms >= 1260 && ms < 1800;
      press = held ? 0.25 : seg(ms, C - 40, C + 40);
      const from = { x0: loose.x0, y0: loose.y0, x1: lerp(loose.x0, loose.x1, dr), y1: lerp(loose.y0, loose.y1, dr) };
      // drawBox with the dragged rect as its "loose" box, already fully open.
      const b = drawBox(ms, [loose.x0, loose.y0], from, tight, 0, FITAT, this.fade);
      box.style.opacity = f(ms < 1300 ? 0 : 1 - seg(ms, this.fade, this.fade + 300));
      box.style.strokeDasharray = ms < 1800 ? "3 2" : "none";
      box.style.strokeDashoffset = f(-ms / 40);
      hdls.forEach(h => h.style.opacity = f(seg(ms, 1800, 1900) * (1 - seg(ms, this.fade - 100, this.fade + 200))));
      sizeT.style.opacity = f(seg(ms, 1320, 1400) * (1 - seg(ms, this.fade - 100, this.fade + 200)));
    }
    drawXhair(x, y, o, press);
    // While dragging, the size readout speaks for the cursor, so its coordinates step aside.
    readout.style.opacity = dragMode && ms >= 1300 ? f(seg(ms, 1900, 2000)) : 1;
    if (dragMode && ms < 1840) sizeT.setAttribute("x", f(+sizeT.getAttribute("x") - 5));
    drawRipple(ms, C, tgt);
    const typed = ms < KEY0 ? 0 : Math.min(4, Math.floor((ms - KEY0) / KEY) + 1);
    const blink = Math.floor(ms / 260) % 2 === 0;
    drawCaret(typed ? mono.c[typed - 1] + W[0][typed - 1] / 2 + 1 : mono.x0, ms < C + 40 || ms >= SEL ? 0 : (ms < KEY0 || ms > KEY0 + 4 * KEY) ? (blink ? 1 : 0) : 1);
    const hx1 = lerp(mono.x0 - 5, mono.x1 + 5, E(seg(ms, SEL, SEL + 240)));
    const hx0 = lerp(mono.x0 - 5, mono.x1 + 5, E(seg(ms, REL, REL + 260)));
    const hlOn = ms >= SEL && ms < REL + 260;
    drawHighlight(hlOn, hx0, hx1, BASE - 74, BASE + 12);
    const faces = [0, 1, 2, 3].map(() => ms < SW ? MONO : PIX), lay = ms < SW ? mono : pix;
    letters.forEach((_, i) => drawLetter(i, faces[i], lay.c[i], { o: i < typed ? 1 : 0, inv: hlOn && lay.c[i] > hx0 && lay.c[i] < hx1 }));
    drawChunks(ms, SW, lay.c, faces, null, true);
    common(ms, this.fade);
  },
};
const LOOSE = () => { const m = layout([0, 0, 0, 0]); return { x0: m.x0 - 16, y0: BASE - 80, x1: m.x1 + 16, y1: BASE + 18 }; };

// ---------- one clock (no scrubber on the page) ----------
let L0, MID0;
const take = A;
let t0 = 0, playing = false, raf = 0;
const show = ms => { reset(); take.render(ms); };
const tick = ts => { if (!svg.isConnected) { playing = false; return; } let ms = Math.max(0, ts - t0); if (ms >= take.T) { ms = take.T; playing = false; } show(ms); if (playing) raf = requestAnimationFrame(tick); };
function play() { cancelAnimationFrame(raf); if (REDUCED) { show(take.T); return; } playing = true; t0 = performance.now(); show(0); raf = requestAnimationFrame(tick); }
// Text is measured, so the run starts only once the element is laid out: in the page and shown.
// At launch the screen is drawn under html.booting (display: none): measured then, every width
// was 0 and the word collapsed into a heap until a later redraw (fixed 6 Dec).
const shown = () => svg.isConnected && svg.getBoundingClientRect().width > 0;
const attached = () => new Promise((ok) => { const wait = () => (shown() ? ok() : requestAnimationFrame(wait)); wait(); });
attached().then(() => Promise.all(FACE.map(s => document.fonts.load(`${s.weight} ${s.size}px "${s.family}"`, WORD)))).catch(() => {}).then(() => document.fonts.ready).then(() => {
  if (!svg.isConnected) return;
  measure(); buildChunks();
  L0 = layout([0, 0, 0, 0]); MID0 = BASE + (INK[0][0] * FACE[0].size) / 2;
  dragMode = true; keepLog = true; setLog(A.log());
  $("log").setAttribute("transform", `translate(${f(L0.x0 - 16)} 64)`);
  REDUCED = still();
  play();
});
  return svg;
}
