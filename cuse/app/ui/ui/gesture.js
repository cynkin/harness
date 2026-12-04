// Was an answer the person's own press? (docs/designs/app-v4.md, Safety.) The page's part of the
// rule that the agent never answers its own approval. A button acts only on a press bound to that
// very button, once:
// - a pointer the browser trusts went down on that button a moment before (`pointerdown`), or
// - the app's own key handler, inside a trusted keydown, armed that button (`armKey`): keys 1 to 4
//   on the run's card, Ctrl+Enter in a question's box. No other key arms anything.
// A UI Automation Invoke reaches the button as a bare click with no press before it, so it answers
// nothing; a press on one card never lets another card's button through. Each press answers once.
// The server checks again (cuse/app/answer_guard.py), and the agent's tools never aim at cuse's
// windows at all (agent/native/own.py).

export const WITHIN = 1500;                         // ms from the press to the answer

/** A watcher over `target` (window in the app; a stand-in in tests). */
export function makeGesture(target, now = () => performance.now()) {
  let last = { t: -Infinity, el: null, kind: '' };
  const none = () => { last = { t: -Infinity, el: null, kind: '' }; };
  target.addEventListener('pointerdown', (ev) => {
    if (ev.isTrusted) last = { t: now(), el: ev.target, kind: 'pointer' };
    else none();
  }, true);
  return {
    /** Inside a trusted keydown handler: that key presses `el` (a button or the box it sends from). */
    armKey(ev, el) {
      if (ev && ev.isTrusted && ev.type === 'keydown' && !ev.repeat && el) last = { t: now(), el, kind: 'key' };
      else none();
    },
    /** True, once, when the person's own press was on `button` just now. */
    byHand(button, { keys = true } = {}) {
      if (!button || !last.el || now() - last.t > WITHIN) return false;
      const ok = last.kind === 'key' ? keys && last.el === button
        : last.kind === 'pointer' && (button === last.el || !!button.contains?.(last.el));
      if (ok) none();
      return ok;
    },
  };
}

const watcher = typeof window !== 'undefined' ? makeGesture(window) : null;
export const byHand = (button, opts) => !!watcher && watcher.byHand(button, opts);
export const armKey = (ev, el) => { watcher?.armKey(ev, el); };
