// The browser pointer (docs/designs/live-view.md, B): the agent's hand drawn over a visible page.
//
// Display only. It runs in an isolated world (agent/web/page.py, POINTER_WORLD), so the page's
// own scripts can neither call it nor read its state. It draws in one host element on
// <html>, <cuse-pointer data-cuse-pointer aria-hidden="true">, behind a closed shadow root,
// with pointer-events off everywhere: it dispatches no events, takes no input and forwards
// none. Text goes in with textContent only. The harness never reads anything back from it.
//
// Idempotent: evaluated again before every call, it keeps the one instance per world.
globalThis.__cusePointer ||= (() => {
  const page = $(document);                 // $: page.py, MEMBERS
  const ACCENT = '#3b5bdb';
  const CSS = `
:host { all: initial !important; position: fixed !important; inset: 0 auto auto 0 !important;
  width: 0 !important; height: 0 !important; overflow: visible !important; display: block !important;
  z-index: 2147483647 !important; pointer-events: none !important; contain: none !important; }
* { box-sizing: border-box; pointer-events: none !important; user-select: none; }
.root { position: fixed; inset: 0; pointer-events: none; font: 500 12.5px/1.2 "Segoe UI", system-ui,
  -apple-system, sans-serif; color: #fff; --accent: ${ACCENT}; }
.root.hidden { visibility: hidden; }
.frame { position: fixed; inset: 0; border: 3px solid var(--accent); border-radius: 2px;
  box-shadow: inset 0 0 18px rgba(59, 91, 219, .35); animation: pulse 2.4s ease-in-out infinite; }
@keyframes pulse { 0%, 100% { opacity: .55 } 50% { opacity: 1 } }
.pill { position: fixed; left: 50%; bottom: 14px; transform: translateX(-50%); display: flex;
  align-items: center; gap: 9px; max-width: min(560px, calc(100vw - 32px)); padding: 7px 12px 7px 9px;
  border-radius: 999px; background: rgba(17, 20, 32, .92); border: 1px solid rgba(255, 255, 255, .12);
  box-shadow: 0 6px 24px rgba(0, 0, 0, .28), 0 0 0 1px rgba(59, 91, 219, .35);
  backdrop-filter: blur(6px); white-space: nowrap; }
.mark { width: 16px; height: 16px; flex: none; border-radius: 50%;
  background: radial-gradient(circle at 35% 35%, #8ea6ff, var(--accent) 60%, #22389a);
  box-shadow: 0 0 8px rgba(91, 123, 255, .8); }
.brand { font-weight: 700; letter-spacing: .02em; }
.step { overflow: hidden; text-overflow: ellipsis; min-width: 0; color: rgba(255, 255, 255, .92); }
.sep { width: 1px; height: 14px; background: rgba(255, 255, 255, .22); flex: none; }
.stop { color: rgba(255, 255, 255, .62); flex: none; }
.hand { position: fixed; left: 0; top: 0; width: 0; height: 0; opacity: 0;
  transition: transform var(--glide, 250ms) cubic-bezier(.22, .9, .32, 1), opacity 160ms ease-out; }
.hand.on { opacity: 1; }
.hand svg { position: absolute; left: -2px; top: -1px; width: 22px; height: 26px; overflow: visible;
  filter: drop-shadow(0 0 6px rgba(76, 110, 245, .85)) drop-shadow(0 1px 1.5px rgba(0, 0, 0, .45)); }
.hand .tag { position: absolute; left: 20px; top: 22px; padding: 3px 8px; border-radius: 999px;
  background: var(--accent); font-size: 11.5px; white-space: nowrap; opacity: 0; transform: translateY(-3px);
  transition: opacity 140ms, transform 140ms; box-shadow: 0 2px 10px rgba(0, 0, 0, .25); }
.hand .tag.on { opacity: 1; transform: none; }
.hand .tag.on::after { content: ''; display: inline-block; width: 1ch; animation: dots 1s steps(4) infinite;
  overflow: hidden; vertical-align: bottom; }
@keyframes dots { 0% { width: 0 } 100% { width: 1.2em } }
.box { position: fixed; border-radius: 7px; opacity: 0; transition: opacity 180ms ease-out; }
.box.halo { border: 2px solid rgba(91, 123, 255, .75); box-shadow: 0 0 0 4px rgba(59, 91, 219, .18),
  0 0 16px rgba(59, 91, 219, .45); }
.box.hit { border: 2px solid var(--accent); box-shadow: 0 0 0 3px rgba(59, 91, 219, .25); }
.box.on { opacity: 1; }
.ripple { position: fixed; width: 44px; height: 44px; margin: -22px 0 0 -22px; border-radius: 50%;
  border: 2px solid var(--accent); background: rgba(59, 91, 219, .18); animation: ripple 520ms ease-out forwards; }
@keyframes ripple { from { transform: scale(.2); opacity: 1 } to { transform: scale(1.6); opacity: 0 } }
.chev { position: fixed; left: 50%; width: 34px; height: 34px; margin-left: -17px; border-radius: 50%;
  background: rgba(17, 20, 32, .85); box-shadow: 0 0 12px rgba(59, 91, 219, .7); display: grid;
  place-items: center; animation: chev 700ms ease-out forwards; }
.chev.down { bottom: 64px; } .chev.up { top: 18px; }
.chev svg { width: 16px; height: 16px; }
.chev.up svg { transform: rotate(180deg); }
@keyframes chev { 0% { opacity: 0; transform: translateY(0) } 25% { opacity: 1 } 100% { opacity: 0; transform: translateY(6px) } }
.still .frame, .still .ripple, .still .chev, .still .tag.on::after { animation: none !important; }
.still .hand, .still .box, .still .tag { transition: none !important; }
.still .ripple, .still .chev { opacity: .9; }
`;
  const ARROW = '<svg viewBox="0 0 22 26"><path d="M2 1.5 L2 20.5 L7.2 15.6 L10.6 23.4 L14 21.9 ' +
    'L10.7 14.3 L17.6 14.1 Z" fill="#fff" stroke="' + ACCENT + '" stroke-width="1.7" stroke-linejoin="round"/></svg>';
  const CHEVRON = '<svg viewBox="0 0 16 16"><path d="M3.5 6 L8 10.5 L12.5 6" fill="none" stroke="#fff" ' +
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  const TAGS = {type: 'typing', select: 'choosing', key: 'keys', drag: 'dragging'};
  let host = null, root = null, els = null, at = null, hidden = false, step = '';
  const timers = new Set();
  const later = (ms, f) => { const t = setTimeout(() => { timers.delete(t); f(); }, ms); timers.add(t); };
  const still = () => { try { return matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (_) { return false; } };
  const make = (cls, parent = root, html) => {
    const e = page.createElement('div');
    e.className = cls;
    if (html) e.innerHTML = html;           // fixed markup of ours only, never page text
    parent.appendChild(e);
    return e;
  };

  // The host, made once and made again when the page removed it (at most once per call).
  const mount = () => {
    if (host && host.isConnected) return true;
    const doc = page.documentElement;
    if (!doc) return false;
    host = page.createElement('cuse-pointer');
    host.setAttribute('data-cuse-pointer', '');
    host.setAttribute('aria-hidden', 'true');
    const shadow = host.attachShadow({mode: 'closed'});
    const style = page.createElement('style');
    style.textContent = CSS;
    shadow.appendChild(style);
    root = page.createElement('div');
    root.className = 'root' + (still() ? ' still' : '') + (hidden ? ' hidden' : '');
    shadow.appendChild(root);
    const frame = make('frame');
    const halo = make('box halo'), hit = make('box hit');
    const hand = make('hand', root, ARROW);
    const tag = make('tag', hand);
    const pill = make('pill');
    make('mark', pill);
    const brand = make('brand', pill); brand.textContent = 'cuse';
    make('sep', pill);
    const stepEl = make('step', pill);
    make('sep', pill);
    const stop = make('stop', pill); stop.textContent = 'Stop in the app';
    els = {frame, halo, hit, hand, tag, pill, step: stepEl};
    els.step.textContent = step || 'Working';
    if (at) place(at[0], at[1], 0);
    doc.appendChild(host);
    return true;
  };

  const place = (x, y, glide) => {
    els.hand.style.setProperty('--glide', (still() ? 0 : glide) + 'ms');
    els.hand.style.transform = `translate(${x}px, ${y}px)`;
    els.hand.classList.add('on');
  };

  // The element under (x, y) in the page, for the halo or the outline. Read here, in the
  // overlay's own world, for drawing only; nothing of it goes back to the harness.
  const boxAt = (x, y) => {
    let e = null;
    try { e = page.elementFromPoint(x, y); } catch (_) {}
    if (!e || e === page.body || e === page.documentElement) return null;
    const r = $(e).getBoundingClientRect();
    if (r.width * r.height > innerWidth * innerHeight * 0.5) return null;   // a whole panel: no box
    return r;
  };
  const outline = (el, r) => {
    if (!r) { el.classList.remove('on'); return; }
    const pad = 4;
    Object.assign(el.style, {left: (r.left - pad) + 'px', top: (r.top - pad) + 'px',
                             width: (r.width + 2 * pad) + 'px', height: (r.height + 2 * pad) + 'px'});
    el.classList.add('on');
  };

  const show = a => {
    if (!mount()) return false;
    a = a || {};
    root.classList.toggle('still', still());
    if (typeof a.step === 'string' && a.step) {
      step = a.step.slice(0, 60);
      els.step.textContent = step;
    }
    const kind = a.kind || 'step', x = +a.x, y = +a.y, glide = Math.max(0, Math.min(+a.glide || 0, 300));
    const pointAt = Number.isFinite(x) && Number.isFinite(y);
    els.tag.classList.remove('on');
    if (pointAt) {
      if (!at) { place(x, y, 0); } else { place(x, y, glide); }
      at = [x, y];
      const r = boxAt(x, y);
      outline(els.hit, null);
      outline(els.halo, kind === 'hover' || kind === 'click' || kind === 'type' || kind === 'select' ? r : null);
      if (kind === 'click' || kind === 'type' || kind === 'select' || kind === 'drag') {
        later(still() ? 0 : glide, () => {
          if (!els) return;
          outline(els.halo, null);
          outline(els.hit, r);
          const ring = make('ripple');
          ring.style.left = x + 'px';
          ring.style.top = y + 'px';
          later(600, () => ring.remove());
          later(900, () => els && outline(els.hit, null));
        });
      }
    }
    if (TAGS[kind]) {
      els.tag.textContent = TAGS[kind];
      els.tag.classList.add('on');
      later(1600, () => els && els.tag.classList.remove('on'));
    }
    if (kind === 'scroll') {
      const c = make('chev ' + (a.way === 'up' ? 'up' : 'down'), root, CHEVRON);
      later(750, () => c.remove());
      outline(els.halo, null);
    }
    return true;
  };

  // Hidden for a screenshot taken for the model or the checker; resolved once a frame
  // without it has been drawn (or after 120 ms, as a background tab draws seldom).
  const hide = () => {
    hidden = true;
    if (root) root.classList.add('hidden');
    return new Promise(done => {
      let n = 0;
      const t = setTimeout(done, 120);
      const tick = () => (++n >= 2 ? (clearTimeout(t), done()) : requestAnimationFrame(tick));
      requestAnimationFrame(tick);
    });
  };
  const unhide = () => { hidden = false; if (root) root.classList.remove('hidden'); return true; };

  // At a new document: the border and the pill as soon as there is a page to draw on.
  const start = () => { try { mount(); } catch (_) {} };
  if (page.documentElement) start();
  else page.addEventListener('readystatechange', start, {once: true});

  return {show, hide, unhide};
})();
