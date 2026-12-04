// Was it the person's own press? (docs/designs/app-v4.md, Safety.) The page's part of the rule that
// the agent never answers its own approval nor widens its own gate.
//
// A press is bound to one control:
// - a pointer the browser trusts went down on it (`pointerdown`), or
// - a trusted Enter, Space, arrow, Home, End, Page Up or Page Down went down while it (a control,
//   never a text box nor the page) had the focus: the keyboard's own press, or
// - the app's own key handler, inside a trusted keydown, armed it (`armKey`: keys 1 to 4 on the
//   run's card, Ctrl+Enter in a question's box, Enter in "Other…").
// Then the click, change or submit that follows on that control (or inside it, or its label's
// control) makes the press live for the handler it runs: `byHand(button)` says yes once, and every
// write the handler sends carries the press (`pressHeader`, sent as X-Cuse-Press: its kind and
// age), which the server matches against the press its hooks saw (cuse/app/answer_guard.py).
// A trusted click, change or input with no bound press before it (a UI Automation Invoke, Toggle
// or value set) kills the live press: a script racing the person's press on another control gets
// nothing, and neither does the person's typing in another box. The page's own synthetic events
// (a custom select's change) leave it as it is. A field a program changed spoils every write
// while it is on screen (pressHeader says "tampered"); an answer box a program filled is emptied
// (guardField).
// The agent's tools never aim at cuse's windows at all (agent/native/own.py).

export const WITHIN = 1500;                         // ms from the press to its click
export const SELECT_WITHIN = 10000;                 // a list opens, the person reads, then picks
const DRAG_WITHIN = 30000;                          // a slider or spin box changes while it is held

const KINDS = { pointer: 'mouse', key: 'key', any: 'any' };
const CONTROL_KEYS = new Set(['Enter', ' ', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown']);
const isTextBox = (el) => el.tagName === 'TEXTAREA' || !!el.isContentEditable
  || (el.tagName === 'INPUT' && !/^(checkbox|radio|submit|button|reset|range|color|file)$/.test(el.type || 'text'));

const CONTROL_ROLES = /^(button|checkbox|radio|switch|option|listbox|menuitem|menuitemcheckbox|menuitemradio|tab|slider|spinbutton|combobox)$/;
const isControl = (el) => !!el && (/^(BUTTON|INPUT|SELECT|SUMMARY|A)$/.test(el.tagName || '')
  || CONTROL_ROLES.test(el.getAttribute?.('role') || ''));

/** Is `target` (what was clicked or changed) the control `pressed` (where the press went) is part
 *  of? The pressed element itself, a control around it, or the control of the label it is in. Never
 *  the other way round: a press on a card does not press the buttons inside it. */
function related(pressed, target) {
  if (!pressed || !target) return false;
  if (pressed === target || target.contains?.(pressed)) return true;
  const label = pressed.closest?.('label');
  return !!label && (label === target || label.control === target || label.contains?.(target));
}

/** A watcher over `target` (window in the app; a stand-in in tests). */
export function makeGesture(target, now = () => performance.now()) {
  let last = null;                                  // {t, el, kind}: the latest bound press
  let live = null;                                  // {t, kind, el}: the press the running handler may use
  const none = () => { last = null; live = null; };
  const fresh = (p, ms = WITHIN) => !!p && now() - p.t <= ms;

  target.addEventListener('pointerdown', (ev) => {
    if (ev.isTrusted) last = { t: now(), el: ev.target, kind: 'pointer' };
    else none();
  }, true);
  // A control's own keys, on the control that has the focus (never a text box: typing presses
  // nothing). The handler that key runs may send at once, so the press is live from here.
  target.addEventListener('keydown', (ev) => {
    if (!ev.isTrusted) return none();
    if (ev.repeat || !CONTROL_KEYS.has(ev.key) || ev.ctrlKey || ev.altKey || ev.metaKey) return;
    const el = ev.target;
    if (!isControl(el) || isTextBox(el)) return;          // never the page itself (scrolling keys)
    last = { t: now(), el, kind: 'key' };
    live = { t: last.t, kind: 'key', el };
  }, true);
  // Only events the browser trusts decide: the page's own synthetic events (a custom select's
  // change, the run's key handler's click) come from cuse's code and leave the press as it is.
  const activate = (ev) => {
    if (!ev.isTrusted) return;
    const el = ev.target;
    const ms = el?.tagName === 'SELECT' ? SELECT_WITHIN : WITHIN;
    if (fresh(last, ms) && related(last.el, el)) live = { t: last.t, kind: last.kind, el };
    else live = null;                               // nobody pressed for this one
  };
  for (const kind of ['click', 'change', 'submit']) target.addEventListener(kind, activate, true);
  target.addEventListener('input', (ev) => {
    if (ev.isTrusted && !(live && related(live.el, ev.target))) live = null;
  }, true);

  // A field a program changed (UI Automation sets a value or ticks a box: no key, no press on it)
  // spoils every write from the page while it is on screen: the person's Save must never send
  // the agent's value. Typing, pasting, an input method, or a press on the field (or its label)
  // made the change: fine.
  const keyed = new WeakMap();                      // field -> when a trusted key, paste or drop went to it
  const tampered = new Set();
  const mark = (ev) => { if (ev.isTrusted && ev.target) keyed.set(ev.target, now()); };
  for (const k of ['keydown', 'paste', 'drop', 'compositionstart', 'compositionupdate', 'compositionend']) target.addEventListener(k, mark, true);
  const watchField = (ev) => {
    const el = ev.target;
    if (!ev.isTrusted || !el || !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || '')) return;
    if (ev.type === 'change' && isTextBox(el)) return;      // a box's change comes on leaving it
    const typed = now() - (keyed.get(el) ?? -Infinity) <= 1000;
    const pressed = !!last && now() - last.t <= DRAG_WITHIN && related(last.el, el);
    if (!typed && !pressed) tampered.add(el);
  };
  target.addEventListener('input', watchField, true);
  target.addEventListener('change', watchField, true);
  const spoiled = () => {
    for (const el of tampered) if (el.isConnected === false) tampered.delete(el);
    return tampered.size > 0;
  };

  return {
    /** Inside a trusted keydown handler: that key presses `el` (a button or the box it sends from). */
    armKey(ev, el) {
      if (ev && ev.isTrusted && ev.type === 'keydown' && !ev.repeat && el) {
        last = { t: now(), el, kind: 'key' };
        live = { t: last.t, kind: 'key', el };      // the handler sends now, with no click between
      } else none();
    },
    /** True, once, when the person's own press was on `button` just now. */
    byHand(button, { keys = true } = {}) {
      if (!button || !last || !fresh(last)) return false;
      const ok = last.kind === 'key' ? keys && last.el === button
        : last.kind === 'pointer' && related(last.el, button);
      if (ok) last = null;                          // used; `live` stays for this handler's request
      return ok;
    },
    /** "mouse:<ms>" or "key:<ms>" while a bound press is live, else "". */
    pressHeader() {
      if (spoiled()) return 'tampered:0';
      if (!fresh(live, live?.el?.tagName === 'SELECT' ? SELECT_WITHIN : WITHIN)) return '';
      return `${KINDS[live.kind] || live.kind}:${Math.max(0, Math.round(now() - live.t))}`;
    },
    /** The page put back what a program changed in `el`: it no longer spoils writes. */
    forgive(el) { tampered.delete(el); },
    /** window.confirm for a handler a bound press ran: the person's answer in the dialog (a
     *  click or a key, on the dialog cuse's process owns) is the press the write then carries. */
    confirmByHand(message, ask = (m) => globalThis.confirm(m)) {
      const had = fresh(live);
      const ok = ask(message);
      live = ok && had ? { t: now(), kind: 'any', el: live?.el } : null;
      return ok;
    },
    /** A text box whose words are sent by a press: a change no trusted key, paste, drop or
     *  composition made just before (a program setting its value) empties it. */
    guardField(el, onCleared) {
      let typed = -Infinity;
      let kept = el.value || '';                    // the value the person's own typing made
      const mark = (ev) => { if (ev.isTrusted) typed = now(); };
      for (const k of ['keydown', 'paste', 'drop', 'compositionstart', 'compositionupdate', 'compositionend']) el.addEventListener(k, mark, true);
      const clearIt = () => { el.value = ''; kept = ''; tampered.delete(el); onCleared?.(); };
      el.addEventListener('input', (ev) => {
        if (ev.isTrusted && now() - typed <= 1000) { kept = el.value; return; }
        clearIt();
      });
      // Before sending: a value set with no input event at all is caught here.
      el.typedByHand = () => {
        if (el.value === kept) return true;
        clearIt();
        return false;
      };
      return el;
    },
  };
}

const watcher = typeof window !== 'undefined' ? makeGesture(window) : null;
export const byHand = (button, opts) => !!watcher && watcher.byHand(button, opts);
export const armKey = (ev, el) => { watcher?.armKey(ev, el); };
export const pressHeader = () => (watcher ? watcher.pressHeader() : '');
export const forgive = (el) => { watcher?.forgive(el); };
export const confirmByHand = (message) => (watcher ? watcher.confirmByHand(message) : false);
export const guardField = (el, onCleared) => (watcher ? watcher.guardField(el, onCleared) : el);
