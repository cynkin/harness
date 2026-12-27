// The first message is the task's title (docs/designs/app-looks.md): its first line is said once,
// large, and what follows it stands under it as written.
const LONG = 160;                  // past this a line reads as text, not as a title

// Pairs of marks around words, as Markdown reads them; a mark inside a name, a path or a sum stays
// (snake_case, __init__.py, __init__(), ~/x, 2 * 3, *.txt, src/**). `code` is set aside first: its text stays as written.
const PAIRS = [
  /(?<![\w/\\*])(\*{2,3})(?![\s/*]|\.\w)(.*?[^\s/\\])\1(?![\w/\\*]|\.\w)/g,
  /(?<![\w/\\*])(\*)(?![\s/*]|\.\w)([^*]*[^\s/\\*])\1(?![\w/\\*]|\.\w)/g,
  /(?<![\p{L}\p{N}_/\\])(_{1,3})(?![\s_])((?:[^_]|(?<=[\p{L}\p{N}_])_+(?=[\p{L}\p{N}_]))*[^\s_/\\])\1(?![\p{L}\p{N}_/\\(]|\.\w)/gu,
  /(?<![\w/\\~])(~~)(?![\s~/])(.*?[^\s/\\~])\1(?![\w/\\~])/g,
];

/** One line without its Markdown marks; '' for a line of marks only (a rule, a fence). */
export function plain(line) {
  if (/^[\s*_~`]*$/.test(line)) return '';
  const code = [];
  let x = line.replace(/(?<!`)(`+)(?!`)(.*?[^`])\1(?!`)/g, (m, marks, text) => `\uE000${code.push(text.trim()) - 1}\uE001`)
    .replace(/^\s*(`{3,}|~{3,})/, '');
  for (const re of PAIRS) x = x.replace(re, '$2');
  return x.replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+/, '').replace(/\uE000(\d+)\uE001/g, (m, n) => code[n] ?? m).trim();
}

/** Does a plain() line say something? Not when empty, a rule or a table's separator. */
export const says = (p) => !!p && !/^\|?[-:| ]+$/.test(p);

/** { title, rest, long }: the title without Markdown marks, the lines after it as they were written. */
export function splitGoal(goal) {
  const lines = String(goal || '').split('\n');
  const at = lines.findIndex((x) => says(plain(x)));
  if (at < 0) return { title: 'Untitled task', rest: '', long: false };
  const title = plain(lines[at]);
  return { title, rest: lines.slice(at + 1).join('\n').trim(), long: title.length > LONG };
}
