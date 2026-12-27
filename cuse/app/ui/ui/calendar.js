// A month to pick one day from, always open in the form (Scheduled). Days before today cannot be
// picked. One tab stop: arrows move by a day or a week, Page Up/Down by a month, Home and End to the
// ends of the week, Enter or Space picks, as the ARIA date grid pattern asks.
import { h } from '../dom.js';
import { icon } from '../icons.js';
import { DAYS, dayKey, addDays, monthWeeks } from './when.js';

const local = (key) => new Date(`${key}T12:00`);

/** `value`: "YYYY-MM-DD" or ''. `onPick(key)` runs on each pick. The root's `.value` reads the day. */
export function calendar(label, value, onPick) {
  let cur = value || '';
  let cursor = cur && cur >= dayKey(new Date()) ? cur : dayKey(new Date());    // the day the keyboard is on
  let shown = cur ? local(cur) : new Date();                                    // any day of the month on screen
  const root = h('div', { class: 'cal', role: 'group', 'aria-label': label });
  Object.defineProperty(root, 'value', { get: () => cur });

  function month(step) {
    shown = new Date(shown.getFullYear(), shown.getMonth() + step, 1, 12);
    const first = dayKey(shown), today = dayKey(new Date());
    cursor = first < today ? today : first;
  }
  function draw(focus = '') {
    const today = dayKey(new Date());
    const y = shown.getFullYear(), m = shown.getMonth();
    const nav = (name, ic, step, off) => h('button', { class: 'btn-icon cal-nav', type: 'button', 'aria-label': name, title: name,
      disabled: off, dataset: { nav: String(step) }, onclick: () => { month(step); draw(`[data-nav="${step}"]`); } }, icon(ic));
    const cell = (key) => {
      if (!key) return h('span', { role: 'gridcell' });
      return h('span', { role: 'gridcell', 'aria-selected': String(key === cur) },
        h('button', {
          class: `cal-day${key === cur ? ' on' : ''}${key === today ? ' today' : ''}`, type: 'button', disabled: key < today,
          tabindex: key === cursor ? '0' : '-1', dataset: { day: key }, 'aria-current': key === today ? 'date' : null,
          'aria-label': local(key).toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }),
          onclick: () => { cur = cursor = key; draw(`[data-day="${key}"]`); onPick(key); },
        }, String(+key.slice(8))));
    };
    root.replaceChildren(
      h('div', { class: 'cal-head' },
        h('span', { class: 'cal-month', 'aria-live': 'polite' }, shown.toLocaleDateString([], { month: 'long', year: 'numeric' })),
        nav('Previous month', 'chevronLeft', -1, dayKey(new Date(y, m, 1)) <= today), nav('Next month', 'chevronRight', 1, false)),
      h('div', { class: 'cal-grid', role: 'grid', 'aria-label': label },
        h('div', { class: 'cal-week', role: 'row' }, DAYS.map(([, t]) => h('span', { class: 'cal-wd', role: 'columnheader' }, t))),
        monthWeeks(y, m).map((week) => h('div', { class: 'cal-week', role: 'row' }, week.map(cell)))));
    // A button that just became disabled cannot hold the focus: the day under the keyboard takes it.
    if (focus) (root.querySelector(`${focus}:not(:disabled)`) || root.querySelector('.cal-day[tabindex="0"]'))?.focus();
  }
  root.addEventListener('keydown', (ev) => {
    if (!ev.target.closest('.cal-day')) return;
    const wd = (local(cursor).getDay() + 6) % 7;
    const by = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7, Home: -wd, End: 6 - wd }[ev.key];
    const page = { PageUp: -1, PageDown: 1 }[ev.key];
    if (by == null && !page) return;
    ev.preventDefault();
    const today = dayKey(new Date());
    if (page) month(page);
    else { cursor = addDays(cursor, by); }
    if (cursor < today) cursor = today;
    shown = local(cursor);
    draw(`[data-day="${cursor}"]`);
  });
  draw();
  return root;
}
