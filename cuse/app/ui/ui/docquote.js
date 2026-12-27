// The quote "Ask cuse" puts into the message box (docs/designs/doc-viewer.md): the file, the place,
// then the passage as a Markdown quote. '' when nothing but space was selected.
const MOST = 2000;

export function quoteFor({ name, where = '', text }) {
  let t = String(text ?? '').replace(/\r\n?/g, '\n').replace(/^(?:[ \t]*\n)+|\s+$/g, '');
  if (!t) return '';
  if (t.length > MOST) t = `${t.slice(0, MOST).replace(/[\ud800-\udbff]$/, '').trimEnd()}…`;
  const lines = t.split('\n').map((l) => (l.trim() ? `> ${l}` : '>'));
  return `From \`${String(name).replace(/`/g, "'")}\`${where ? `, ${where}` : ''}:\n${lines.join('\n')}\n`;
}
