// Where the workspace layout is kept (docs/designs/app-v4.md, section 6): on the server, as the
// settings key ui.layout (GET and PUT /api/settings), so it survives a reload and a restart. A
// layout from browser storage (the older `cuse.panes`) moves to the server once, then leaves the
// browser. Until the server keeps ui.layout (its GET /api/settings has no `ui`), the layout stays
// in browser storage under `cuse.layout`: the one line that decides is marked below.
import { get, put } from '../api.js';
import { load, save } from '../store.js';

const LOCAL = 'cuse.layout', OLDER = 'cuse.panes';
let kept = null;           // 'server' | 'local', from the first read
let waiting;               // a layout saved before the first read finished
let timer = null;

const local = () => load(LOCAL, null) || load(OLDER, null);
function forgetLocal() {
  try { localStorage.removeItem(LOCAL); localStorage.removeItem(OLDER); } catch { /* storage may be off */ }
}
async function toServer(layout) {
  try { await put('/api/settings', { ui: { layout } }); return true; } catch { return false; }
}

/** The saved layout (null for the default), from the server, or from the browser until the server keeps it. */
export async function readLayout() {
  let s = null;
  try { s = await get('/api/settings'); } catch { /* offline: the browser's copy */ }
  kept = s && s.ui && typeof s.ui === 'object' ? 'server' : 'local';   // <- the switch: server when it keeps ui.layout
  let layout;
  if (kept === 'local') layout = local();
  else {
    layout = s.ui.layout || null;
    const old = local();
    // Migrate once: a layout only the browser has goes to the server, then the browser forgets it.
    if (!layout && old) { layout = old; if (await toServer(old)) forgetLocal(); }
    else if (old) forgetLocal();
  }
  if (waiting !== undefined) { const w = waiting; waiting = undefined; writeLayout(w); return w; }
  return layout;
}

/** Keeps a layout (null forgets it); a burst of changes, a splitter drag say, is written once. */
export function writeLayout(layout) {
  if (!kept) { waiting = layout; return; }
  clearTimeout(timer);
  timer = setTimeout(() => {
    if (kept === 'server') toServer(layout);
    else save(LOCAL, layout);
  }, 250);
}
