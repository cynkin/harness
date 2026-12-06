// The New task screen's background (docs/designs/app-site-design.md, section 3): the website's
// fixed 28 px grid of faint lines and dots. Cells the pointer crosses fill briefly (the pixel
// trail); a click sends a small diamond of cells. Behind its host only, drawn on one canvas, idle
// when nothing moves. No trail on touch or with reduced motion. Colours come from the tokens.

const CELL = 28, LIFE = 650;

/** A canvas for `host` (positioned), which draws the grid and follows the pointer over `host`. */
export function pixelGrid(host) {
  const canvas = document.createElement('canvas');
  canvas.className = 'pixel-grid';
  canvas.setAttribute('aria-hidden', 'true');
  const ctx = canvas.getContext('2d');
  const root = document.documentElement;
  const cells = new Map();
  let col = {}, raf = 0, last = null, W = 0, H = 0;

  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches || root.classList.contains('reduce-motion');
  const colours = () => {
    const cs = getComputedStyle(root);
    col = { line: cs.getPropertyValue('--grid-line').trim(), dot: cs.getPropertyValue('--grid-dot').trim(), ink: cs.getPropertyValue('--text').trim() };
  };
  const size = () => {
    const d = Math.min(devicePixelRatio || 1, 2);
    W = canvas.clientWidth; H = canvas.clientHeight;
    canvas.width = Math.round(W * d); canvas.height = Math.round(H * d);
    ctx.setTransform(d, 0, 0, d, 0, 0);
  };
  const frame = (now) => {
    raf = 0;
    if (!canvas.isConnected) { stop(); return; }
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = col.line;
    for (let x = CELL; x < W; x += CELL) ctx.fillRect(x, 0, 1, H);
    for (let y = CELL; y < H; y += CELL) ctx.fillRect(0, y, W, 1);
    ctx.fillStyle = col.dot;
    for (let x = CELL; x < W; x += CELL) for (let y = CELL; y < H; y += CELL) ctx.fillRect(x - 0.5, y - 0.5, 2, 2);
    if (cells.size) {
      ctx.fillStyle = col.ink;
      for (const [k, t] of cells) {
        const age = now - t;
        if (age > LIFE) { cells.delete(k); continue; }
        if (age < 0) continue;
        const [cx, cy] = k.split(',').map(Number), life = 1 - age / LIFE;
        ctx.globalAlpha = 0.09 * life * life;
        ctx.fillRect(cx * CELL + 1, cy * CELL + 1, CELL - 1, CELL - 1);
      }
      ctx.globalAlpha = 1;
      if (cells.size) raf = requestAnimationFrame(frame);
    }
  };
  const kick = () => { if (!raf) raf = requestAnimationFrame(frame); };
  const mark = (cx, cy, t) => { const k = `${cx},${cy}`, o = cells.get(k); if (o === undefined || o < t) cells.set(k, t); };
  const at = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };

  const move = (e) => {
    if (e.pointerType === 'touch' || still()) return;
    const now = performance.now(), p = at(e);
    if (last) {
      const n = Math.ceil(Math.hypot(p[0] - last[0], p[1] - last[1]) / (CELL / 2));
      for (let i = 1; i <= n; i++) mark(Math.floor((last[0] + (p[0] - last[0]) * i / n) / CELL), Math.floor((last[1] + (p[1] - last[1]) * i / n) / CELL), now);
    } else mark(Math.floor(p[0] / CELL), Math.floor(p[1] / CELL), now);
    last = p; kick();
  };
  const leave = () => { last = null; };
  const down = (e) => {
    if (e.pointerType === 'touch' || still()) return;
    const now = performance.now(), [x, y] = at(e), cx = Math.floor(x / CELL), cy = Math.floor(y / CELL);
    for (let dx = -3; dx <= 3; dx++) for (let dy = -3; dy <= 3; dy++) { const d = Math.abs(dx) + Math.abs(dy); if (d <= 3) mark(cx + dx, cy + dy, now + d * 45); }
    kick();
  };
  const ro = new ResizeObserver(() => { size(); kick(); });
  const mo = new MutationObserver(() => { colours(); kick(); });
  const stop = () => { ro.disconnect(); mo.disconnect(); host.removeEventListener('pointermove', move); host.removeEventListener('pointerleave', leave); host.removeEventListener('pointerdown', down); cancelAnimationFrame(raf); };

  host.addEventListener('pointermove', move);
  host.addEventListener('pointerleave', leave);
  host.addEventListener('pointerdown', down);
  mo.observe(root, { attributes: true, attributeFilter: ['data-theme', 'class'] });
  const themeQuery = matchMedia('(prefers-color-scheme: dark)');
  themeQuery.addEventListener?.('change', () => { colours(); kick(); });
  requestAnimationFrame(() => { colours(); size(); ro.observe(canvas); kick(); });
  return canvas;
}
