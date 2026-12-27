"""Settings › Automations in the page (cuse/app/ui/views/automations.js), under node with a stand-in
page and server: what is shown, what is sent, and that no secret stays on screen."""
import re

import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")

REAL = ["views/automations.js", "dom.js", "ui/segmented.js"]
STUBS = {
    "icons.js": "export const icon = () => document.createElement('svg');",
    "api.js": """export const sent = []; export const answers = {};
const go = (m) => async (p, b) => { if (m !== 'GET') sent.push([m, p, b]); const a = answers[`${m} ${p}`]; if (a instanceof Error) throw a; return structuredClone(a ?? { ok: true }); };
export const get = go('GET'), post = go('POST'), put = go('PUT'), del = go('DELETE'); export const enc = encodeURIComponent;""",
    "app.js": "export const toasts = []; export const toast = (t, kind) => { toasts.push([t, kind || '']); };",
    "store.js": "export const MODES = [['plan', 'Read only', ''], ['ask', 'Ask before changes', ''], ['edits', 'Edit freely', ''], ['goal', 'Full auto', '']];",
    "ui/gesture.js": "export const asked = []; export const says = { yes: true }; export const confirmByHand = (m) => { asked.push(m); return says.yes; };",
    "ui/select.js": """import { h } from '../dom.js'; export const createSelect = (label, options, value) => {
  const el = h('button', { 'aria-label': label }); el.options = options; el.value = value; return el; };""",
    "views/run.js": "import { h } from '../dom.js'; export const skeleton = () => h('div'); export const errorBox = (t) => h('p', null, t);",
    "views/sheets.js": "export const pickFolder = async (input) => { input.value = 'C:\\\\Picked'; };",
}
START = """
import { sent, answers } from './api.js'; import { toasts } from './app.js'; import { asked, says } from './ui/gesture.js';
import { automationsPage } from './views/automations.js';
const files = { id: 'aaa111', trigger: 'files', goal: 'sort the scans', watch: 'C:\\\\Scans', pattern: '*.pdf', mode: 'ask', workdir: 'C:\\\\Scans', enabled: true, when: 'when *.pdf changes in C:\\\\Scans', problem: '' };
const hook = { id: 'bbb222', trigger: 'webhook', goal: 'file the order', port: 18765, mode: 'edits', workdir: 'C:\\\\Work', enabled: false, when: 'when a webhook calls port 18765', url: 'http://127.0.0.1:18765/automation/bbb222', problem: '' };
const mail = { id: 'ccc333', trigger: 'mail', goal: 'file the bill', imap_host: 'imap.example.com', imap_port: 993, imap_user: 'me', folder: 'INBOX', from: '', subject: '', mode: 'ask', workdir: 'C:\\\\Work', enabled: true, when: 'when a mail arrives for me', problem: '', password_saved: false };
const listing = (...rows) => { answers['GET /api/automations'] = { automations: rows, paused: false, watching: true, mail_passwords: true }; };
const page = document.createElement('div'); document.body.append(page);
const open = async () => { page.replaceChildren(); await automationsPage(page); await tick(); };
const fill = (label, value) => { named(page, label).value = value; };
const out = {};
"""


def run(tmp_path, script):
    return ui_node.run(tmp_path, REAL, STUBS, START + script + "\nconsole.log(JSON.stringify(out));")


def test_the_list_says_what_each_one_does_and_its_state(tmp_path):
    out = run(tmp_path, """
listing(); await open(); out.empty = words(page);
listing(files, hook, mail); await open(); out.rows = page.all((n) => n.className === 'cx-row').map(words);
answers['GET /api/automations'].paused = true; await open(); out.paused = words(page);
Object.assign(answers['GET /api/automations'], { paused: false, watching: false }); await open(); out.unwatched = words(page);
answers['GET /api/automations'] = new Error('automations.toml cannot be read'); await open(); out.damaged = words(page);
""")
    assert "Automations you add appear here" in out["empty"]
    assert "sort the scans" in out["rows"][0] and "when *.pdf changes in C:\\Scans" in out["rows"][0]
    assert "http://127.0.0.1:18765/automation/bbb222" in out["rows"][1]
    assert "No password saved" in out["rows"][2] and "No password saved" not in out["rows"][0]
    assert "paused" in out["paused"].lower() and "Scheduled" in out["paused"]
    assert "Nothing is watching" in out["unwatched"] and "Nothing is watching" not in out["paused"]
    assert "cannot be read" in out["damaged"]


def test_turning_off_and_deleting(tmp_path):
    out = run(tmp_path, """
listing(files); await open();
const sw = page.all((n) => n.attrs.role === 'switch')[0]; out.on = sw.checked; out.name = sw.attrs['aria-label'];
sw.checked = false; await sw.emit('change'); await tick();
says.yes = false; await press(page, 'Delete'); out.refused = sent.length;
says.yes = true; await press(page, 'Delete'); await tick();
out.sent = sent; out.asked = asked[0];
""")
    assert out["on"] is True and "sort the scans" in out["name"]
    assert out["refused"] == 1
    assert out["sent"] == [["POST", "/api/automations/aaa111/enabled", {"on": False}], ["DELETE", "/api/automations/aaa111", None]]
    assert "sort the scans" in out["asked"]


def test_a_files_automation_is_added_with_only_its_own_fields(tmp_path):
    out = run(tmp_path, """
listing(); await open(); await press(page, 'Add automation'); await tick();
out.form = words(page); out.modes = named(page, 'Mode').options.map((o) => o[0]); out.hidden = named(page, 'Password').parentNode.isConnected && !words(page).includes('Password');
await press(page, 'Add'); out.noGoal = [sent.length, words(page)];
fill('What should happen', ' sort the scans '); fill('Folder to watch', 'C:\\\\Scans'); fill('File names', '*.pdf');
answers['POST /api/automations'] = { id: 'aaa111' };
await press(page, 'Add'); await tick();
out.sent = sent; out.closed = !named(page, 'What should happen');
""")
    assert out["modes"] == ["plan", "ask", "edits"]                 # never goal mode
    assert "Nobody is there to say yes" in out["form"]
    assert out["noGoal"][0] == 0 and "Write what should happen" in out["noGoal"][1]
    assert out["sent"] == [["POST", "/api/automations", {"trigger": "files", "goal": "sort the scans", "mode": "ask", "workdir": "",
                                                         "watch": "C:\\Scans", "pattern": "*.pdf"}]]
    assert out["closed"] and out["hidden"]


def test_a_webhook_token_is_shown_until_done_and_not_again(tmp_path):
    out = run(tmp_path, """
listing(); await open(); await press(page, 'Add automation'); await tick(); await press(page, 'Webhook');
fill('What should happen', 'file the order'); fill('Port', '18765');
answers['POST /api/automations'] = { id: 'bbb222', token: 'T0KEN-once' }; listing(hook);
await press(page, 'Add'); await tick();
out.sent = sent; out.shown = words(page);
await press(page, 'Done'); await tick(); out.after = words(page);
await open(); out.again = words(page);
await press(page, 'Edit'); await tick(); out.edit = words(page);
""")
    assert out["sent"] == [["POST", "/api/automations", {"trigger": "webhook", "goal": "file the order", "mode": "ask", "workdir": "", "port": 18765}]]
    assert "Authorization: Bearer T0KEN-once" in out["shown"] and "only now" in out["shown"]
    assert "/automation/bbb222" in out["shown"]
    assert all("T0KEN" not in out[k] for k in ("after", "again", "edit"))


def test_leaving_the_page_forgets_the_token(tmp_path):
    out = run(tmp_path, """
listing(); await open(); await press(page, 'Add automation'); await tick(); await press(page, 'Webhook');
fill('What should happen', 'x'); fill('Port', '18765'); answers['POST /api/automations'] = { id: 'bbb222', token: 'T0KEN-once' };
await press(page, 'Add'); await tick(); await open(); out.again = words(page);
""")
    assert "T0KEN" not in out["again"]


def test_a_mail_password_goes_by_itself_and_leaves_the_page(tmp_path):
    out = run(tmp_path, """
listing(); await open(); await press(page, 'Add automation'); await tick(); await press(page, 'Mail');
out.type = named(page, 'Password').attrs.type;
fill('What should happen', 'file the bill'); fill('Mail server', 'imap.example.com'); fill('User name', 'me'); fill('Password', 'hunter2'); fill('From', '*@example.com');
answers['POST /api/automations'] = { id: 'ccc333' }; answers['PUT /api/automations/ccc333'] = { ...mail };
answers['PUT /api/automations/ccc333/password'] = new Error('Not saved: Windows asked less than 60 seconds ago.');
await press(page, 'Add'); await tick();
out.sent = [...sent]; out.kept = ['Password', 'Mail server', 'What should happen', 'From'].map((l) => named(page, l).value); out.words = words(page); out.kinds = page.all((n) => n.attrs.role === 'radio').length;
sent.length = 0; answers['PUT /api/automations/ccc333/password'] = { ...mail, password_saved: true };
await press(page, 'Save'); await tick(); out.again = sent.map((s) => s.slice(0, 2)); out.closed = !named(page, 'Password');
""")
    assert out["type"] == "password"
    assert out["sent"][0] == ["POST", "/api/automations", {"trigger": "mail", "goal": "file the bill", "mode": "ask", "workdir": "",
                                                           "imap_host": "imap.example.com", "imap_port": 993, "imap_user": "me",
                                                           "folder": "INBOX", "from": "*@example.com", "subject": ""}]
    assert out["sent"][1] == ["PUT", "/api/automations/ccc333/password", {"password": "hunter2", "imap_host": "imap.example.com",
                                                                          "imap_port": 993, "imap_user": "me"}]
    # A refused password (one prompt a minute) keeps the form as typed; the automation itself is there now.
    assert out["kept"] == ["hunter2", "imap.example.com", "file the bill", "*@example.com"] and "less than 60 seconds" in out["words"]
    assert out["kinds"] == 0 and out["again"] == [["PUT", "/api/automations/ccc333"], ["PUT", "/api/automations/ccc333/password"]]
    assert out["closed"]


def test_a_store_that_cannot_be_read_is_not_called_empty(tmp_path):
    out = run(tmp_path, """
listing({ ...mail, password_saved: null, problem: 'automations.dat cannot be read now.' }); await open(); out.words = words(page);
""")
    assert "cannot be read now" in out["words"] and "No password saved" not in out["words"]


def test_an_edit_keeps_the_trigger_and_never_shows_the_password(tmp_path):
    out = run(tmp_path, """
listing({ ...mail, password_saved: true }); await open(); await press(page, 'Edit'); await tick();
out.form = words(page); out.box = [named(page, 'Password').value, named(page, 'Password').attrs.placeholder]; out.kinds = page.all((n) => n.attrs.role === 'radio').length;
fill('Subject has', 'invoice'); await press(page, 'Save'); await tick();
out.sent = sent;
listing(files); await open(); await press(page, 'Edit'); await tick(); out.folder = named(page, 'Working folder').value;
""")
    assert out["box"] == ["", "Saved"] and out["kinds"] == 0
    assert "asked for again" in out["form"]                         # what changing the server does
    assert [s[:2] for s in out["sent"]] == [["PUT", "/api/automations/ccc333"]]   # no password typed: none sent
    assert out["sent"][0][2]["subject"] == "invoice" and "trigger" not in out["sent"][0][2]
    assert out["folder"] == ""                                      # the watched folder itself: it moves with it


def test_a_refused_save_keeps_what_was_typed(tmp_path):
    out = run(tmp_path, """
listing(); await open(); await press(page, 'Add automation'); await tick();
fill('What should happen', 'sort'); fill('Folder to watch', 'C:\\\\No'); answers['POST /api/automations'] = new Error('The folder to watch is not there: C:\\\\No.');
await press(page, 'Add'); await tick(); out.words = words(page); out.goal = named(page, 'What should happen').value;
""")
    assert "not there" in out["words"] and out["goal"] == "sort"


def test_settings_has_the_place():
    js = (ui_node.UI / "views" / "settings.js").read_text(encoding="utf-8")
    sections = re.search(r"const SECTIONS = \[(.*?)\];", js, re.S).group(1)
    assert "['automations', 'Automations', " in sections
    table = re.search(r"\(\{ (models, permissions.*?) \}\)\[state\.section\]", js).group(1)
    assert re.search(r"\bautomations\b", table)
