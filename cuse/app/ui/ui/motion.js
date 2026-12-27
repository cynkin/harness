// Motion from the tokens (tokens.css): a spring's easing and time by name, and the few moves the
// views share. With reduced motion everything that moves fades instead.
export const calm = () => document.documentElement.classList.contains('reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;

/** { duration, easing } of a spring: 'snappy' | 'smooth' | 'bouncy'. */
export function spring(name) {
  const cs = getComputedStyle(document.documentElement);
  const v = cs.getPropertyValue(`--dur-${name}`).trim();
  return { duration: parseFloat(v) * (/[^m]s$/.test(v) ? 1000 : 1) || 0, easing: cs.getPropertyValue(`--spring-${name}`).trim() || 'ease-out' };
}

/** Something new comes in: it rises a little into its place. */
export function appear(node, from = 6) {
  node.animate(calm() ? [{ opacity: 0 }, { opacity: 1 }] : [{ opacity: 0, transform: `translateY(${from}px)` }, { opacity: 1, transform: 'none' }], spring('snappy'));
}

/** Opens or closes `body` to its own height; `done` runs when it is closed or open. */
export function fold(body, open, done = () => {}) {
  const now = body.hidden ? 0 : body.getBoundingClientRect().height;
  body.getAnimations().forEach((a) => a.cancel());
  body.hidden = false;
  const full = body.scrollHeight;
  const end = () => { body.style.overflow = ''; body.hidden = !open; done(); };
  if (calm()) { if (open) appear(body); end(); return; }
  body.style.overflow = 'hidden';
  const a = body.animate([{ height: `${now}px`, opacity: now ? 1 : 0 }, { height: `${open ? full : 0}px`, opacity: open ? 1 : 0 }], spring('snappy'));
  a.onfinish = end;
}
