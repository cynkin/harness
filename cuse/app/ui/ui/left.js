// What is left to say so a person is not misled: what a failed turn left behind, and how much of a
// command an approval shows is out of sight. Plain functions, one file for both looks.

// Tools that change nothing outside the run. Any other tool, one cuse does not know (an MCP server's)
// too, counts as having done something. Tools that call others (run_code, do_steps, delegate) are left out.
const READS = new Set(('read_file list_dir find_files search_text web_fetch web_search web_crawl web_extract browser_read browser_find browser_look browser_open browser_scroll browser_devtools app_list app_read app_survey app_scroll screen_read screen_find screen_look screen_watch screen_scroll screenshot clipboard_read read_document render_document process_list shell_output terminal_read session_search settings_list config_check skill_view tool_search use_tools task_list task_result task_wait ask_user note report update_plan plan_words finish wait').split(' '));
const FILES = /write|edit|create|move|copy|rename|delete|remove|append/;

/** One sentence for a turn that failed: "Nothing was changed." only when every step just read. */
export function leftBehind(turn) {
  const files = new Set();
  let acted = false;
  for (const e of turn) {
    if (e.type !== 'tool' || READS.has(e.name)) continue;
    const path = FILES.test(e.name || '') && (e.args?.dest || e.args?.path);
    if (!path) acted = true;
    else if (e.ok !== false) files.add(String(path));
    else if (e.interrupted) acted = true;
  }
  const n = files.size;
  const kept = n === 1 ? '1 file it changed stays as it is' : `${n} files it changed stay as they are`;
  if (n && acted) return `${kept}, and what it did with commands, clicks or apps is not undone.`;
  if (n) return `${kept}.`;
  return acted ? 'What it already did with commands, clicks or apps is not undone.' : 'Nothing was changed.';
}

/** Is this error about a model's key? 'missing' (none is set), 'refused' (the service did not take it) or ''. */
export function keyTrouble(error) {
  const t = String(error || '').replace(/\bline \d+/g, '');
  if (/\b429\b|rate.?limit|too many requests|quota/i.test(t)) return '';
  if (/\b\w*KEY\w* is not set\b/.test(t)) return 'missing';
  return /\b40[13]\b|unauthori[sz]ed|api key|authenticat/i.test(t) ? 'refused' : '';
}

/** Why a run failed, or ''. The harness writes the reason of an 'error' end in its answer (loop.py, runs.py). */
export function whyEnded(end) {
  return String(end?.error || (end?.status === 'error' && end.answer) || '').trim();
}

/** The headline when the reason is of no known kind: the reason itself is then shown unfolded. */
export const UNKNOWN = 'Cuse stopped because something went wrong.';

/** The sentence a failed turn opens with, from how it stopped. Plain words; the exception string
 * is never the headline (it is the block below). */
export function failWords(status, error, cut = false) {
  const t = String(error || '');
  if (status === 'gave_up') return 'Cuse gave up: it could not find a way to finish.';
  if (status === 'out_of_budget') return 'Cuse stopped at its limit before it finished.';
  if (cut) return 'It was cut off before it finished: cuse or the PC closed while it worked.';
  if (status === 'stopped') return 'You stopped it before it finished.';
  if (/\b429\b|rate.?limit|too many requests|quota/i.test(t)) return 'Cuse stopped because the model service is limiting requests.';
  const key = keyTrouble(t);
  if (key) return key === 'missing' ? 'Cuse stopped because no key is saved for the model service.' : 'Cuse stopped because the model service did not accept its key.';
  if (/\b5\d\d\b|unavailable|overloaded|timed? ?out|no answer in|could not connect|connection|provider|network|\bdns\b|\bssl\b/i.test(t)) return 'Cuse stopped because the model service stopped answering.';
  if (/traceback|\bFile "|\b\w*Error\b|exception/i.test(t)) return 'Cuse stopped because of a bug in its own code.';
  return UNKNOWN;
}

/** What a cost limit does not hold: one sentence when any of `models` ("provider:model") has no known price
 * and a cost limit is set, else ''. The run says the same once it calls one (loop.py say_unpriced). */
export function noPrice(cfg, models) {
  const none = (models || []).filter((m) => (cfg?.unpriced || []).includes(m)), lim = cfg?.limits || {};
  if (!none.length || lim.limit_by === 'tokens' || !(lim.cost > 0)) return '';
  const names = none.map((m) => m.slice(m.indexOf(':') + 1));
  const who = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0];
  return `No price is known for ${who}, so the $${lim.cost.toFixed(2)} cost limit cannot count ${names.length > 1 ? 'them' : 'it'}. The limit of ${(lim.tokens || TOKENS).toLocaleString('en-US')} new tokens a run holds instead.`;
}
const TOKENS = 2000000;                            // limits.py's default: what holds when no token limit is set

/** The words under a scrolled box whose end is not in view, or '' when the end can be read. */
export function linesBelow(box, lineHeight) {
  const n = Math.round((box.scrollHeight - box.clientHeight - box.scrollTop) / lineHeight);
  return n > 0 ? `${n} more line${n === 1 ? '' : 's'} below. Read to the end before you answer.` : '';
}
