// Updates a list in place: an element whose words did not change stays the element it was, so its
// hover, focus, scroll and motion go on. Elements are matched by data-key. One that changed is
// swapped, or, when it has an `_update(next)`, told to take over what the new one shows.
// `_always` marks one that is always swapped (it holds something live).

const sigOf = (n) => (n._sig ??= n.outerHTML);

/** Do two elements hold the same words and marks? */
export const sameInside = (a, b) => a.childNodes.length === b.childNodes.length && [...a.childNodes].every((n, i) => n.isEqualNode(b.childNodes[i]));

/** Makes `next` the children of `parent`. `enter(node)` is called for each one that was not there. */
export function keep(parent, next, { enter = null } = {}) {
  const had = document.activeElement;
  const old = new Map();
  for (const c of [...parent.children]) {
    const k = c.dataset?.key;
    if (k && !old.has(k)) old.set(k, c); else c.remove();
  }
  const came = [];
  const want = next.map((n) => {
    const k = n.dataset?.key, was = k ? old.get(k) : null, sig = sigOf(n);
    if (!was) { came.push(n); return n; }
    if (was._sig === sig && !n._always) { old.delete(k); return was; }
    if (was._update) { old.delete(k); was._update(n); was._sig = sig; return was; }
    return n;
  });
  for (const c of old.values()) c.remove();
  want.forEach((n, i) => { if (parent.children[i] !== n) parent.insertBefore(n, parent.children[i] || null); });
  // A node that had to move lost the focus it held.
  if (had && had !== document.activeElement && parent.contains(had)) had.focus({ preventScroll: true });
  if (enter) came.forEach(enter);
}
