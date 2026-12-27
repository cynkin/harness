// Editing keys for every text box in the app, beyond what the browser already gives
// (Ctrl+Backspace, Ctrl+Delete, Ctrl+Left/Right, Ctrl+Z/Y, Shift+arrows are native and stay so):
// Tab indents the line or the selected lines and Shift+Tab takes the indent back, in a text box
// that has something in it. An empty box keeps Tab for moving to the next control, so the app
// can still be crossed by keyboard; Esc then Tab leaves a box that has text.
export const INDENT = '    ';

let escaped = null;   // the box Esc was last pressed in: its next Tab moves the focus

function lineStart(v, i) { return v.lastIndexOf('\n', i - 1) + 1; }

/** Insert or replace text the way typing does, so Ctrl+Z undoes it. */
function typeText(ta, text) {
  if (!document.execCommand?.('insertText', false, text)) ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, 'end');
}

function indent(ta, back) {
  const v = ta.value, s = ta.selectionStart, e = ta.selectionEnd;
  const multi = v.slice(s, e).includes('\n');
  if (!back && !multi) { typeText(ta, INDENT); return; }
  // Whole lines: from the start of the first selected line to the end of the last.
  const from = lineStart(v, s);
  const endsAtLineStart = e > s && v[e - 1] === '\n';
  const to = endsAtLineStart ? e - 1 : (v.indexOf('\n', e) === -1 ? v.length : v.indexOf('\n', e));
  const lines = v.slice(from, to).split('\n');
  const removed = [];
  const out = lines.map((l) => {
    if (!back) return INDENT + l;
    const n = l.match(/^ {1,4}|^\t/)?.[0].length || 0;
    removed.push(n);
    return l.slice(n);
  });
  if (back && !removed.some(Boolean)) return;
  ta.setSelectionRange(from, to);
  typeText(ta, out.join('\n'));
  if (!multi) {                                     // one line: the caret keeps its place in it
    const d = back ? -removed[0] : INDENT.length;
    const at = Math.max(from, s + d);
    ta.setSelectionRange(at, Math.max(at, e + d));
  } else {
    ta.setSelectionRange(from, from + out.join('\n').length);
  }
}

function onKey(ev) {
  const ta = ev.target;
  if (!(ta instanceof HTMLTextAreaElement) || ta.readOnly || ta.disabled) return;
  if (ev.key === 'Escape') { escaped = ta; return; }
  if (ev.key !== 'Tab' || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) { escaped = null; return; }
  if (ev.defaultPrevented || ta.getAttribute('aria-expanded') === 'true') return;   // the "/" menu takes Tab
  if (!ta.value || escaped === ta) { escaped = null; return; }                       // move the focus as usual
  ev.preventDefault(); ev.stopPropagation();       // a dialog's focus trap must not move it too
  indent(ta, ev.shiftKey);
}

export function wireTextKeys(target = document) {
  // Capture phase, so a focus trap around the box cannot take the Tab first. The "/" menu is
  // left its Tab by the aria-expanded check above.
  target.addEventListener('keydown', onKey, true);
}
