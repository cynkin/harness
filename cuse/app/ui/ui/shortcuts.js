// The shortcuts sheet ("?"): every key the app answers to, grouped by what it is for.
import { h } from '../dom.js';
import { sheet } from '../views/sheets.js';
import { keyChips } from './pop.js';
import { icon } from '../icons.js';
import { pcKey, browserKeyName } from './keys.js';
import { state, set } from '../store.js';
import { openNewTask, openSettings, openHarness, closeSheetAnd } from '../app.js';
import { openPalette } from '../views/palette.js';

const shortcuts = () => [
  ['Move around', [
    ['Ctrl+K', 'Search tasks and commands'],
    ['Ctrl+J', 'Next task that needs you'],
    ['Alt+Left', 'Back to the previous view (or the mouse back button)'],
    ['Alt+Right', 'Forward again'],
    ['Alt+1', 'The conversation (writes to the task)'],
    ['Ctrl+1 … Ctrl+7', 'Show or hide Cost and context, Changes, Background, Log, Screen, Research, Document'],
    ['Alt+2 … Alt+5', 'Open Progress, Changes, Log, Cost and context'],
    ['/', 'In the composer: /usage, /context, /help, shown in the chat only'],
    ['Ctrl+= Ctrl+-', 'Zoom in, out (Ctrl+0 resets; Ctrl and the wheel too)'],
    ['Up Down', 'Move through the task list'],
    ['Ctrl+B', 'Show or hide the task list'],
    ['Ctrl+Shift+L', 'The old look or the new one (side by side: Settings, Appearance)'],
  ]],
  ['Do', [
    ['Ctrl+N', 'New task'],
    ['Ctrl+L', 'Write to the task (the continue box)'],
    ['Ctrl+Enter', 'Send the note or the next request'],
    ['1 … 9', 'Answer the permission request or question on screen'],
    ['Ctrl+/', 'Side chat: ask about this conversation without changing the task (Esc closes)'],
    ['Ctrl+.', 'Show the run’s screen large, and back (Esc too)'],
    ['Ctrl+Shift+.', 'Stop the run'],
    [pcKey().replaceAll(' ', '+'), 'In any window: interrupt cuse, and hand the PC back (Settings, Workspace, Desktop)'],
    [browserKeyName().replaceAll(' ', '+'), 'Take over the run’s browser, for a bot check for example; again to hand it back'],
    ['Ctrl+I', 'Technical view on or off'],
  ]],
  ['Places', [
    ['Ctrl+,', 'Settings'],
    ['Ctrl+Shift+H', 'Statistics'],
    ['?', 'Help: where things are, and these keys'],
    ['Esc', 'Close a menu, a panel or Settings'],
  ]],
  ['Writing', [
    ['Ctrl+Backspace', 'Delete the word before the caret (Ctrl+Delete: the word after)'],
    ['Ctrl+Left Ctrl+Right', 'Jump a word (with Shift: select it)'],
    ['Tab', 'Indent the line or the selected lines (Shift+Tab: back). In an empty box, or after Esc, Tab moves on'],
    ['Ctrl+Z Ctrl+Y', 'Undo, redo'],
  ]],
  ['Reading a document', [
    ['Ctrl+F', 'Find in the file (Enter: next, Shift+Enter: previous)'],
    ['Shift+Down', 'Select a passage, line by line (Ctrl+A: all of it)'],
    ['Enter', 'Ask cuse about the selected passage: it goes into your message, unsent'],
    ['Esc', 'Close Find, drop the selection, or leave the large view'],
  ]],
  ['Answering', [
    ['1 … 4', 'The buttons of a permission card, in order. Not while you type, not a held key, and not in the first moment after the card appears.'],
  ]],
];

export const openShortcuts = () => openHelp();

// Where things are: the map a first-time user asks for, each line a way there.
function places() {
  const cur = !!state.current;
  const task = (tab, techTab) => () => set({ view: 'run', tab, ...(techTab ? { techTab } : {}) });
  return [
    ['plus', 'Start a task', 'New task, at the top of the sidebar (Ctrl N)', () => openNewTask()],
    ['search', 'Find a task from before', 'Search at the top of the sidebar (Ctrl K), or the task list in the sidebar', () => openPalette()],
    ['list', 'What a task did, step by step', 'In the conversation: open a “steps” line', cur ? task('activity') : null],
    ['gauge', 'Cost, tokens and context', 'Usage, the gauge at the top right; or type /usage', cur ? task('technical', 'usage') : null],
    ['file', 'Files it changed, and undo', 'Files, the page icon at the top right', cur ? task('files') : null],
    ['folder', 'The working folder', 'Hover the task’s title, or its menu', cur ? task('overview') : null],
    ['bookmark', 'Checkpoints and rewind', 'The menu under the task’s title marks one; its row in the conversation rewinds', cur ? task('activity') : null],
    ['cpu', 'Models and effort', 'Settings, Models and keys. For one task: New task, Model, browser and tools', () => openSettings('models')],
    ['shield', 'What it may do without asking', 'Settings, Permissions', () => openSettings('permissions')],
    ['clock', 'Limits on steps, time and money', 'Settings, Limits', () => openSettings('limits')],
    ['sun', 'Theme and motion', 'Settings, Appearance', () => openSettings('appearance')],
    ['branch', 'Statistics, test runs and traces', 'Ctrl Shift H, or Open statistics in the search (Ctrl K)', () => openHarness()],
  ];
}

/** Help: where things are (each a link there) and the keyboard shortcuts. */
export function openHelp() {
  const go = (fn) => () => closeSheetAnd(fn);
  const body = h('div', { class: 'sheet-body help-sheet' },
    h('section', { class: 'help-places' },
      h('h3', { class: 'keys-h' }, 'Where things are'),
      h('ul', { class: 'help-list' }, places().map(([ic, what, where, fn]) => h('li', null,
        fn ? h('button', { class: 'help-row', type: 'button', onclick: go(fn) }, h('span', { class: 'help-ic', 'aria-hidden': 'true' }, icon(ic)),
          h('span', { class: 'help-text' }, h('strong', null, what), h('span', null, where)), icon('chevronRight'))
          : h('div', { class: 'help-row static' }, h('span', { class: 'help-ic', 'aria-hidden': 'true' }, icon(ic)),
            h('span', { class: 'help-text' }, h('strong', null, what), h('span', null, where))))))),
    h('section', { class: 'help-keys' }, h('h3', { class: 'keys-h' }, 'Keyboard shortcuts'), shortcutGroups()));
  return sheet({ title: 'Help', wide: true, cls: 'keys help', body });
}

function shortcutGroups() {
  return h('div', { class: 'keys-sheet' }, shortcuts().map(([group, rows]) => h('section', { class: 'keys-group' },
    h('h4', { class: 'keys-sub' }, group),
    h('dl', { class: 'keys-list' }, rows.map(([k, what]) => h('div', { class: 'keys-row' },
      h('dt', null, k.includes('…') ? k.split(' … ').flatMap((x, i) => [i ? h('span', { class: 'keys-to' }, 'to') : null, keyChips(x)]) : keyChips(k)),
      h('dd', null, what)))))));
}
