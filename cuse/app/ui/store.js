// A tiny store: one state object, listeners per key, changes batched into one pass per frame.
export const state = {
  boot: 'loading',          // loading | ready | error
  bootError: '',
  info: null,               // GET /api/state
  sessions: [],
  sessionsStatus: 'loading', // loading | ready | error
  sessionsError: '',
  query: '',
  sessionFilter: 'all',       // the palette's task filter: all | live | needs_attention | finished
  pinnedSessions: load('cuse.pinned-sessions', []),
  schedules: [],                  // from GET /api/schedules (views/scheduled.js)
  workspaces: [],                 // [{name, folder}] from GET /api/workspaces
  current: null,            // the session shown
  view: 'run',              // run | settings | harness | scheduled. Settings is an overlay: `under` is the place beneath it
  under: 'run',
  section: 'models',
  harnessTab: 'overview',   // overview | suites | runs | traces | datasets | baselines | schedules
  // A narrow window opens on the run: the runs panel would float over it (UI pass, 17 Nov).
  panels: { ...load('cuse.panels', { left: true }), ...(innerWidth < 760 ? { left: false } : {}) },
  tab: 'overview',          // the task's view: overview | activity | technical | files (app-v3)
  techTab: 'steps',         // Technical: steps | terminal | context | usage
  runs: new Map(),          // id -> { events, status, pending, status: loading|ready|error, error }
  connection: 'connecting', // connecting | open | lost
  theme: load('cuse.theme', 'system'),
  reduceMotion: load('cuse.reduce-motion', false),   // Settings > Appearance: no motion at all
  frame: load('cuse.frame', 'frames'),                // Settings > Appearance: Steps or Frames (app-site-design.md, section 4)
  layout: load('cuse.layout', 'sidebar'),            // Settings > Appearance: Sidebar or Rail (app-site-design.md, section 4b)
  glyph: load('cuse.glyph', '/'),                    // Settings > Appearance: the prompt glyph (app-v4.md, section 4)
  trace: null,              // { session, seq } the Traces view opens on
};

const listeners = new Map();
let dirty = new Set(), queued = false;

export function on(keys, fn) {
  for (const k of [].concat(keys)) {
    if (!listeners.has(k)) listeners.set(k, new Set());
    listeners.get(k).add(fn);
  }
}

/** Sets fields and notifies their listeners once, on the next frame. */
export function set(patch) {
  Object.assign(state, patch);
  touch(...Object.keys(patch));
}

/** Notify listeners of keys changed in place (state.runs, say). */
export function touch(...keys) {
  keys.forEach((k) => dirty.add(k));
  if (queued) return;
  queued = true;
  queueMicrotask(flush);
}

function flush() {
  queued = false;
  const keys = dirty; dirty = new Set();
  const called = new Set();
  for (const k of keys) {
    for (const fn of listeners.get(k) || []) {
      if (called.has(fn)) continue;
      called.add(fn);
      try { fn(state, keys); } catch (e) { console.error(e); }
    }
  }
}

export function load(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v == null ? fallback : JSON.parse(v);
  } catch { return fallback; }
}

export function save(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage may be off */ }
}

export function run(id) {
  if (!state.runs.has(id)) state.runs.set(id, { events: [], seqs: new Set(), pending: [], status: null, load: 'idle', error: '', changes: null, shells: new Map(), tasks: null });
  return state.runs.get(id);
}

// The modes, strictest first (cuse.config.MODES), with the words the interface uses for them.
export const MODES = [
  ['plan', 'Read only', 'Reads and plans; changes nothing on this PC.'],
  ['ask', 'Ask before changes', 'Downloads, sending, deleting and risky apps wait for your yes.'],
  ['edits', 'Edit freely', 'Writes and changes files in the working folder unasked (copies kept); everything else waits for your yes.'],
  ['goal', 'Full auto', 'What the goal asks for counts as your yes. Anything beyond it is still asked, and blocked targets stay blocked.'],
];
// The prompt glyph choices (Settings > Appearance); 'none' draws no glyph.
export const GLYPHS = [['/', '/'], ['❯', '❯'], ['>', '>'], ['$', '$'], ['none', 'None']];
/** The glyph to draw now, or '' when the person chose none. */
export const promptGlyph = () => (state.glyph === 'none' ? '' : GLYPHS.some(([v]) => v === state.glyph) ? state.glyph : '/');
// The mode as a short chip; the list says each in full.
export const MODE_CHIP = { plan: 'read only', ask: 'ask first', edits: 'edit freely', goal: 'full auto' };
export const modeLabel = (m) => (MODES.find(([k]) => k === m) || [])[1] || m || '—';

// Per task: the tab and scroll a person left it on, so coming back lands in the same place.
export const memo = new Map();   // id -> { tab, scroll }

/** The place on screen: Settings floats over `under`, so beneath it the task or Harness stays. */
export const base = () => (state.view === 'settings' ? state.under || 'run' : state.view);

export const currentSession = () => state.sessions.find((s) => s.id === state.current) || null;
