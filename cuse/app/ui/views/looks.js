// The way between the old and the new look (look.js, docs/designs/app-looks.md), as both looks show
// it: a section in Settings > Appearance and two commands in Ctrl+K. Shared by both on purpose.
import { h, button } from '../dom.js';
import { look } from '../look.js';
import { changeLook, openBeside } from '../app.js';

const back = () => (look() === 'classic' ? 'Open the new look' : 'Back to the old look');

export function lookSection() {
  const old = look() === 'classic';
  return h('section', { class: 'set-section set-looks' }, h('h2', null, 'Old and new look'),
    h('p', { class: 'muted' }, `This window shows the ${old ? 'old' : 'new'} look. Both show the same tasks, live. A switch keeps your place and a half-written note.`),
    h('div', { class: 'row' }, button(back(), () => changeLook(), { title: `${back()} (Ctrl+Shift+L)` }),
      button('Open both side by side', () => openBeside(), { kind: 'quiet', title: 'The other look in a second window, to compare' })));
}

/** For the command palette: [title, keys, run]. */
export const lookCommands = () => [[back(), 'Ctrl Shift L', () => changeLook()], ['Open the old and new look side by side', '', () => openBeside()]];
