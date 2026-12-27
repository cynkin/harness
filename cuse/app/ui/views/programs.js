// Settings › Workspace: the switches for two programs the person installs apart, control ([control],
// internal notes) and watch-mon ([monitor], internal notes). Saved at once. cuse says
// whether each is installed and open. control is on by default once installed, and cannot be switched before.
import { h, clear } from '../dom.js';
import { get, put } from '../api.js';
import { toast, refreshInfo } from '../app.js';
import { segmented } from '../ui/segmented.js';

const NEXT = 'Counts from your next message; a task that is running keeps what it started with.';
const LEVELS = [['metrics', 'Metrics'], ['activity', 'Activity'], ['full', 'Full']];
const small = (...t) => h('p', { class: 'small muted' }, t);
const warn = (...t) => h('p', { class: 'small warn-text' }, t);
const code = (t) => h('code', null, t);

// Amber only where the person must act: the switch is on and the program is not there.
const controlState = (s, on, say = on ? warn : small) => !s.installed ? small('control is not installed on this PC, so cuse does the work itself. Install it to use this switch.')
  : s.own ? small('Your own values under ', code('[desktop]'), ' in cuse.toml win over this switch.')
  : s.carried ? small('control came with cuse and starts when a task needs it.')
  : s.open ? small('control is open.')
  : say('control is installed but not open. Until you open it, cuse does the work itself.');

const monitorState = (s, on, say = on ? warn : small) => s.own ? small('Your own ', code('[mcp.monitor]'), ' entry in cuse.toml is used instead, also while this switch is off. Change it in Hooks and MCP.')
  : !s.installed ? say('watch-mon is not installed on this PC. Until it is, tasks run without it.')
  : s.open ? small('watch-mon is open.')
  : say('watch-mon is installed but not open. Until you open it, tasks run without it.');

/** Both sections. `cfg` is GET /api/state's config, `locks` what the organization holds. */
export function programSections(cfg, locks = {}) {
  const box = h('div', { dataset: { saves: '' } });   // each switch is saved as it is made
  let states = null;
  async function save(patch, what) {
    try { await put('/api/settings', patch); await refreshInfo(); toast(`${what} saved.`); }
    catch (e) { toast(e.message, 'error'); draw(); }            // back to what holds, so the next press sends it again
  }
  const toggle = (text, on, locked, change) => h('label', { class: 'check' },
    h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: on, disabled: locked, onchange: (ev) => change(ev.target.checked ? 'on' : 'off') }), h('span', null, text));
  const section = (title, ...kids) => h('section', { class: 'set-section' }, h('h2', null, title), kids);

  function draw() {
    const watch = cfg.monitor || {}, allowed = locks.mcp_servers_allowed;
    const org = Array.isArray(allowed) && !allowed.includes('monitor');
    const on = watch.use === 'on' && !org;
    const own = states?.monitor?.own;
    const there = states === false || !!states?.control.installed;      // not known: cuse refuses it itself
    const faster = cfg.control?.use === 'on' && (there || !states);
    const unknown = states === false ? small('Whether it is installed and open could not be checked.') : null;
    clear(box,
      section('Faster input (control)',
        toggle('Use control where it is faster', faster, !there, (use) => save({ control: { use } }, 'Faster input')),
        small('A separate program that is faster at clicks, typing and pictures in apps. The browser stays with cuse. cuse checks every action as before. ', NEXT),
        states ? controlState(states.control, faster) : unknown),
      section('History of this PC (watch-mon)',
        toggle('Let tasks read what watch-mon recorded', on, org, (use) => save({ monitor: { use } }, 'History of this PC')),
        small('What it answers goes to the model’s provider. Tasks can only read it. ', on ? '' : 'It starts at Activity: which programs did what and when, without recorded text. ', NEXT),
        org ? small('Set by your organization') : states ? monitorState(states.monitor, on) : unknown,
        on && Array.isArray(cfg.toolsets) && !cfg.toolsets.includes('mcp') ? warn('The tool set mcp is off, so tasks do not get it.') : null,
        on && !own ? h('div', { class: 'field program-level' }, h('span', { class: 'field-label' }, 'What a task may read'),
          segmented('What a task may read', LEVELS, watch.access || 'activity', (access) => save({ monitor: { access } }, 'What a task may read')),
          h('span', { class: 'small muted' }, 'Metrics: which programs you used and when, performance, traffic and ports. Activity: also what each program did, event by event. Full: also recorded text, so window titles, pages, messages and commands. A stricter setting in watch-mon itself still holds.')) : null));
  }
  draw();
  get('/api/settings?programs=1').then((s) => { states = s.programs || false; }).catch(() => { states = false; }).then(draw);
  return box;
}
