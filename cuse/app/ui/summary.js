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
};

function lower(s) { return s ? s.charAt(0).toLowerCase() + s.slice(1) : s; }

/** " (sandboxed)" / " (ran outside the sandbox)" for a shell step whose result data says so;
 * "" with the sandbox off (no key) or for another tool. */
export function sandboxWord(name, data) {
  if (name !== 'shell_run' || !data || typeof data.sandboxed !== 'boolean') return '';
  return data.sandboxed ? ' (sandboxed)' : ' (ran outside the sandbox)';
}

/** {icon, text, detail} for a tool event; `data` (optional) is the result's data. */
export function summarize(name, args, content, data) {
  const s = summarizeBare(name, args, content);
  s.text += sandboxWord(name, data);
  return s;
}

/** An approval card's title: what kind of thing is asked, in plain words (the card in the run
 * and the floating approval, app-v4.md section 7). `s` is summarize()'s result. */
export function askTitle(tool, s) {
  const t = String(tool || '');
  if (/shell|command|powershell|cmd/.test(t)) return 'Run a command?';
  if (/delete|remove/.test(t)) return 'Delete this?';
  if (/write|edit|move|copy|file/.test(t)) return 'Change a file?';
  if (/download/.test(t)) return 'Download this?';
  if (/browser|web|page|click|type/.test(t)) return 'Act in the browser?';
  if (/app|window|uia/.test(t)) return 'Act in an app?';
  if (/send|mail|message|post/.test(t)) return 'Send this?';
  return `${(s?.text || t.replace(/_/g, ' ')).replace(/\.$/, '')}?`;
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

/** One line for a harness note: reminders, compaction, retries. */
export function noteText(e) {
  switch (e.type) {
    case 'reminder': return (e.kinds || []).includes('plan') ? 'Reminded the agent of its plan' : 'Reminded the agent';
    case 'compaction': return 'Shortened older results to save room';
    case 'project_settings': return e.note || 'The project file tried to widen the settings; those keys were ignored';
    case 'compaction_short': return 'Could not shorten the history enough; carried on';
    case 'retry': return `Retried the model${e.attempt ? ` (attempt ${e.attempt})` : ''}${e.reason ? `: ${e.reason}` : ''}`;
    case 'verify': return e.ok ? 'The check agreed' : 'The check did not agree; the agent carried on';
    case 'system': return 'Instructions given to the agent';
    default: return e.type;
  }
}

export const ANSWER = { once: 'Allowed once', session: 'Allowed for this run', always: 'Always allowed', no: 'Not allowed' };
