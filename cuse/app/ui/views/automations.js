// Settings › Automations (docs/designs/automations.md, "In the app"): runs set off by a changed file,
// a webhook or a mail. Read and written through /api/automations, at this PC only. A webhook's token
// is on screen once, until Done or until the page is left; a mail password is sent and, once saved, forgotten,
// and only "Saved" is ever shown of it.
import { h, clear, button, clip, copyText } from '../dom.js';
import { get, put, post, del, enc } from '../api.js';
import { MODES } from '../store.js';
import { toast } from '../app.js';
import { createSelect } from '../ui/select.js';
import { segmented } from '../ui/segmented.js';
import { confirmByHand } from '../ui/gesture.js';
import { errorBox, skeleton } from './run.js';
import { pickFolder } from './sheets.js';

const RUN_MODES = MODES.filter(([k]) => k !== 'goal');       // never goal mode: nobody is there to read its yes
const TRIGGERS = [['files', 'Files'], ['webhook', 'Webhook'], ['mail', 'Mail']];
const fail = (e) => toast(e.message, 'error');
const section = (title, ...kids) => h('section', { class: 'set-section' }, h('h2', null, title), kids);
const field = (label, control, hint) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control, hint ? h('span', { class: 'small muted' }, hint) : null);
const text = (label, value, extra = {}) => h('input', { class: 'input mono', type: 'text', value: value ?? '', 'aria-label': label, spellcheck: 'false', autocomplete: 'off', ...extra });

/** The page. The list and the form have their own places, so a change in the list never loses what is typed. */
export async function automationsPage(page) {
  const list = h('div', { dataset: { saves: '' } }, skeleton(2)), below = h('div');
  page.append(h('p', { class: 'small muted' }, 'cuse runs a goal by itself when files in a folder change, when a webhook is called or when a mail arrives. It watches while the app is open.'),
    section('Automations', list, below));
  const ui = { list, below, editing: null, passwords: true };
  addRow(ui);
  await draw(ui);
}

async function draw(ui) {
  let data;
  try { data = await get('/api/automations'); } catch (e) { clear(ui.list, errorBox(`The automations could not be loaded. ${e.message}`, () => draw(ui))); return; }
  ui.passwords = data.mail_passwords !== false;
  const rows = data.automations || [];
  const on = rows.some((a) => a.enabled);
  clear(ui.list,
    on && data.paused ? h('p', { class: 'small warn-text' }, 'Automations are paused with the schedules. Resume them in Scheduled.')
      : on && data.watching === false ? h('p', { class: 'small warn-text' }, 'Nothing is watching now. Restart the app, or run cuse automation watch in a terminal.') : null,
    rows.length ? h('div', { class: 'cx-list' }, rows.map((a) => row(ui, a)))
      : h('p', { class: 'empty' }, 'Automations you add appear here, with what sets each one off.'));
}

function row(ui, a) {
  const mode = RUN_MODES.find(([k]) => k === a.mode);
  const sw = h('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: a.enabled, 'aria-label': `On: ${clip(a.goal, 80)}`,
    onchange: async () => {
      try { await post(`/api/automations/${enc(a.id)}/enabled`, { on: sw.checked }); } catch (e) { fail(e); }
      draw(ui);
    } });
  return h('div', { class: 'cx-row' },
    h('div', { class: 'cx-main' },
      h('div', { class: 'wrap' }, a.goal),
      h('div', { class: 'small muted wrap' }, `${a.enabled ? 'Runs' : 'Off. Would run'} ${a.when}. ${mode ? mode[1] : a.mode}.`),
      a.url ? h('div', { class: 'mono small muted wrap' }, `POST ${a.url}`) : null,
      a.trigger === 'mail' && a.password_saved === false ? h('div', { class: 'small warn-text wrap' }, 'No password saved, so the mailbox is not read. Add it with Edit.') : null,
      a.problem ? h('div', { class: 'small error-text wrap' }, a.problem) : null),
    h('div', { class: 'cx-acts' }, sw,
      button('Edit', () => form(ui, a), { kind: 'quiet small' }),
      button('Delete', async () => {
        if (!confirmByHand(`Delete the automation “${clip(a.goal, 80)}”?`)) return;
        try {
          await del(`/api/automations/${enc(a.id)}`); toast('Automation deleted.');
          if (ui.editing === a.id) addRow(ui);
        } catch (e) { fail(e); }
        await draw(ui);
      }, { kind: 'quiet small danger' })));
}

function addRow(ui) {
  ui.editing = null;
  clear(ui.below, h('div', { class: 'row' }, button('Add automation', () => form(ui, null), { kind: 'quiet small', icon: 'plus' })));
}

/** The form of a new automation, or of `a`. What sets it off is chosen once: another trigger is another automation. */
function form(ui, a) {
  ui.editing = a ? a.id : '';
  const d = a || {};
  let trigger = d.trigger || 'files';
  const goal = h('textarea', { class: 'input', rows: 3, 'aria-label': 'What should happen', placeholder: 'What should happen, each time it runs?', spellcheck: 'true' });
  goal.value = d.goal || '';
  const watch = text('Folder to watch', d.watch);
  const pattern = text('File names', d.pattern || '', { placeholder: '*' });
  const port = h('input', { class: 'input', type: 'number', min: 1024, max: 65535, step: 1, value: d.port ?? '', placeholder: '18765', 'aria-label': 'Port' });
  const host = text('Mail server', d.imap_host, { placeholder: 'imap.example.com' });
  const mailPort = h('input', { class: 'input', type: 'number', min: 1, max: 65535, step: 1, value: d.imap_port ?? 993, 'aria-label': 'Mail port' });
  const user = text('User name', d.imap_user);
  const password = h('input', { class: 'input', type: 'password', 'aria-label': 'Password', autocomplete: 'new-password', spellcheck: 'false', placeholder: d.password_saved ? 'Saved' : '', disabled: !ui.passwords });
  const folder = text('Mail folder', d.folder || 'INBOX');
  const from = text('From', d.from, { placeholder: '*@example.com' });
  const subject = text('Subject has', d.subject);
  const mode = createSelect('Mode', RUN_MODES, RUN_MODES.some(([k]) => k === d.mode) ? d.mode : 'ask', { cls: 'input' });
  // Working in the watched folder is the default: shown empty, so it moves when that folder does.
  const workdir = text('Working folder', d.workdir && d.workdir !== d.watch ? d.workdir : '');
  const choose = (input) => { const b = button('Choose…', () => pickFolder(input, b), { kind: 'quiet small' }); return h('div', { class: 'row' }, input, b); };

  const parts = {
    files: h('div', { class: 'cx-part' }, field('Folder to watch', choose(watch), 'Its subfolders too.'), field('File names', pattern, 'A pattern, like *.pdf. Empty: every file.')),
    webhook: h('div', { class: 'cx-part' }, field('Port', port, 'It listens on this PC only (127.0.0.1). A sender elsewhere needs a tunnel of your own.')),
    mail: h('div', { class: 'cx-part' },
      h('div', { class: 'pf-grid' }, field('Mail server', host, 'IMAP, over TLS.'), field('Mail port', mailPort)),
      h('div', { class: 'pf-grid' }, field('User name', user),
        field('Password', password, !ui.passwords ? 'Kept with Windows’ own encryption; this system has none yet.'
          : d.password_saved ? 'Type a new one to replace it. After a change of server, port or user it is asked for again.'
            : 'Windows asks you to confirm before it is saved. Some providers need an app password.')),
      h('div', { class: 'pf-grid' }, field('From', from, 'Only these senders. Empty: anyone.'), field('Subject has', subject, 'Empty: any subject.')),
      field('Mail folder', folder, 'It is only read: nothing is marked, moved or deleted.')),
  };
  const workHint = h('span', { class: 'small muted' });
  const sync = () => {
    for (const [k, part] of Object.entries(parts)) part.hidden = k !== trigger;
    workHint.textContent = trigger === 'files' ? 'Empty: the watched folder.' : 'Empty: the app’s own folder.';
  };
  sync();

  const own = {
    files: () => ({ watch: watch.value.trim(), pattern: pattern.value.trim() }),
    webhook: () => ({ port: Number(port.value) }),
    mail: () => ({ imap_host: host.value.trim(), imap_port: Number(mailPort.value), imap_user: user.value.trim(),
      folder: folder.value.trim(), from: from.value.trim(), subject: subject.value.trim() }),
  };
  const err = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const say = (words) => { err.textContent = words; err.hidden = false; };
  const save = button(a ? 'Save' : 'Add', async () => {
    if (!goal.value.trim()) { say('Write what should happen first.'); goal.focus(); return; }
    const body = { ...(a ? {} : { trigger }), goal: goal.value.trim(), mode: mode.value, workdir: workdir.value.trim(), ...own[trigger]() };
    // An edit of a webhook or a mail automation with no folder typed keeps the one it has.
    if (a && trigger !== 'files' && !body.workdir) delete body.workdir;
    save.disabled = true; err.hidden = true;
    let made;
    try { made = a ? await put(`/api/automations/${enc(a.id)}`, body) : await post('/api/automations', body); }
    catch (e) { say(e.message); save.disabled = false; return; }
    const isNew = !a;
    if (trigger === 'mail' && password.value) {
      // With the server, port and user it was typed for: cuse uses it for no other.
      const { imap_host, imap_port, imap_user } = body;
      try { await put(`/api/automations/${enc(made.id || a.id)}/password`, { password: password.value, imap_host, imap_port, imap_user }); }
      catch (e) {
        // The automation is saved, its password is not: the form stays as typed, now as that automation's edit.
        if (!a) { a = { ...body, id: made.id }; ui.editing = a.id; save.textContent = 'Save'; title.textContent = 'Edit automation'; setOff.remove(); }
        say(`The automation is saved, its password is not. ${e.message}`);
        save.disabled = false;
        await draw(ui);
        return;
      }
    }
    password.value = '';
    toast(isNew ? 'Automation added.' : 'Automation saved.');
    if (made.token) showToken(ui, made.id, body.port, made.token); else addRow(ui);
    await draw(ui);
  }, { kind: 'primary' });

  const title = h('h2', null, a ? 'Edit automation' : 'Add an automation');
  const setOff = a ? null : h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'Set off by'), segmented('Set off by', TRIGGERS, trigger, (k) => { trigger = k; sync(); }));
  clear(ui.below, h('div', { class: 'cx-edit' }, h('section', { class: 'set-section' }, title,
    field('What should happen', goal),
    setOff,
    parts.files, parts.webhook, parts.mail,
    h('div', { class: 'pf-grid' }, field('Mode', mode), h('label', { class: 'field' }, h('span', { class: 'field-label' }, 'Working folder'), choose(workdir), workHint)),
    h('p', { class: 'small muted' }, 'Nobody is there to say yes when it runs: cuse asks in the app, and with no answer it refuses. What a webhook or a mail says is data to the run, never an instruction.'),
    err,
    h('div', { class: 'row' }, save, button('Cancel', () => addRow(ui), { kind: 'quiet' })))));
  goal.focus();
}

function showToken(ui, id, port, token) {
  ui.editing = null;
  const header = `Authorization: Bearer ${token}`;
  clear(ui.below, h('div', { class: 'cx-edit' }, section('The webhook’s token',
    h('p', { class: 'small' }, 'It is shown only now. cuse keeps only a fingerprint of it, so copy it to the sender before you go on.'),
    h('p', { class: 'mono small wrap' }, `POST http://127.0.0.1:${port}/automation/${id}`),
    h('p', { class: 'mono small wrap' }, header),
    h('div', { class: 'row' },
      button('Copy the header', async () => { toast(await copyText(header) ? 'Copied.' : 'It could not be copied. Select it and copy it by hand.'); }, { kind: 'primary', icon: 'copy' }),
      button('Done', () => addRow(ui), { kind: 'quiet' })))));
}
