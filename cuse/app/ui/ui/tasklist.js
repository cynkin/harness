// What the sidebar lists, in which group (docs/designs/app-looks.md). "Now" leads: what is going,
// what waits for the person and what stopped today. Finished tasks follow, by workspace when there
// is more than one, else by day.
const DAY = 864e5;
const ms = (t) => (t == null ? null : typeof t === 'number' ? (t < 1e12 ? t * 1000 : t) : Date.parse(t));
const midnight = (t) => { const d = new Date(t); d.setHours(0, 0, 0, 0); return d.getTime(); };

/** A folder as one comparable text: slashes one way, no trailing one, case folded (Windows). */
export const wsKey = (f) => String(f || '').replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();

function day(t, now, afterNow) {
  if (!t) return 'Earlier';
  const n = Math.round((midnight(now) - midnight(t)) / DAY);
  if (n <= 0) return afterNow ? 'Earlier today' : 'Today';
  if (n === 1) return 'Yesterday';
  if (n < 7) return 'Previous 7 days';
  if (n < 30) return 'Previous 30 days';
  return new Date(t).toLocaleDateString([], { month: 'long', year: 'numeric' });
}

/** [{ name, now, rows }] in the order shown; an empty group is left out. `kindOf` is run.js's. */
export function arrange(sessions, { kindOf, now = Date.now(), pinned = [], spaces = [] }) {
  const isNow = (s) => {
    const k = kindOf(s);
    return k === 'work' || k === 'need' || k === 'paused' || (k === 'stop' && midnight(ms(s.started) ?? 0) === midnight(now));
  };
  const going = [], pins = [], rest = [];
  for (const s of sessions) (isNow(s) ? going : pinned.includes(s.id) ? pins : rest).push(s);
  const groups = new Map();
  const put = (key, name, s) => { if (!groups.has(key)) groups.set(key, { name, now: false, rows: [] }); if (s) groups.get(key).rows.push(s); };
  if (new Set(rest.map((s) => wsKey(s.workdir))).size > 1) {
    for (const w of spaces) put(wsKey(w.folder), w.name);
    for (const s of rest) put(wsKey(s.workdir), String(s.workdir || '').split(/[\\/]/).filter(Boolean).pop() || 'No workspace', s);
  } else for (const s of rest) { const d = day(ms(s.started), now, going.length > 0); put(d, d, s); }
  return [{ name: 'Now', now: true, rows: going }, { name: 'Pinned', now: false, rows: pins }, ...groups.values()].filter((g) => g.rows.length);
}

/** The line under a task in "Now". about: { step, ask: 'approval' | 'question', title: "Run a command?", cut } */
export function line2(kind, status, about = {}) {
  if (kind === 'work') return about.step ? `Working, step ${about.step}` : 'Working';
  if (kind === 'paused') return 'Paused';
  if (kind === 'need') {
    if (status === 'plan') return 'Plan ready';
    if (about.ask === 'question') return 'Asks you something';
    if (about.ask && about.title) return `Wants to ${about.title.charAt(0).toLowerCase()}${about.title.slice(1).replace(/\?$/, '')}`;
    return 'Needs you';
  }
  if (kind !== 'stop') return '';
  if (about.cut) return 'Cut off, can carry on';
  return { stopped: 'Stopped by you', gave_up: 'Gave up', out_of_budget: 'Stopped at a limit' }[status] || 'Failed, can carry on';
}
