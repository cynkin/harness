// Files: what the run wrote or changed (outputs, with Preview and Show folder), and its changes
// with Undo and Undo all. Both lists come from the server and reload after a change event.
import { h, clear, button, iconButton, basename, clockTime } from '../dom.js';
import { icon } from '../icons.js';
import { state, run as runOf, currentSession, touch } from '../store.js';
import { get, post, enc } from '../api.js';
import { toast } from '../app.js';
import { openPreview } from './sheets.js';
import { skeleton, errorBox } from './run.js';

const TOOL_WORD = { write_file: 'Written', edit_file: 'Edited', shell_run: 'Changed by a command', bash_run: 'Changed by a command', download: 'Downloaded' };
const HOW = { write_file: 'Written', edit_file: 'Edited', download: 'Downloaded', convert_document: 'Converted', command: 'Made by a command', backup: 'Changed (backed up)', screenshot: 'Picture' };

const size = (n) => (n == null ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);

/** True when the run has written or changed anything the Files tab can show. */
export function hasFiles(r) {
  return r.events.some((e) => e.type === 'change' || (e.type === 'tool' && (e.changed === true && ['write_file', 'edit_file', 'download', 'move_file', 'shell_run', 'bash_run'].includes(e.name) || e.name === 'download')))
    || !!(r.artifacts && r.artifacts.length) || !!(r.changes && r.changes.length);
}

export async function drawFiles(id, body) {
  const r = runOf(id);
  const still = () => state.current === id && body.isConnected;
  if (r.artifacts == null || r.changes == null) {
    if (!body.firstChild) clear(body, skeleton(4));
    const [a, c] = await Promise.allSettled([r.artifacts == null ? get(`/api/sessions/${enc(id)}/artifacts`) : r.artifacts,
      r.changes == null ? get(`/api/sessions/${enc(id)}/changes`) : r.changes]);
    r.artifacts = a.status === 'fulfilled' ? a.value : []; r.artifactsError = a.status === 'rejected' ? a.reason.message : '';
    r.changes = c.status === 'fulfilled' ? c.value : []; r.changesError = c.status === 'rejected' ? c.reason.message : '';
    if (!still()) return;
  }
  clear(body, h('div', { class: 'files' }, outputs(id, r, body), changes(id, r, body)));
}

function outputs(id, r, body) {
  const s = currentSession() || {};
  const folders = [s.workdir, s.folder].filter(Boolean).map((f) => f.replace(/[\\/]+$/, '').toLowerCase());
  const parent = (p) => p.replace(/[\\/][^\\/]*$/, '');
  const list = r.artifacts || [];
  return h('section', { class: 'files-sec', 'aria-label': 'Outputs' },
    h('div', { class: 'files-head' }, h('h3', { class: 'sec-h' }, 'Outputs'), h('span', { class: 'sec-n num' }, String(list.length)), h('span', { class: 'spacer' }),
      iconButton('undo', 'Reload the list', () => { r.artifacts = null; drawFiles(id, body); })),
    r.artifactsError ? errorBox(`Outputs could not be loaded. ${r.artifactsError}`, () => { r.artifacts = null; drawFiles(id, body); })
      : list.length ? h('ul', { class: 'out-list', 'aria-label': 'Files this run made or changed' }, list.map((a) => h('li', { class: `out${a.exists ? '' : ' gone'}` },
        h('span', { class: 'out-icon' }, icon(a.image ? 'eye' : 'file')),
        h('span', { class: 'out-name' }, h('span', { class: 'ell out-file', title: a.path }, a.name),
          h('span', { class: 'out-sub' }, [HOW[a.how] || a.how, a.exists ? size(a.size) : 'no longer there'].filter(Boolean).join(' · '))),
        h('span', { class: 'out-actions' },
          a.exists ? button('Preview', () => openPreview(id, a.path), { kind: 'quiet small', icon: 'eye', 'aria-label': `Preview ${a.name}` }) : null,
          a.exists && folders.includes(parent(a.path).toLowerCase())
            ? button('Show', () => post('/api/reveal', { path: parent(a.path) }).catch((e) => toast(e.message, 'error')), { kind: 'quiet small', icon: 'folder', 'aria-label': `Show the folder of ${a.name}` }) : null))))
        : h('p', { class: 'empty' }, 'This run has not made or changed any files.'));
}

function changes(id, r, body) {
  if (r.changesError) return errorBox(`Changes could not be loaded. ${r.changesError}`, () => { r.changes = null; drawFiles(id, body); });
  const list = [...(r.changes || [])].sort((a, b) => b.n - a.n);
  const undo = async (n, btn) => {
    btn.disabled = true;
    try {
      const res = await post(`/api/sessions/${enc(id)}/undo`, n == null ? {} : { n });
      const restored = res?.restored || [];
      toast(restored.length ? `Restored ${restored.length === 1 ? basename(restored[0]) : `${restored.length} files`}.` : 'Nothing needed restoring.');
      r.changes = null; r.artifacts = null; touch('undone'); drawFiles(id, body);
    } catch (e) { btn.disabled = false; toast(e.message, 'error'); }
  };
  const open = list.filter((c) => !c.undone).length;
  return h('section', { class: 'files-sec', 'aria-label': 'Changes' },
    h('div', { class: 'files-head' }, h('h3', { class: 'sec-h' }, 'Changes'), h('span', { class: 'sec-n num' }, String(list.length)), h('span', { class: 'files-note' }, 'newest first; each one can be put back'), h('span', { class: 'spacer' }),
      open > 1 ? button('Undo all', (ev) => undo(null, ev.currentTarget), { kind: 'quiet small', icon: 'undo' }) : null),
    list.length ? h('ul', { class: 'chg-list' }, list.map((c) => h('li', { class: `chg${c.undone ? ' undone' : ''}` },
      h('div', { class: 'chg-files' }, (c.paths || []).map((p) => h('div', { class: 'chg-file', title: p }, icon('file'), h('span', { class: 'ell' }, basename(p)),
        iconButton('eye', `Preview ${basename(p)}`, () => openPreview(id, p))))),
      h('span', { class: 'chg-meta' }, `${TOOL_WORD[c.tool] || c.tool || 'Changed'} · ${clockTime(c.when)}`),
      c.undone ? h('span', { class: 'chg-meta' }, 'Undone')
        : button('Undo', (ev) => undo(c.n, ev.currentTarget), { kind: 'quiet small', icon: 'undo', 'aria-label': `Undo change ${c.n} to ${(c.paths || []).map(basename).join(', ')}` }))))
      : h('p', { class: 'empty' }, 'No file changes to undo.'));
}
