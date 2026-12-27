"""The switches for the programs a person installs apart, control and watch-mon, in Settings › Workspace
(internal notes, internal notes): what is written, what is shown, and that only the person turns one on."""
import socket

import pytest

from cuse import config, control_program, monitor
from cuse.app import answer_guard, store
from cuse.config import Config
from tests.harness import ui_node

from .test_app_server import _load, make  # noqa: F401 (a fixture)

INSTALLED = control_program.installed         # the real one: the tests of cuse see no control (conftest.py)
HOME = '# mine\nmode = "ask"   # careful\n\n[mcp.other]\ncommand = "x"\n'


@pytest.fixture
def home(tmp_path):
    def write(text=HOME):
        (tmp_path / "cuse.toml").write_text(text, encoding="utf-8")
        return lambda body: store.save_settings(body, _load(tmp_path))
    return write


def shown(tmp_path):
    s = store.settings(_load(tmp_path))
    return s["control"], s["monitor"]


def access(tmp_path):
    return _load(tmp_path).mcp["monitor"]["args"][-1]


@pytest.fixture
def ports(monkeypatch):
    """Both programs' ports, on sockets of this test: `listen(name)` makes one answer. The real programs are never looked at."""
    from cuse import control_client
    socks = {"monitor": socket.socket(), "control": socket.socket()}
    for s in socks.values():
        s.bind(("127.0.0.1", 0))
    monkeypatch.setattr(monitor, "PORT", socks["monitor"].getsockname()[1])
    monkeypatch.setattr(control_client, "PORT", socks["control"].getsockname()[1])
    yield lambda name: socks[name].listen()
    for s in socks.values():
        s.close()


# ---- what is written

def test_both_are_off_until_turned_on(home, tmp_path):
    home()
    assert shown(tmp_path) == ({"use": "off"}, {"use": "off", "access": "activity"})


def test_control_is_on_once_installed_and_a_no_stays(home, tmp_path, monkeypatch):
    save = home()
    monkeypatch.setattr(control_program, "installed", lambda: True)
    assert shown(tmp_path)[0] == {"use": "on"}
    save({"control": {"use": "off"}})
    assert shown(tmp_path)[0] == {"use": "off"}


def test_control_cannot_be_turned_on_when_not_installed(home, tmp_path):
    save = home()
    with pytest.raises(ValueError, match="not installed"):
        save({"control": {"use": "on"}})
    assert (tmp_path / "cuse.toml").read_text(encoding="utf-8") == HOME


def test_turning_them_on_writes_the_home_file_and_keeps_the_rest(home, tmp_path, monkeypatch):
    monkeypatch.setattr(control_program, "installed", lambda: True)
    save = home()
    save({"monitor": {"use": "on"}})
    save({"control": {"use": "on"}})
    text = (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    assert text.startswith(HOME.rstrip("\n"))
    assert shown(tmp_path) == ({"use": "on"}, {"use": "on", "access": "activity"})
    assert access(tmp_path) == "activity" and _load(tmp_path).desktop.get("reads") == control_program.chosen({"use": "on"}).get("reads")
    save({"monitor": {"use": "off"}, "control": {"use": "off"}})
    assert set(_load(tmp_path).mcp) == {"other"} and shown(tmp_path)[0] == {"use": "off"}


def test_full_is_only_ever_the_persons_own_choice(home, tmp_path):
    save = home('[monitor]\nuse = "off"\naccess = "full"   # once\n')
    save({"monitor": {"use": "on"}})
    assert access(tmp_path) == "activity"                           # a level left in the file is not a choice made now
    save({"monitor": {"access": "full"}})
    assert access(tmp_path) == "full"
    save({"monitor": {"use": "on"}})
    assert access(tmp_path) == "full"                               # it was on: nothing is turned on, nothing changes
    save({"monitor": {"access": "metrics"}})
    save({"monitor": {"use": "off"}})
    save({"monitor": {"use": "on"}})
    assert access(tmp_path) == "metrics"                            # less than usual stays


def test_a_misspelled_level_is_shown_as_what_a_run_gets(home, tmp_path):
    home('[monitor]\nuse = "on"\naccess = "ful"\n')
    assert shown(tmp_path)[1] == {"use": "on", "access": "metrics"} and access(tmp_path) == "metrics"


@pytest.mark.parametrize("body", [
    {"monitor": {"use": "yes"}}, {"monitor": {"use": True}}, {"monitor": {"access": "all"}}, {"monitor": {"program": "evil.exe"}},
    {"monitor": "on"}, {"monitor": {}}, {"control": {"use": "auto"}}, {"control": {"port": 1}}, {"control": None}, {"control": {}}])
def test_anything_else_is_refused_and_nothing_is_written(home, tmp_path, body):
    save = home()
    with pytest.raises(ValueError, match="control|monitor"):
        save({"memory": False, **body})
    assert (tmp_path / "cuse.toml").read_text(encoding="utf-8") == HOME


def test_a_project_file_turns_neither_on():
    cfg = Config()
    config.narrow(cfg, {"monitor": {"use": "on", "access": "full"}, "control": {"use": "on"}})
    assert store.settings(cfg)["monitor"]["use"] == store.settings(cfg)["control"]["use"] == "off"
    assert {"monitor", "control"} <= set(cfg.ignored)


# ---- only the person

class Own:
    @staticmethod
    def busy():
        return False

    @staticmethod
    def is_own(hwnd, panel=True):
        return hwnd == 7


@pytest.mark.parametrize("body", [{"monitor": {"use": "on"}}, {"monitor": {"access": "full"}}, {"monitor": {"use": "off", "access": "full"}},
                                  {"control": {"use": "on"}}, {"monitor": "on"}, {"memory": True, "monitor": {"use": "on"}}])
def test_a_program_cannot_turn_one_on_in_the_window(body):
    guard = answer_guard.AnswerGuard(own=Own, last_input=lambda: None)
    guard.watching = True
    ask = lambda press: guard.refuse_request("PUT", "/api/settings", body, press)       # noqa: E731
    assert ask("")                                          # UI Automation's Invoke or Toggle: no press
    guard.record(True, 7, "mouse")
    assert ask("mouse:10")                                  # a click a program sent
    guard.record(False, 7, "mouse")
    assert ask("mouse:10") == ""                            # the person's


@pytest.mark.parametrize("body", [{"monitor": {"use": "off"}}, {"control": {"use": "off"}}, {"memory": True}, {"ui": {"layout": None}}, {}, None, []])
def test_turning_off_and_the_other_settings_need_no_press(body):
    assert not answer_guard.needs_press("PUT", "/api/settings", body)


# ---- the true state

def test_what_is_installed_and_open_is_said(make, tmp_path, monkeypatch, home, ports):  # noqa: F811
    c = make()
    c.app.runs.config = lambda: _load(tmp_path)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(control_program, "installed", INSTALLED)
    look = lambda: c.call("GET", "/api/settings?programs=1")[1]["programs"]             # noqa: E731
    home()
    assert "programs" not in c.call("GET", "/api/settings")[1]                          # the look at the ports only when asked for
    assert look() == {"monitor": {"installed": False, "open": False, "own": False},
                      "control": {"installed": False, "open": False, "carried": False, "own": False}}
    for exe in ("pf/Monitor/mcp/Monitor.Mcp.exe", "local/Control/bin/controld.exe"):
        (tmp_path / exe).parent.mkdir(parents=True)
        (tmp_path / exe).write_bytes(b"")
    got = look()
    assert got["monitor"]["installed"] and got["control"]["installed"] and not got["monitor"]["open"] and not got["control"]["open"]
    ports("monitor")
    ports("control")
    got = look()
    assert got["monitor"]["open"] and got["control"]["open"]


def test_a_program_in_another_place_counts_as_installed(tmp_path, home, ports):
    (tmp_path / "Mine.exe").write_bytes(b"")
    home(f"[monitor]\nuse = \"off\"\nprogram = '{tmp_path / 'Mine.exe'}'\n")
    assert monitor.state(_load(tmp_path))["installed"]


@pytest.mark.parametrize("use", ["on", "off"])
def test_the_persons_own_entry_is_said(tmp_path, home, ports, use):
    home(f'[monitor]\nuse = "{use}"\n[mcp.monitor]\ncommand = "mine"\n')
    assert monitor.state(_load(tmp_path))["own"]
    home(f'[monitor]\nuse = "{use}"\n')
    assert not monitor.state(_load(tmp_path))["own"]


@pytest.mark.skipif(not control_program.chosen({"use": "on"}), reason="control is a Windows program")
def test_what_desktop_says_itself_is_said(tmp_path, home, ports):
    home('[control]\nuse = "on"\n[desktop]\nreads = "python"\n')
    assert control_program.state(_load(tmp_path))["own"]
    home('[control]\nuse = "on"\n')
    assert not control_program.state(_load(tmp_path))["own"]


def test_the_list_of_servers_knows_which_one_the_switch_adds(make, tmp_path, home):  # noqa: F811
    c = make()
    c.app.runs.config = lambda: _load(tmp_path)
    rows = lambda: {r["name"]: r for r in c.call("GET", "/api/mcp")[1]["servers"]}      # noqa: E731
    home(HOME + '[monitor]\nuse = "on"\n')
    got = rows()
    assert got["monitor"]["switch"] is True and got["monitor"]["configured"] is False and got["other"]["configured"] is True
    home('[monitor]\nuse = "on"\n[mcp.monitor]\ncommand = "mine"\n')
    assert rows()["monitor"]["switch"] is False and rows()["monitor"]["configured"] is True


# ---- the page

REAL = ["views/programs.js", "dom.js", "ui/segmented.js"]
STUBS = {
    "icons.js": "export const icon = () => document.createElement('svg');",
    "api.js": """export const sent = []; export const answers = {}; export const asked = [];
export const get = async (p) => { asked.push(p); const a = answers.get; if (a instanceof Error) throw a; return structuredClone(a); };
export const put = async (p, b) => { sent.push([p, b]); if (answers.put instanceof Error) throw answers.put; return {}; };""",
    "app.js": """export const toasts = []; export const toast = (t, kind) => { toasts.push([t, kind || '']); };
export const did = { refresh: 0 }; export const refreshInfo = async () => { did.refresh++; };""",
}
START = """
import { sent, answers, asked } from './api.js'; import { toasts, did } from './app.js';
import { programSections } from './views/programs.js';
const page = document.createElement('div'); document.body.append(page);
const none = { monitor: { installed: false, open: false, own: false }, control: { installed: false, open: false, carried: false, own: false } };
const open = async (cfg = {}, programs = none, locks = {}) => { answers.get = programs instanceof Error ? programs : { programs }; page.replaceChildren(programSections(cfg, locks)); await tick(); };
const sw = (i) => page.all((n) => n.attrs.role === 'switch')[i];
const flip = async (i, to) => { const s = sw(i); s.checked = to; await s.emit('change'); await tick(); };
const on = { control: { use: 'on' }, monitor: { use: 'on', access: 'activity' } };
const out = {};
"""


def page(tmp_path, script):
    return ui_node.run(tmp_path, REAL, STUBS, START + script + "\nconsole.log(JSON.stringify(out));")


needs_node = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")


@needs_node
def test_the_page_says_where_the_answers_go_before_it_is_on(tmp_path):
    out = page(tmp_path, """
await open(); out.off = words(page); out.checked = [sw(0).checked, sw(1).checked]; out.locked = [sw(0).disabled, sw(1).disabled];
out.choice = page.all((n) => n.attrs.role === 'radio').length;
out.amberOff = page.all((n) => n.className.includes('warn-text')).length;
await flip(1, true); out.sent = sent; out.refresh = did.refresh;
await open(on); out.amberOn = page.all((n) => n.className.includes('warn-text')).length;
""")
    assert out["checked"] == [False, False] and out["locked"] == [True, False]          # control: nothing to turn on
    assert "goes to the model’s provider" in out["off"] and "next message" in out["off"]
    assert "control is not installed" in out["off"] and "watch-mon is not installed" in out["off"]
    assert out["choice"] == 0 and (out["amberOff"], out["amberOn"]) == (0, 1)             # amber only when the person must act
    assert out["sent"] == [["/api/settings", {"monitor": {"use": "on"}}]]
    assert out["refresh"] == 1


@needs_node
def test_the_control_switch_follows_what_is_installed(tmp_path):
    out = page(tmp_path, """
const there = { ...none, control: { ...none.control, installed: true, open: true } };
const at = () => [sw(0).checked, sw(0).disabled];
await open(on, there); out.there = at(); await flip(0, false); out.sent = sent;
await open({ control: { use: 'off' } }, there); out.off = at();
await open(on); out.gone = at(); out.words = words(page);
await open(on, { ...none, control: { ...none.control, own: true } }); out.ownGone = words(page);
""")
    assert (out["there"], out["off"], out["gone"]) == ([True, False], [False, False], [False, True])
    assert out["sent"] == [["/api/settings", {"control": {"use": "off"}}]]
    assert "control is not installed" in out["words"] and "control is not installed" in out["ownGone"]


@needs_node
def test_the_page_says_what_each_level_reads(tmp_path):
    out = page(tmp_path, """
await open(on); out.on = words(page); out.levels = page.all((n) => n.attrs.role === 'radio').map((n) => [words(n), n.attrs['aria-checked']]);
await press(page, 'Full'); await tick(); out.sent = sent;
""")
    assert out["levels"] == [["Metrics", "false"], ["Activity", "true"], ["Full", "false"]]
    assert "window titles, pages, messages and commands" in out["on"]
    assert "Metrics: which programs you used and when" in out["on"]          # watch-mon answers get_timeline there too
    assert out["sent"] == [["/api/settings", {"monitor": {"access": "full"}}]]


@needs_node
def test_the_page_says_the_true_state(tmp_path):
    out = page(tmp_path, """
const at = (m, c) => ({ monitor: { ...none.monitor, ...m }, control: { ...none.control, ...c } });
await open(on, at({ installed: true }, { installed: true })); out.closed = words(page);
await open(on, at({ installed: true, open: true }, { installed: true, open: true })); out.open = words(page);
await open(on, at({ own: true }, { installed: true, open: true, own: true })); out.own = words(page); out.ownLevels = page.all((n) => n.attrs.role === 'radio').length;
await open(on, at({}, { installed: true, carried: true })); out.carried = words(page);
await open({ ...on, toolsets: ['core'] }, at({ installed: true, open: true }, {})); out.noset = words(page);
await open(on, none, { mcp_servers_allowed: ['notes'] }); out.org = words(page); out.orgSwitch = [sw(1).disabled, sw(1).checked];
await open(on, new Error('no answer')); out.unknown = words(page);
""")
    assert "control is installed but not open" in out["closed"] and "watch-mon is installed but not open" in out["closed"]
    assert "control is open" in out["open"] and "watch-mon is open" in out["open"]
    assert "[mcp.monitor]" in out["own"] and "[desktop]" in out["own"] and "watch-mon is not installed" not in out["own"] and out["ownLevels"] == 0
    assert "came with cuse" in out["carried"]
    assert "tool set mcp is off" in out["noset"]
    assert "Set by your organization" in out["org"] and out["orgSwitch"] == [True, False]
    assert "could not be checked" in out["unknown"]


@needs_node
def test_a_refused_change_puts_the_switch_back(tmp_path):
    out = page(tmp_path, """
answers.put = new Error('cuse did not see you press this button. Press it again.');
await open(); await flip(1, true); out.now = sw(1).checked;
await open(on); await press(page, 'Full'); await tick(); out.level = page.all((n) => n.attrs['aria-checked'] === 'true').map(words);
out.toasts = toasts;
""")
    assert out["now"] is False and out["level"] == ["Activity"]
    assert [t[1] for t in out["toasts"]] == ["error", "error"]
