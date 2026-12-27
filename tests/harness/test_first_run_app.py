"""The app's first run, for someone with any of the four providers' keys or with Ollama (audit, 25 Dec 2026).
The key is checked before it is saved, the roles follow the choice, and the sheet says what leaves the PC.
No network, no key service, no real home."""
import pytest

from cuse import config as config_module, keybroker, llm
from cuse.app import server, store
from cuse.tui import firstrun
from tests.harness.ui_node import NODE, run as node

KEY = "sk-test-0123456789abcdef"
ROLES = ("driver", "strong", "helper", "checker")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@pytest.fixture
def app(tmp_path, monkeypatch):
    """A new home as ensure_home writes it, with no key anywhere and no Ollama answering."""
    home = store.ensure_home(tmp_path / "home")
    monkeypatch.setattr(store, "home", lambda: home)
    monkeypatch.setattr(keybroker, "installed", lambda: False)
    monkeypatch.setattr(server, "_ollama_answers", lambda p: False)
    keys = {}
    monkeypatch.setattr(store, "set_key", lambda name, key, root=None, url=None: keys.__setitem__(name, key))
    monkeypatch.setattr(store, "provider_has_key", lambda name, settings, root=None: name in keys)
    monkeypatch.setattr(server, "_first", {"at": -1e9, "value": None, "key": None})

    class App:
        def config(self):
            cfg = config_module._load_home(home / "cuse.toml")
            cfg.root = home
            return cfg
    a = App()
    a.home, a.keys = home, keys
    return a


def answers(monkeypatch, status):
    seen = []
    monkeypatch.setattr(firstrun, "check_key",
                        lambda p, key, url=None: (seen.append((p, key)), firstrun.Check(status))[1])
    return seen


def written(app):
    return (app.home / "cuse.toml").read_text(encoding="utf-8")


def write(app, table, key, value):
    (app.home / "cuse.toml").write_text(store.set_value(written(app), table, key, value), encoding="utf-8")


# ---- a hosted model ------------------------------------------------------------------------------

def test_the_choices_are_the_four_providers_with_where_to_get_a_key(app):
    got = server.first_choices()
    assert [c["name"] for c in got] == ["deepseek", "openai", "openrouter", "anthropic"]
    assert all(c["label"] and c["url"].startswith("https://") and c["model"] and c["credit"] for c in got)


@pytest.mark.parametrize("provider", firstrun.CHOICE)
def test_a_good_key_is_saved_and_every_role_can_run(app, monkeypatch, provider):
    seen = answers(monkeypatch, "ok")
    got = server.put_key(app, provider=provider, body={"key": f"  {KEY}\n", "setup": True})
    assert got["has_key"] and seen == [(provider, KEY)] and app.keys == {provider: KEY}
    cfg = app.config()
    assert provider in cfg.providers
    for role in ROLES:
        assert any(m.startswith(provider + ":") for m in cfg.models[role]), role


def test_a_wrong_key_is_not_saved_and_changes_nothing(app, monkeypatch):
    before = written(app)
    answers(monkeypatch, "wrong")
    with pytest.raises(server.ApiError) as e:
        server.put_key(app, provider="openai", body={"key": KEY, "setup": True})
    assert "OpenAI did not accept" in str(e.value) and KEY not in str(e.value)
    assert app.keys == {} and written(app) == before


def test_a_key_that_could_not_be_checked_is_not_saved(app, monkeypatch):
    answers(monkeypatch, "network")
    with pytest.raises(server.ApiError) as e:
        server.put_key(app, provider="openai", body={"key": KEY, "setup": True})
    assert "Could not reach OpenAI" in str(e.value) and app.keys == {}


def test_a_real_key_without_credit_is_saved_and_says_where_to_add_it(app, monkeypatch):
    answers(monkeypatch, "quota")
    got = server.put_key(app, provider="openai", body={"key": KEY, "setup": True})
    assert app.keys == {"openai": KEY} and "platform.openai.com" in got["note"]


def test_the_key_is_not_sent_to_an_address_a_changed_file_names(app, monkeypatch):
    write(app, "providers.deepseek", "url", "https://elsewhere.test")
    seen = answers(monkeypatch, "ok")
    with pytest.raises(server.ApiError) as e:
        server.put_key(app, provider="deepseek", body={"key": KEY, "setup": True})
    assert "elsewhere.test" in str(e.value) and seen == [] and app.keys == {}


def test_settings_saves_a_key_as_before(app, monkeypatch):
    """Without `setup` nothing is checked and no role moves: Settings > Models and keys is unchanged."""
    seen = answers(monkeypatch, "wrong")
    before = written(app)
    assert server.put_key(app, provider="deepseek", body={"key": KEY})["has_key"]
    assert seen == [] and written(app) == before


# ---- a local model -------------------------------------------------------------------------------

def tags(monkeypatch, names):
    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"models": [{"name": n} for n in names]}
    monkeypatch.setattr(llm._HTTP, "get", lambda url, **kw: R())


def test_testing_ollama_before_a_role_uses_it_lists_its_models(app, monkeypatch):
    tags(monkeypatch, ["qwen3:8b", "llama3.2:3b"])
    got = server.provider_test(app.config(), "ollama")
    assert got["ok"] and got["models"] == ["qwen3:8b", "llama3.2:3b"]


def test_ollama_without_a_model_says_how_to_get_one(app, monkeypatch):
    tags(monkeypatch, [])
    got = server.provider_test(app.config(), "ollama")
    assert not got["ok"] and "ollama pull" in got["detail"]


def test_ollama_that_does_not_answer_says_so(app, monkeypatch):
    def down(url, **kw):
        raise OSError("refused")
    monkeypatch.setattr(llm._HTTP, "get", down)
    got = server.provider_test(app.config(), "ollama")
    assert not got["ok"] and "Ollama did not answer" in got["detail"]


# ---- when the sheet comes ------------------------------------------------------------------------

def test_a_running_ollama_does_not_hide_the_sheet_while_the_main_model_has_no_key(app, monkeypatch):
    monkeypatch.setattr(server, "_ollama_answers", lambda p: True)
    assert server.first_run(app.config())


def test_a_checkers_key_alone_does_not_hide_the_sheet(app):
    app.keys["jev"] = KEY
    assert server.first_run(app.config())


def test_a_key_for_the_main_model_ends_first_run(app):
    app.keys["deepseek"] = KEY
    assert not server.first_run(app.config())


def test_a_person_whose_main_model_is_local_is_not_asked_again_while_ollama_is_closed(app):
    write(app, "models.driver", "chain", ["ollama:qwen3:8b"])
    assert not server.first_run(app.config())


# ---- the sheet -----------------------------------------------------------------------------------

STUBS = {
    "store.js": """export const state = { info: {
      first_choices: [
        { name: 'deepseek', label: 'DeepSeek', url: 'https://api.deepseek.com', model: 'deepseek-flash', credit: 'platform.deepseek.com' },
        { name: 'openai', label: 'OpenAI', url: 'https://api.openai.com/v1', model: 'gpt-4.1', credit: 'platform.openai.com' }],
      providers: [{ name: 'jev', kind: 'jev', url: 'https://x.test', needs_key: true, has_key: false },
        { name: 'deepseek', kind: 'openai', url: 'https://api.deepseek.com', needs_key: true, has_key: false },
        { name: 'ollama', kind: 'ollama', url: 'http://localhost:11434', needs_key: false, has_key: false }] } };""",
    "api.js": """export const calls = []; export const fail = {};
      const go = (how) => async (path, body) => {
        calls.push([how, path, body ?? null]);
        if (fail[path]) throw new Error(fail[path]);
        if (path.endsWith('/ollama/test')) return { ok: true, detail: 'ollama answered.', models: ['qwen3:8b', 'llama3.2:3b'], seconds: 0 };
        return path.endsWith('/test') ? { ok: true, detail: 'answered.', seconds: 0 } : {};
      };
      export const get = go('GET'), post = go('POST'), put = go('PUT'), enc = encodeURIComponent;""",
    "app.js": "export const toast = () => {}; export const refreshInfo = () => {};",
    "ui/select.js": """export function createSelect(label, options, value) {
      const n = document.createElement('div');
      n.setAttribute('aria-label', label); n.options = options; n.value = value;
      n.choose = (v) => { n.value = v; n.emit('change'); };
      return n; }""",
    "icons.js": "export const icon = () => document.createElement('i');",
    "ui/drawer.js": "export const openDrawer = () => {};",
}
START = """
const { openFirstRun } = await import('./views/sheets.js');
const { calls, fail } = await import('./api.js');
document.getElementById = (id) => document.body.all((n) => n.attrs.id === id)[0];
for (const id of ['app', 'layer']) {
  const d = document.createElement('div'); d.setAttribute('id', id); d.removeAttribute = () => {}; document.body.append(d);
}
openFirstRun();
const all = document.body;
const say = (x) => console.log(JSON.stringify(x));
"""


def sheet(tmp_path, script):
    return node(tmp_path, ["views/sheets.js", "dom.js", "ui/segmented.js"], STUBS, START + script)


@needs_node
def test_the_sheet_offers_only_models_that_can_run_a_task(tmp_path):
    got = sheet(tmp_path, "const p = named(all, 'Provider'); say({ names: p.options.map((o) => o[1]), first: p.value });")
    assert got == {"names": ["DeepSeek", "OpenAI"], "first": "deepseek"}


@needs_node
def test_the_sheet_says_what_leaves_the_pc_and_to_whom(tmp_path):
    got = sheet(tmp_path, """const a = words(all);
      named(all, 'Provider').choose('openai'); await tick();
      say({ a, b: words(all) });""")
    for text, who in ((got["a"], "DeepSeek"), (got["b"], "OpenAI")):
        assert "pages" in text and "files" in text and "screen" in text and f"sent to {who}" in text


@needs_node
def test_a_key_goes_once_with_setup_and_the_app_can_start(tmp_path):
    got = sheet(tmp_path, """named(all, 'Provider').choose('openai'); await tick();
      named(all, 'API key').value = ' sk-1 ';
      await press(all, 'Save and test'); await tick();
      say({ calls, text: words(all) });""")
    assert got["calls"][0] == ["PUT", "/api/keys/openai", {"key": "sk-1", "setup": True}]
    assert "Start using the app" in got["text"]


@needs_node
def test_a_refused_key_says_why_and_does_not_open_the_app(tmp_path):
    got = sheet(tmp_path, """fail['/api/keys/deepseek'] = 'DeepSeek did not accept that key.';
      named(all, 'API key').value = 'sk-1';
      await press(all, 'Save and test'); await tick();
      say(words(all));""")
    assert "DeepSeek did not accept that key." in got and "Start using the app" not in got


@needs_node
def test_a_local_model_is_picked_from_what_ollama_has_and_runs_every_role(tmp_path):
    got = sheet(tmp_path, """await press(all, 'A local model (Ollama)'); await tick();
      await press(all, 'Find models'); await tick();
      const pick = named(all, 'Model'), names = pick.options.map((o) => o[0]);
      pick.choose('llama3.2:3b'); await tick();
      const before = words(all).includes('Start using the app');
      await press(all, 'Use this model'); await tick();
      say({ names, before, last: calls.filter((c) => c[0] === 'PUT').at(-1), text: words(all) });""")
    assert got["names"] == ["qwen3:8b", "llama3.2:3b"] and got["before"] is False
    assert got["last"][1] == "/api/settings"
    assert got["last"][2]["models"] == {r: ["ollama:llama3.2:3b"] for r in ROLES}
    assert "Start using the app" in got["text"] and "stay on this PC" in got["text"]
