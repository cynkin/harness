// When a schedule runs (Scheduled): the picked day, time and repeat, the calendar's days, and the next starts.
// Pure, no DOM: tests/test_when_js.py runs it under node.
const two = (n) => String(n).padStart(2, '0');
export const DAYS = [['mon', 'Mon'], ['tue', 'Tue'], ['wed', 'Wed'], ['thu', 'Thu'], ['fri', 'Fri'], ['sat', 'Sat'], ['sun', 'Sun']];

/** A Date's local day, "YYYY-MM-DD". */
export const dayKey = (d) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
/** The day `n` days from "YYYY-MM-DD" (noon, so a clock change cannot skip one). */
export function addDays(key, n) {
  const d = new Date(`${key}T12:00`);
  d.setDate(d.getDate() + n);
  return dayKey(d);
}
/** The weeks of a month (`m` from 0), Monday first: rows of 7 day keys, null outside the month. */
export function monthWeeks(y, m) {
  const cells = Array((new Date(y, m, 1).getDay() + 6) % 7).fill(null);
  for (let d = 1, n = new Date(y, m + 1, 0).getDate(); d <= n; d++) cells.push(dayKey(new Date(y, m, d)));
  while (cells.length % 7) cells.push(null);
  return Array.from({ length: cells.length / 7 }, (_, i) => cells.slice(i * 7, i * 7 + 7));
}
/** A picked day, "HH:MM" and repeat -> what /api/schedules takes, or null until both are picked. */
export function pickedWhen(day, time, repeat) {
  if (!day || !time) return null;
  const starts = `${day}T${time}`;
  if (repeat === 'once') return { every: 'once', run_at: starts };
  if (repeat === 'hour') return { every: 'hour', starts };
  const f = { every: repeat, at: time, starts };
  if (repeat === 'week') f.day = DAYS[(new Date(starts).getDay() + 6) % 7][0];
  return f;
}
/** The next `n` starts after now, as cuse/schedule.py's next_run (a preview before it is saved). */
export function nextRuns(f, n = 3, now = new Date()) {
  const out = [];
  let from = new Date(now); from.setSeconds(0, 0);
  if (!f) return out;
  if (f.every === 'once') { const t = new Date(f.run_at); return t > from ? [t] : []; }
  const first = f.starts ? new Date(f.starts) : null;
  if (first && first > from) from = new Date(first - 6e4);      // nothing before the picked start
  if (f.every === 'hour') {
    const t = new Date(from); t.setMinutes(first ? first.getMinutes() : 0);
    if (t <= from) t.setHours(t.getHours() + 1);
    for (let i = 0; i < n; i++) { out.push(new Date(t)); t.setHours(t.getHours() + 1); }
    return out;
  }
  const [hh, mm] = String(f.at || '').split(':').map(Number);
  if (Number.isNaN(hh)) return out;
  for (let ahead = 0; ahead < 40 && out.length < n; ahead++) {
    const t = new Date(from); t.setDate(t.getDate() + ahead); t.setHours(hh, mm, 0, 0);
    const wd = (t.getDay() + 6) % 7;                 // 0 = Monday, as Python
    const ok = f.every === 'day' || (f.every === 'weekday' && wd < 5) || (f.every === 'week' && DAYS[wd][0] === (f.day || 'mon'));
    if (t > from && ok) out.push(t);
  }
  return out;
}
