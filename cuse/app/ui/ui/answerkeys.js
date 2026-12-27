// Keys 1 to 9 answer what waits on screen: an approval's buttons, a question's options.
// This only finds what the key stands for; app.js presses it, armed as the person's own (gesture.js).

export const NEW_CARD = 800;                        // ms: a key this soon after a card appears was meant for something else

const shortcut = (b) => b.getAttribute('aria-keyshortcuts');
const keyed = (card) => [...card.querySelectorAll('button, input')].filter(shortcut);

/** The button or tick box that `key` presses, or null. With several cards open only the one with
 *  the focus counts, else the first: a digit meant for a question never answers an approval. */
export function keyTarget(key, pending, root = document, now = performance.now()) {
  const all = [...root.querySelectorAll('.card.ask')];
  const cards = pending.map((q) => all.find((c) => c.dataset.rid === q.id)).filter((c) => c && keyed(c).length);
  const card = cards.find((c) => c.contains(root.activeElement)) || cards[0];
  if (!card || now - (+card.dataset.shown || 0) <= NEW_CARD) return null;
  return keyed(card).find((b) => shortcut(b) === key && !b.disabled) || null;
}
