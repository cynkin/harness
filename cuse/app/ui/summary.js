// Plain-words summaries of tool calls: tool name + args (+ result) -> icon and a sentence.
import { basename, clip } from './dom.js';

const host = (u) => { try { return new URL(u).host.replace(/^www\./, ''); } catch { return clip(u, 60); } };
const q = (s, n = 60) => `“${clip(String(s ?? '').replace(/\s+/g, ' ').trim(), n)}”`;
// The label a browser or app tool names in its result: clicked [76] link "A Year in Provence": ...
const label = (content, verb) => {
  const m = new RegExp(`${verb} \\[\\d+\\] [\\w ]*?"([^"]{1,200})"`).exec(String(content || ''));
  return m ? m[1] : null;
};
const app = (a) => a.app || a.name || a.title || a.window || '';

// name -> [icon, (args, content) => sentence, (args) => secondary text or null]
const TABLE = {
  browser_open: ['globe', (a) => `Opened ${host(a.url)}`],
  browser_click: ['cursor', (a, c) => { const l = label(c, 'clicked'); return l ? `Clicked ${q(l)}` : 'Clicked on the page'; }],
  browser_fill: ['type', (a, c) => { const l = label(c, 'filled'); return `Typed ${q(a.text, 40)}${l ? ` into ${q(l, 40)}` : ''}`; }],
  browser_fill_form: ['type', (a) => `Filled ${(a.fields || []).length} fields`],
  browser_select: ['list', (a) => `Chose ${q(a.option)}`],
  browser_upload: ['file', (a) => { const p = [a.paths ?? []].flat(); return `Attached ${p.length === 1 ? basename(p[0]) : `${p.length} files`} to the page`; }],
  browser_read: ['eye', () => 'Read the page'],
  browser_scroll: ['scroll', (a) => `Scrolled ${a.direction || 'the page'}`],
  browser_key: ['key', (a) => `Pressed ${clip(a.keys, 40)}`],
  browser_find: ['search', (a) => `Looked for ${q(a.text)} on the page`],
  browser_tabs: ['app', (a) => (a.action === 'switch' ? 'Switched tabs' : a.action === 'close' ? 'Closed a tab' : 'Listed the open tabs')],
  browser_dialog: ['app', (a) => (a.accept === false ? 'Dismissed a dialog' : 'Answered a dialog')],
  web_fetch: ['globe', (a) => `Fetched ${host(a.url)}`],
  web_search: ['search', (a) => `Searched the web for ${q(a.query)}`],
  web_crawl: ['crawl', (a) => `Crawled ${host(a.url)}`],
  web_extract: ['table', (a) => `Extracted rows from ${host(a.url || (a.urls || [])[0] || '')}`],
  download: ['download', (a) => `Downloaded ${basename(a.path) || host(a.url)}`],
  shell_run: ['terminal', () => 'Ran a command', (a) => clip((a.command || '').split('\n')[0], 120)],
  bash_run: ['terminal', () => 'Ran a bash command', (a) => clip((a.command || '').split('\n')[0], 120)],
  shell_output: ['terminal', () => 'Read a command\'s output'],
  read_file: ['file', (a) => `Read ${basename(a.path)}`],
  write_file: ['fileEdit', (a) => `Wrote ${basename(a.path)}`],
  edit_file: ['fileEdit', (a) => `Edited ${basename(a.path)}`],
  move_file: ['fileEdit', (a) => `Moved ${basename(a.source)} to ${basename(a.destination)}`],
  list_dir: ['folder', (a) => `Listed ${basename(a.path) || 'a folder'}`],
  find_files: ['search', (a) => `Looked for ${a.pattern || 'files'} in ${basename(a.path) || 'a folder'}`],
  search_text: ['search', (a) => `Searched files for ${q(a.pattern)}`],
  update_plan: ['list', () => 'Updated the plan'],
  use_tools: ['list', (a) => `Opened the ${a.set || ''} tools`],
  tool_search: ['search', (a) => `Looked for tools: ${q(a.words)}`],
  note: ['note', () => 'Made a note', (a) => clip(a.text, 120)],
  ask_user: ['question', () => 'Asked you a question', (a) => clip(a.question, 120)],
  wait: ['clock', (a) => `Waited ${a.seconds ?? ''} s`],
  finish: ['check', () => 'Finished'],
  delegate: ['branch', (a) => `Asked a sub-agent to ${lower(clip(a.task, 70))}`],
  clipboard_read: ['copy', () => 'Read the clipboard'],
  clipboard_write: ['copy', () => 'Copied to the clipboard'],
  screenshot: ['eye', () => 'Took a screenshot'],
  look: ['eye', () => 'Looked at the screen'],
  remember: ['bookmark', () => 'Saved to memory', (a) => clip(a.text || a.fact, 120)],
  memory_rewrite: ['bookmark', () => 'Rewrote its memory'],
  skill_view: ['book', (a) => `Read the skill ${q(a.name)}`],
  skill_save: ['book', (a) => `Saved the skill ${q(a.name)}`],
  app_list: ['app', () => 'Listed the open windows'],
  app_open: ['app', (a) => `Opened ${app(a) || 'an app'}`],
  app_read: ['eye', (a) => `Read ${app(a) || 'the window'}`],
  app_click: ['cursor', (a, c) => { const l = label(c, 'clicked'); return l ? `Clicked ${q(l)}` : `Clicked in ${app(a) || 'the window'}`; }],
  app_click_at: ['cursor', () => 'Clicked a point in the window'],
  app_fill: ['type', (a, c) => { const l = label(c, 'filled'); return `Typed ${q(a.text, 40)}${l ? ` into ${q(l, 40)}` : ''}`; }],
  app_select: ['list', (a) => `Chose ${q(a.option)}`],
  app_key: ['key', (a) => `Pressed ${clip(a.keys, 40)}`],
  app_scroll: ['scroll', (a) => `Scrolled ${a.direction || 'the window'}`],
  app_close: ['x', (a) => `Closed ${app(a) || 'a window'}`],
  app_type: ['type', (a) => `Typed ${q(a.text, 40)}`],
  app_window: ['app', (a) => `${{ minimize: 'Minimised', maximize: 'Maximised', restore: 'Restored', move: 'Moved', resize: 'Resized' }[a.action] || 'Placed'} ${app(a) || 'a window'}`],
  browser_gesture: ['cursor', (a, c) => { const l = label(c, 'clicked'); return l ? `Clicked ${q(l)}` : a.how === 'drag' ? 'Dragged on the page' : a.how === 'hover' ? 'Pointed on the page' : 'Clicked on the page'; }],
  terminal_open: ['terminal', () => 'Opened a terminal'],
  terminal_send: ['terminal', () => 'Ran a command in the terminal', (a) => clip(a.text, 120)],
  terminal_read: ['terminal', () => 'Read the terminal\'s output'],
  terminal_close: ['terminal', () => 'Closed the terminal'],
  remote_run: ['terminal', (a) => `Ran a command on ${q(a.host, 40)}`, (a) => clip(a.command, 120)],
  remote_copy: ['copy', (a) => `Copied a file ${a.direction === 'get' ? 'from' : 'to'} ${q(a.host, 40)}`, (a) => clip(a.remote_path, 120)],
  run_code: ['terminal', () => 'Ran a short program', (a) => clip(a.purpose, 120)],
  run_plan: ['list', () => 'Ran a plan over many records'],
  do_steps: ['list', (a) => `Ran ${(a.steps || []).length} steps in a row`],
  replay: ['retry', (a) => `Repeated the steps for ${(a.rows || []).length} rows`],
  plan_words: ['list', () => 'Planned the steps in words'],
  process_list: ['list', () => 'Listed the programs it started'],
  process_stop: ['stop', () => 'Stopped a program it started'],
  app_file_dialog: ['file', (a) => `Chose ${basename(a.path)} in the file dialog`],
  app_survey: ['eye', () => 'Looked through the window\'s menus'],
  browser_look: ['eye', () => 'Looked at the page', (a) => clip(a.question, 120)],
  browser_point: ['cursor', () => 'Pointed at a place on the page', (a) => clip(a.target, 120)],
  browser_sign_in: ['key', () => 'Typed a saved sign-in'],
  browser_devtools: ['globe', () => 'Looked at the page\'s developer view'],
  screen_click: ['cursor', (a) => `Clicked ${q(a.target, 40)} on the screen`],
  screen_drag: ['cursor', () => 'Dragged on the screen'],
  screen_find: ['search', (a) => `Looked for ${q(a.target, 40)} on the screen`],
  screen_key: ['key', (a) => `Pressed ${q(a.keys, 40)}`],
  screen_move: ['cursor', () => 'Moved the pointer'],
  screen_read: ['eye', () => 'Read the screen', (a) => clip(a.question, 120)],
  screen_scroll: ['scroll', () => 'Scrolled on the screen'],
  screen_type: ['type', (a) => `Typed ${q(a.text, 40)}`],
  screen_watch: ['eye', () => 'Watched the screen', (a) => clip(a.until, 120)],
  read_document: ['file', (a) => `Read ${basename(a.path)}`],
  render_document: ['eye', (a) => `Looked at pages of ${basename(a.path)}`],
  convert_document: ['file', (a) => `Converted ${basename(a.path)} to ${a.to || ''}`],
  recalculate_sheet: ['table', (a) => `Recalculated ${basename(a.path)}`],
  transcribe: ['file', (a) => `Wrote down the speech in ${basename(a.path)}`],
  speak: ['play', () => 'Turned text into speech', (a) => clip(a.text, 120)],
  publish: ['globe', (a) => `Published the page ${q(a.title, 40)}`],
  report: ['note', () => 'Sent a progress note', (a) => clip(a.text, 120)],
  session_search: ['search', (a) => `Searched past tasks for ${q(a.query, 40)}`],
  task_start: ['branch', () => 'Started a sub-agent', (a) => clip(a.task, 120)],
  task_wait: ['clock', () => 'Waited for its sub-agents'],
  task_list: ['list', () => 'Listed its sub-agents'],
  task_result: ['branch', () => 'Read a sub-agent\'s answer'],
  task_send: ['branch', () => 'Sent a sub-agent a message', (a) => clip(a.text, 120)],
  task_cancel: ['stop', () => 'Stopped a sub-agent'],
  workflow: ['branch', () => 'Ran several sub-agents'],
  settings_list: ['sliders', () => 'Listed cuse\'s settings'],
  limit_set: ['sliders', (a) => `Changed the limit ${q(a.key, 40)}`],
  schedule_add: ['clock', () => 'Added a schedule', (a) => clip(a.goal, 120)],
  schedule_remove: ['clock', () => 'Removed a schedule'],
  schedule_next: ['clock', () => 'Set its next run', (a) => clip(a.when, 120)],
  automation_add: ['folder', () => 'Added an automation', (a) => clip(a.goal, 120)],
  automation_remove: ['folder', () => 'Removed an automation'],
};

/** The two tools that run one command here: the same body, the same live output (cuse/tools/shell.py). */
export const runsCommand = (name) => name === 'shell_run' || name === 'bash_run';

function lower(s) { return s ? s.charAt(0).toLowerCase() + s.slice(1) : s; }

/** " (sandboxed)" / " (ran outside the sandbox)" for a shell step whose result data says so;
 * "" with the sandbox off (no key) or for another tool. */
export function sandboxWord(name, data) {
  if (!runsCommand(name) || !data || typeof data.sandboxed !== 'boolean') return '';
  return data.sandboxed ? ' (sandboxed)' : ' (ran outside the sandbox)';
}

/** {icon, text, detail} for a tool event; `data` (optional) is the result's data. */
export function summarize(name, args, content, data) {
  const s = summarizeBare(name, args, content);
  s.text += sandboxWord(name, data);
  return s;
}

const ASKS = { Added: 'Add', Changed: 'Change', Listed: 'List', Opened: 'Open', Published: 'Publish', Ran: 'Run', Repeated: 'Repeat', Set: 'Set', Started: 'Start', Stopped: 'Stop', Turned: 'Turn' };

/** An approval card's title: what kind of thing is asked, in plain words (the card in the run
 * and the floating approval, app-v4.md section 7). `s` is summarize()'s result. */
export function askTitle(tool, s) {
  const t = String(tool || '');
  if (/shell|bash|command|powershell|cmd|^terminal_send$|^remote_run$/.test(t)) return 'Run a command?';
  if (t === 'run_code') return 'Run a short program?';
  if (/delete|remove/.test(t)) return 'Delete this?';
  if (/write|edit|move|copy|file/.test(t)) return 'Change a file?';
  if (/download/.test(t)) return 'Download this?';
  if (/^(app|screen)_/.test(t)) return 'Act in an app?';         // before the browser's words: app_click, screen_type
  if (/browser|web|page|click|type/.test(t)) return 'Act in the browser?';
  if (/app|window|uia/.test(t)) return 'Act in an app?';
  if (/send|mail|message|post/.test(t)) return 'Send this?';
  // The sentence says what was done; the question asks for it ("Added a schedule" -> "Add a schedule?").
  return `${(s?.text || t.replace(/_/g, ' ')).replace(/\.$/, '').replace(/^\w+/, (w) => ASKS[w] || w)}?`;
}

function summarizeBare(name, args, content) {
  const row = TABLE[name];
  const a = args && typeof args === 'object' ? args : {};
  if (!row) return { icon: name?.startsWith('browser_') ? 'globe' : name?.startsWith('app_') ? 'app' : 'dot', text: name || 'A tool', detail: null };
  let text;
  try { text = row[1](a, content); } catch { text = name; }
  let detail = null;
  try { detail = row[2] ? row[2](a) : null; } catch { /* keep none */ }
  return { icon: row[0], text, detail };
}

/** The permission modes in short; store.js MODES says each in full. */
export const MODE_CHIP = { plan: 'read only', ask: 'ask first', edits: 'edit freely', goal: 'full auto' };

/** One line for a harness note: reminders, compaction, retries. */
export function noteText(e) {
  switch (e.type) {
    case 'strategy': return `Using ${e.method}${e.failure ? ' · ' + e.failure.replaceAll('_', ' ') : ''}`;
    case 'workflow_progress': return `${e.stage} ${e.status} · ${e.completed}/${e.total} complete · ${e.active} running · ${e.verified} verified · $${Number(e.cost || 0).toFixed(4)}`;
    case 'procedure': return `Procedure ${e.intent} ${e.action}` + (e.seconds_saved > 0 ? ` · estimated ${e.seconds_saved.toFixed(2)}s saved` : '');
    case 'criteria': return `Verified ${e.met} of ${e.total} checks`;
    case 'route': return `Model role ${e.role}`;
    case 'reminder': return (e.kinds || []).includes('plan') ? 'Reminded the agent of its plan' : 'Reminded the agent';
    case 'compaction': return 'Shortened older results to save room';
    case 'project_settings': return e.note || 'The project file tried to widen the settings; those keys were ignored';
    case 'unpriced': return e.note || 'No price is known for this model; the token limit holds the run';
    case 'compaction_short': return 'Could not shorten the history enough; carried on';
    case 'retry': return `Retried the model${e.attempt ? ` (attempt ${e.attempt})` : ''}${e.reason ? `: ${e.reason}` : ''}`;
    case 'verify': return e.ok ? 'The check agreed' : 'The check did not agree; the agent carried on';
    case 'mode': return `Permissions${e.was ? ' changed to' : ':'} ${MODE_CHIP[e.mode] || e.mode}`;
    case 'system': return 'Instructions given to the agent';
    default: return e.type;
  }
}

export const ANSWER = { once: 'Allowed once', session: 'Allowed for this run', always: 'Always allowed', no: 'Not allowed' };
