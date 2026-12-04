// Was an answer the person's own press? (docs/designs/app-v4.md, Safety.) The page's part of the
// rule that the agent never answers its own approval: an approval button acts only when a pointer
// the browser trusts went down on that very button a moment before, or a key the browser trusts
// was pressed outside a text field (keys 1 to 4, Enter, Space). A UI Automation Invoke reaches
// the button as a bare click with no pointer before it, so it answers nothing. The server checks
// again (cuse/app/answer_guard.py), and the agent's tools never aim at cuse's windows at all.

export const WITHIN = 1500;                         // ms from the press to the answer
const KEYS = new Set(['1', '2', '3', '4', 'Enter', ' ']);

/** A watcher over `target` (window in the app; a stand-in in tests). */
export function makeGesture(target, now = () => performance.now()) {
  let last = { t: -Infinity, el: null, kind: '' };
  const field = (el) => !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || '') || !!el.isContentEditable);
  target.addEventListener('pointerdown', (ev) => {
    if (ev.isTrusted) last = { t: now(), el: ev.target, kind: 'pointer' };
  }, true);
  target.addEventListener('keydown', (ev) => {
    if (!ev.isTrusted || ev.repeat) return;
    const active = target.document?.activeElement ?? null;
    last = KEYS.has(ev.key) && !field(active) ? { t: now(), el: active, kind: 'key' } : { t: -Infinity, el: null, kind: '' };
  }, true);
  return {
    /** True when the person's own pointer went down on `button` (or a key was pressed) just now. */
    byHand(button) {
      if (now() - last.t > WITHIN) return false;
      if (last.kind === 'key') return true;
      return last.kind === 'pointer' && !!button && !!last.el && (button === last.el || button.contains?.(last.el));
    },
  };
}

const watcher = typeof window !== 'undefined' ? makeGesture(window) : null;
export const byHand = (button) => !!watcher && watcher.byHand(button);
