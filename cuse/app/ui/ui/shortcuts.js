// The shortcuts sheet ("?"): every key the app answers to, grouped by what it is for.
import { h } from '../dom.js';
import { sheet } from '../views/sheets.js';
import { keyChips } from './pop.js';

export const SHORTCUTS = [
  ['Move around', [
    ['Ctrl+K', 'Search tasks and commands'],
    ['Ctrl+J', 'Next task that needs you'],
    ['Alt+Left', 'Back to the previous view (or the mouse back button)'],
    ['Alt+Right', 'Forward again'],
    ['Alt+1 … Alt+4', 'Overview, Activity, Technical, Files'],
    ['Up Down', 'Move through the task list'],
    ['Ctrl+B', 'Show or hide the task list'],
  ]],
  ['Do', [
    ['Ctrl+N', 'New task'],
    ['Ctrl+L', 'Write to the task (the continue box)'],
    ['Ctrl+Enter', 'Send the note or the next request'],
    ['Ctrl+.', 'Stop the run'],
    ['Ctrl+I', 'Technical view on or off'],
  ]],
  ['Places', [
    ['Ctrl+,', 'Settings'],
    ['Ctrl+Shift+H', 'Harness'],
    ['?', 'This sheet'],
    ['Esc', 'Close a menu, a panel, Settings or Harness'],
  ]],
  ['Answering', [
    ['1 … 4', 'The buttons of a permission card, in order. Not while you type, not a held key, and not in the first moment after the card appears.'],
  ]],
];

export function openShortcuts() {
  const body = h('div', { class: 'sheet-body keys-sheet' },
    SHORTCUTS.map(([group, rows]) => h('section', { class: 'keys-group' },
      h('h3', { class: 'keys-h' }, group),
      h('dl', { class: 'keys-list' }, rows.map(([k, what]) => h('div', { class: 'keys-row' },
        h('dt', null, k.includes('…') ? k.split(' … ').flatMap((x, i) => [i ? h('span', { class: 'keys-to' }, 'to') : null, keyChips(x)]) : keyChips(k)),
        h('dd', null, what)))))));
  return sheet({ title: 'Keyboard shortcuts', wide: true, cls: 'keys', body });
}
