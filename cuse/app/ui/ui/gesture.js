// Was it the person's own press? (docs/designs/app-v4.md, Safety.) The page's part of the rule that
// the agent never answers its own approval nor widens its own gate.
//
// A press is bound to one control, and only when it cannot have been steered there:
// - a trusted `pointerdown` on the control, after the pointer had rested on that control for
//   DWELL ms (SETTLE ms when the control came to a still pointer), with the control where it was
//   when the pointer came onto it and the window not
//   moved, resized or shown in the last SETTLE ms. So a program that slides the floating approval
//   (or a card, or the window) under a still pointer gets nothing from the next click;
// - or the app's own key handler arming it inside a trusted keydown (`armKey`: keys 1 to 9 on the
//   run's card (an approval's answers, a question's options), Ctrl+Enter in a question's or the composer's box, Enter in "Other…" or the
//   composer), and only while the keyboard focus is where the person put it: any focus move that
//   neither the page's own code nor a pointer press just made (UI Automation SetFocus, a window
//   switch) stops keys counting until the next pointer press; only 1 to 9 on a question's options go on
//   counting (the owner, 26 Dec). Enter and Space on a focused button
//   never count: a program can move the focus onto Allow and let the person's Enter through. On an
//   approval or a question such a press has Windows ask instead (`byWindows`: a UAC prompt that no
//   program can answer).
// The trusted click, change or submit that follows on that control makes the press live for the
// handler it runs: `byHand(button)` says yes once, and every write the handler sends carries the
// press (`pressHeader`, sent as X-Cuse-Press: its kind and age), which the server matches against
// the press its hooks saw (cuse/app/answer_guard.py). A trusted click, change or input with no
// bound press (a UI Automation Invoke, Toggle or value set; the person typing in another box)
// kills the live press. The page's own synthetic events (a custom select's change) leave it be.
//
// Fields: every input, box and list keeps the value the page set or the person's own typing or
// press made. When a write is sent, every field near the control that sent it (its section, card,
// form or dialog) must still hold that value; one a program changed, with or without an event,
// makes the write "tampered" and the server refuses it. An answer box a program filled is emptied
// (guardField). The agent's tools never aim at cuse's windows at all (agent/native/own.py).

export const WITHIN = 1500;                         // ms from the press to its click
export const DWELL = 150;                           // ms the pointer rests on a control before its press counts
export const SETTLE = 600;                          // ms after the window moved, resized or showed
const DRAG_WITHIN = 30000;                          // a slider or spin box changes while it is held
const FOCUS_BY_PRESS = 300;                         // a focus move this soon after a pointer press is the press's
const CONTROL = 'button, a, input, select, textarea, summary, label, [role="button"], [role="option"], '
  + '[role="radio"], [role="checkbox"], [role="switch"], [role="menuitem"], [role="tab"]';
const SCOPE = 'section, form, [role="dialog"], .card, .sheet, .device-card';
const NOT_FIELDS = /^(button|submit|reset|hidden|image|file)$/;

const KINDS = { pointer: 'mouse', key: 'key', any: 'any', uac: 'uac' };

/** Is `target` (what was clicked or changed) the control `pressed` (where the press went) is part
 *  of? The pressed element itself, a control around it, or the control of the label it is in. Never
 *  the other way round: a press on a card does not press the buttons inside it. */
function related(pressed, target) {
  if (!pressed || !target) return false;
  if (pressed === target || target.contains?.(pressed)) return true;
  const label = pressed.closest?.('label');
  return !!label && (label === target || label.control === target || label.contains?.(target));
}

const controlOf = (el) => el?.closest?.(CONTROL) || el;
const rectOf = (el) => {
  const r = el?.getBoundingClientRect?.();
  return r ? { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height } : null;
};
// The control is where it was. The rect includes CSS transforms, and a control's own press and
// hover feedback (`.btn:active` nudges half a pixel, primary buttons and the approval card shrink
// to .96/.97, cards lift 2px on hover) already applies when the pointerdown is seen: that is not
// the control moving. Its centre may shift NUDGE px and its size SHRINK; a control a program slides
// or swaps under the pointer moves far more than that.
const NUDGE = 3, SHRINK = 0.08;
const sameSpot = (a, b) => {
  if (!a || !b) return a === b;
  const near = (p, q) => Math.abs(p - q) <= Math.max(q * SHRINK, 1);
  return Math.abs(a.x - b.x) <= NUDGE && Math.abs(a.y - b.y) <= NUDGE && near(a.w, b.w) && near(a.h, b.h);
};
const isField = (el) => /^(INPUT|TEXTAREA|SELECT)$/.test(el?.tagName || '') && !NOT_FIELDS.test(el.type || '');
const valueOf = (el) => (el.type === 'checkbox' || el.type === 'radio' ? (el.checked ? '1' : '0') : String(el.value ?? ''));
function original(el) {
  if (el.type === 'checkbox' || el.type === 'radio') return el.defaultChecked ? '1' : '0';
  if (el.tagName === 'SELECT') {
    const opts = [...(el.options || [])];
    const o = opts.find((x) => x.defaultSelected) || opts[0];
    return o ? String(o.value) : '';
  }
  return String(el.defaultValue ?? '');
}

/** A watcher over `target` (window in the app; a stand-in in tests). `screen()` gives where the
 *  window is: [screenX, screenY, innerWidth, innerHeight]. */
export function makeGesture(target, now = () => performance.now(), screen = () => [target.screenX, target.screenY, target.innerWidth, target.innerHeight]) {
  let last = null;                                  // {t, el, kind}: the latest bound press
  let live = null;                                  // {t, kind, el}: the press the running handler may use
  let pressedAt = null;                             // {t, el}: the latest bound pointer press (not used up)
  let entered = null;                               // {el, t, rect, at}: the control the pointer is resting on
  let keysOk = false;                               // keys count: the focus is where the person put it
  let pageFocus = 0;                                // >0 while the page's own code moves the focus
  let pointerAt = -Infinity;                        // the latest trusted pointer press, bound or not
  let movedAt = -Infinity;
  let at = String(screen());
  const kept = new WeakMap();                       // field -> the value the page or the person gave it
  let why = '';                                     // diagnostics only: why the latest press did not bind
  const none = (reason = '') => { last = null; live = null; if (reason) why = reason; };
  const fresh = (p, ms = WITHIN) => !!p && now() - p.t <= ms;
  const moved = () => {
    const where = String(screen());
    if (where !== at) { at = where; movedAt = now(); }
    return now() - movedAt < SETTLE;
  };

  // -- where the pointer rests, and whether the window moved
  // The pointer came onto a control, or the control moved under it (a scroll, a layout change): its
  // rest starts again.
  // A control that came to a still pointer (a card that appeared, a layout shift) must stay put
  // SETTLE ms, as a moved window must; one the pointer moved onto, DWELL ms.
  let pointerXY = '';
  const rest = (ev) => {
    if (!ev.isTrusted) return;
    moved();
    const el = controlOf(ev.target);
    const rect = rectOf(el);
    const xy = `${ev.screenX},${ev.screenY}`;
    const still = xy === pointerXY;
    pointerXY = xy;
    if (entered?.el !== el || !sameSpot(entered.rect, rect) || entered.at !== at) {
      entered = { el, t: now(), rect, at, need: still ? SETTLE : DWELL };
    }
  };
  target.addEventListener('pointerover', rest, true);
  target.addEventListener('pointermove', rest, true);
  const shown = () => { movedAt = now(); at = String(screen()); };
  target.addEventListener('resize', shown, true);
  target.addEventListener('visibilitychange', shown, true);
  target.addEventListener('focus', (ev) => { if (ev.target === target) shown(); }, true);

  target.addEventListener('pointerdown', (ev) => {
    if (!ev.isTrusted) return none('untrusted-pointerdown');
    pointerAt = now();
    keysOk = true;                                  // the person put the focus here
    const el = controlOf(ev.target);
    const still = !moved() && entered?.el === el && now() - entered.t >= entered.need
      && sameSpot(rectOf(el), entered.rect) && entered.at === at;
    if (still) {
      last = { t: now(), el: ev.target, kind: 'pointer' };
      pressedAt = { t: last.t, el: ev.target };
      why = '';
    } else {                                        // the control came to the pointer: no press
      const r = rectOf(el);
      none(moved() ? `window-moved:${Math.round(now() - movedAt)}ms`
        : entered?.el !== el ? 'not-hovered'
        : entered.at !== at ? 'window-moved'
        : !sameSpot(r, entered.rect) ? `control-moved:${JSON.stringify([entered.rect, r].map((q) => q && [q.x, q.y, q.w, q.h].map(Math.round)))}`
        : `dwell:${Math.round(now() - entered.t)}/${entered.need}ms`);
    }
  }, true);

  // -- the keyboard focus
  const focusMoved = (ev) => {
    if (pageFocus > 0 || now() - pointerAt <= FOCUS_BY_PRESS) return;
    keysOk = false;
    if (ev?.target === target) none('window-focus');  // the window itself gained or lost the focus
  };
  target.addEventListener('focusin', focusMoved, true);
  target.addEventListener('focusout', focusMoved, true);
  target.addEventListener('blur', (ev) => { if (ev.target === target) { keysOk = false; none('window-blur'); } }, true);
  target.addEventListener('focus', (ev) => { if (ev.target === target && now() - pointerAt > FOCUS_BY_PRESS) keysOk = false; }, true);
  target.addEventListener('keydown', (ev) => { if (!ev.isTrusted) none('untrusted-keydown'); }, true);

  // -- the press goes live for the handler of the click, change or submit it made
  const activate = (ev) => {
    if (!ev.isTrusted) return;                      // the page's own events leave it as it is
    // A native list's pick happens in a window of its own, where no press is seen: the press that
    // opened it never sends its change (guarded settings use ui/select.js and a Save button).
    if (ev.type === 'change' && ev.target?.tagName === 'SELECT') { live = null; why = 'native-select'; return; }
    if (fresh(last) && related(last.el, ev.target)) live = { t: last.t, kind: last.kind, el: ev.target };
    else {                                          // nobody pressed for this one
      live = null;
      why = !last ? (why || 'no-press') : !fresh(last) ? `stale-${ev.type}:${Math.round(now() - last.t)}ms`
        : `other-control-${ev.type}`;
    }
  };
  for (const kind of ['click', 'change', 'submit']) target.addEventListener(kind, activate, true);

  // -- fields: what the person typed or pressed, or the page set, is kept
  const keyed = new WeakMap();
  for (const k of ['keydown', 'paste', 'drop', 'compositionstart', 'compositionupdate', 'compositionend']) {
    target.addEventListener(k, (ev) => { if (ev.isTrusted && ev.target) keyed.set(ev.target, now()); }, true);
  }
  const edited = (ev) => {
    const el = ev.target;
    if (ev.type === 'input' && ev.isTrusted && !(live && related(live.el, el))) { if (live) why = 'input-elsewhere'; live = null; }
    if (!ev.isTrusted || !isField(el)) return;
    const typed = now() - (keyed.get(el) ?? -Infinity) <= 1000;
    const pressed = !!pressedAt && now() - pressedAt.t <= DRAG_WITHIN && related(pressedAt.el, el);
    if (!(typed || pressed)) return;
    kept.set(el, valueOf(el));
    if (el.type === 'radio' && el.name) {           // the one it unticked changed too
      const group = (el.form || el.ownerDocument)?.querySelectorAll?.('input[type="radio"]') || [];
      for (const r of group) if (r.name === el.name) kept.set(r, valueOf(r));
    }
  };
  target.addEventListener('input', edited, true);
  target.addEventListener('change', edited, true);
  const tampered = (scope) => {
    for (const el of scope?.querySelectorAll?.('input, textarea, select') || []) {
      if (!isField(el)) continue;
      const want = kept.has(el) ? kept.get(el) : original(el);
      if (valueOf(el) !== want) return true;
    }
    return false;
  };

  // The person's choice (26 Dec): 1 to 9 on a question's options count whenever the window has the focus.
  // An approval's keys, and every other key, still need the focus where the person put it.
  const keyCounts = (ev, el) => keysOk || (/^[1-9]$/.test(ev?.key || '') && !!el?.closest?.('.card.question'));

  return {
    keyCounts,
    /** Inside a trusted keydown handler: that key presses `el` (a button or the box it sends
     *  from), if the focus is where the person put it. */
    armKey(ev, el) {
      if (ev && ev.isTrusted && ev.type === 'keydown' && !ev.repeat && el && keyCounts(ev, el)) {
        last = { t: now(), el, kind: 'key' };
        live = { t: last.t, kind: 'key', el };      // the handler sends now, with no click between
        why = '';
      } else none(!keysOk ? 'keys-not-ok(focus moved)' : ev?.repeat ? 'key-repeat' : 'key-not-armed');
    },
    /** A key picked in a custom list: the click that opened the list does not vouch for the pick. */
    dropPress: () => none('picked-with-a-key'),
    /** Keys count now (a custom list's own keys, type-ahead). */
    keysOk: () => keysOk,
    /** Has the window moved, resized or shown just now? (the app polls this; every press checks)
     *  Also: the control the pointer rests on moved with no pointer event (the page's own slide-in
     *  or a layout shift under a still pointer): its rest starts again from where it is now, and
     *  it must stay there SETTLE ms, as a control that came to a still pointer must. */
    poll() {
      if (entered?.el) {
        const rect = rectOf(entered.el);
        if (!sameSpot(rect, entered.rect)) entered = { ...entered, t: now(), rect, need: SETTLE };
      }
      return moved();
    },
    /** True, once, when the person's own press was on `button` just now. */
    byHand(button, { keys = true } = {}) {
      if (!button || !last || !fresh(last)) return false;
      const ok = last.kind === 'key' ? keys && last.el === button
        : last.kind === 'pointer' && related(last.el, button);
      if (ok) last = null;                          // used; `live` stays for this handler's request
      return ok;
    },
    /** A press with no pointer (Enter or Space on the button, a screen reader, a program's Invoke): the
     *  handler's request then says so, and the server has Windows ask the person. */
    byWindows(ev) {
      if (globalThis.CUSE_TRANSPORT) return false;  // the phone app: no Windows there to ask
      if (!ev || !ev.isTrusted || ev.type !== 'click' || ev.detail !== 0) return false;
      live = { t: now(), kind: 'uac', el: ev.currentTarget || ev.target };
      return true;
    },
    /** "mouse:<ms>" or "key:<ms>" while a bound press is live; "tampered:0" when a field near it
     *  holds a value a program put there; else "". `doc` is where to look when there is no section. */
    /** Diagnostics only (never decides): why pressHeader() is "" now. */
    pressWhy() {
      if (live && !fresh(live)) return `live-expired:${Math.round(now() - live.t)}ms`;
      return why || (live ? '' : 'no-live-press');
    },
    pressHeader(doc = target.document) {
      if (!fresh(live)) return '';
      if (tampered(live.el?.closest?.(SCOPE) || doc)) return 'tampered:0';
      return `${KINDS[live.kind] || live.kind}:${Math.max(0, Math.round(now() - live.t))}`;
    },
    /** Inside a field's change handler: did the person's own typing or press make this value? A
     *  handler that stages an edit and repaints (the limits) asks first, so a program's change is
     *  not turned into a value the page set. */
    editedByHand: (el) => isField(el) && kept.has(el) && kept.get(el) === valueOf(el),
    /** The page's own code set `el` (patched setters in the app; tests call it). */
    pageSet(el) { if (isField(el)) kept.set(el, valueOf(el)); },
    /** The page's own code moves the focus inside `fn` (patched focus() in the app). */
    pageFocusing(fn) { pageFocus++; try { return fn(); } finally { pageFocus--; } },
    /** The page put back what a program changed in `el`. */
    forgive(el) { if (isField(el)) kept.set(el, valueOf(el)); },
    /** window.confirm for a handler a bound press ran: the person's answer in the dialog (on the
     *  dialog cuse's process owns) is the press the write then carries, as "any". Only for device
     *  removal: never for a write that widens the gate (the server takes "any" on no other route). */
    confirmByHand(message, ask = (m) => globalThis.confirm(m)) {
      const had = fresh(live);
      const ok = ask(message);
      live = ok && had ? { t: now(), kind: 'any', el: live?.el } : null;
      return ok;
    },
    /** The folder dialog (POST /api/pick-folder) opened by a bound press: the person's OK there is
     *  the press the next write (adding the workspace) carries, as "any". Only for that. */
    async afterDialog(promise) {
      const had = fresh(live), el = live?.el;
      const out = await promise;
      live = had ? { t: now(), kind: 'any', el } : null;
      return out;
    },
    /** A text box whose words are sent by a press: a change no trusted key, paste, drop or
     *  composition made just before (a program setting its value) empties it. */
    guardField(el, onCleared) {
      let typed = -Infinity;
      let mine = el.value || '';                    // the value the person's own typing made
      const mark = (ev) => { if (ev.isTrusted) typed = now(); };
      for (const k of ['keydown', 'paste', 'drop', 'compositionstart', 'compositionupdate', 'compositionend']) el.addEventListener(k, mark, true);
      const clearIt = () => { el.value = ''; mine = ''; kept.set(el, ''); onCleared?.(); };
      el.addEventListener('input', (ev) => {
        if (ev.isTrusted && now() - typed <= 1000) { mine = el.value; return; }
        clearIt();
      });
      // Before sending: a value set with no input event at all is caught here.
      el.typedByHand = () => {
        if (el.value === mine) return true;
        clearIt();
        return false;
      };
      return el;
    },
  };
}

/** In the app: the page's own value sets and focus moves go through these, so they are known;
 *  a program's (UI Automation's) do not. */
function watchPage(win, g) {
  const wrap = (proto, prop) => {
    const d = proto && Object.getOwnPropertyDescriptor(proto, prop);
    if (!d?.set) return;
    Object.defineProperty(proto, prop, { ...d, set(v) { d.set.call(this, v); g.pageSet(this); } });
  };
  wrap(win.HTMLInputElement?.prototype, 'value');
  wrap(win.HTMLInputElement?.prototype, 'checked');
  wrap(win.HTMLTextAreaElement?.prototype, 'value');
  wrap(win.HTMLSelectElement?.prototype, 'value');
  wrap(win.HTMLSelectElement?.prototype, 'selectedIndex');
  const el = win.HTMLElement?.prototype;
  for (const m of ['focus', 'blur']) {
    const real = el?.[m];
    if (real) el[m] = function (...a) { return g.pageFocusing(() => real.apply(this, a)); };
  }
  win.setInterval?.(() => g.poll(), 100);           // a move with no pointer event after it (every press checks too)
}

const watcher = typeof window !== 'undefined' ? makeGesture(window) : null;
if (watcher) watchPage(window, watcher);
export const byHand = (button, opts) => !!watcher && watcher.byHand(button, opts);
export const byWindows = (ev) => !!watcher && watcher.byWindows(ev);
export const armKey = (ev, el) => { watcher?.armKey(ev, el); };
export const keyCounts = (ev, el) => !!watcher && watcher.keyCounts(ev, el);
export const dropPress = () => { watcher?.dropPress(); };
export const keysOk = () => !!watcher && watcher.keysOk();
export const pressHeader = () => (watcher ? watcher.pressHeader() : '');
export const pressWhy = () => (watcher ? watcher.pressWhy() : 'no-watcher');
export const forgive = (el) => { watcher?.forgive(el); };
export const editedByHand = (el) => !!watcher && watcher.editedByHand(el);
export const confirmByHand = (message) => (watcher ? watcher.confirmByHand(message) : false);
export const afterDialog = (promise) => (watcher ? watcher.afterDialog(promise) : promise);
export const guardField = (el, onCleared) => (watcher ? watcher.guardField(el, onCleared) : el);
