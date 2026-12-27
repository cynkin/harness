"""Faults the audit before the first public release found (25 Dec 2026): a failed run that said "Nothing was
changed" after a command, rules whose help taught a form the gate never reads, a new home without the
MCP and screen tools, and an approval that hid the end of a long command. Offline."""
import re
import tomllib

import pytest

from cuse import config as config_module
from cuse.app import store
from cuse.gate import Gate
from cuse.tools import registry
from tests.harness.test_gate import browser, make, policy, shell  # noqa: F401  (fixtures)
from tests.harness.ui_node import NODE, UI, run as node

LOOKS = ["", "classic/"]
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


# ---- what a failed run left behind ---------------------------------------------------------------

def tool(name, ok=True, **more):
    return {"type": "tool", "name": name, "ok": ok, "args": {}, **more}


NOTHING = "Nothing was changed."


@needs_node
@pytest.mark.parametrize("turn, says", [
    ([], NOTHING),
    ([tool("read_file", args={"path": "a"}), tool("web_search"), tool("browser_open")], NOTHING),
    ([tool("write_file", ok=False, args={"path": "a"})], NOTHING),                   # refused or failed: not written
    ([tool("write_file", args={"path": "a"})], "1 file it changed stays as it is."),
    ([tool("write_file", args={"path": "a"}), tool("move_file", args={"path": "b", "dest": "c"})],
     "2 files it changed stay as they are."),
    ([tool("shell_run", args={"command": "del x"})], "What it already did with commands, clicks or apps is not undone."),
    ([tool("shell_run", ok=False)], "What it already did with commands, clicks or apps is not undone."),    # half done
    ([tool("browser_click")], "What it already did with commands, clicks or apps is not undone."),
    ([tool("mcp__mail__send")], "What it already did with commands, clicks or apps is not undone."),        # not known: said
    ([tool("write_file", args={"path": "a"}), tool("shell_run")],
     "1 file it changed stays as it is, and what it did with commands, clicks or apps is not undone."),
])
def test_a_failed_run_says_nothing_changed_only_when_that_is_known(tmp_path, turn, says):
    import json
    got = node(tmp_path, ["ui/left.js"], {}, f"""const {{ leftBehind }} = await import('./ui/left.js');
      console.log(JSON.stringify(leftBehind({json.dumps(turn)})));""")
    assert got == says


def test_every_tool_the_page_takes_as_harmless_only_reads():
    names = re.search(r"const READS = new Set\(\(?'([^']+)'", (UI / "ui" / "left.js").read_text(encoding="utf-8")).group(1).split()
    effects = {t.name: t.effect for t in registry.all_tools()}
    looks_only = {"browser_open", "browser_scroll", "app_scroll", "screen_scroll"}
    assert len(names) > 20
    assert [n for n in names if effects.get(n, "read") != "read" and n not in looks_only] == []
    # these are "read" to the gate because each call inside them is judged by itself
    assert not {"run_code", "do_steps", "delegate", "workflow", "run_plan", "replay", "task_start"} & set(names)


@pytest.mark.parametrize("look", LOOKS)
def test_both_looks_use_the_one_sentence(look):
    source = (UI / f"{look}views/task.js").read_text(encoding="utf-8")
    assert "leftBehind(turnOf(r, end))" in source and "Nothing was changed" not in source


# ---- rules ---------------------------------------------------------------------------------------

def empty_policy(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text(store.DEFAULT_POLICY, encoding="utf-8")
    return path


@pytest.mark.parametrize("rule", ["site: *.bank.*", "shell: Remove-Item *", "Remove-Item *", "shell_run(rm *", "purchse", "shel_run(rm *)"])
def test_a_rule_the_gate_would_never_match_is_refused_with_the_way_to_write_it(tmp_path, rule):
    path = empty_policy(tmp_path)
    with pytest.raises(ValueError) as e:
        store.save_policy(path, {"deny": [rule]})
    assert rule in str(e.value) and "shell_run(" in str(e.value)
    assert path.read_text(encoding="utf-8") == store.DEFAULT_POLICY


@pytest.mark.parametrize("rule", ["purchase", "browser_*", "shell_run(Remove-Item *)", "write_file(E:\\notes\\*)", "web_fetch",
                                  "mcp__github__*", "mcp__github__delete_repo", "*(*secret*)", "from_content", "goal_card"])
def test_rules_the_gate_reads_are_saved(tmp_path, rule):
    path = empty_policy(tmp_path)
    store.save_policy(path, {"deny": [rule]})
    assert store.policy(path)["deny"] == [rule]


def test_a_tool_that_could_not_load_here_may_still_be_named(tmp_path, monkeypatch):
    path = empty_policy(tmp_path)
    monkeypatch.setattr(registry, "failed", {"cuse.tools.app": "ImportError: no uiautomation"})
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if k != "app_click"})
    store.save_policy(path, {"deny": ["app_click"]})
    with pytest.raises(ValueError):
        store.save_policy(path, {"deny": ["site: *.bank.*"]})


def test_an_old_rule_that_matches_nothing_does_not_stop_a_new_one(tmp_path):
    """0.2.2 saved them: the person can still save the others, and take the old one out."""
    path = empty_policy(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("deny = []", 'deny = ["site: *.bank.*"]'), encoding="utf-8")
    store.save_policy(path, {"deny": ["site: *.bank.*", "purchase"]})
    assert store.policy(path)["deny"] == ["site: *.bank.*", "purchase"]


@pytest.mark.parametrize("look", LOOKS)
def test_the_examples_in_settings_stop_what_they_say(make, look, tmp_path):  # noqa: F811
    source = (UI / f"{look}views/settings.js").read_text(encoding="utf-8")
    text = re.search(r"section\('Rules', h\('p', \{[^}]*\}, '([^']+)'", source).group(1)
    examples = re.findall(r"“([^”]+)”", text)
    assert len(examples) == 3 and "purchase" in examples
    store.save_policy(empty_policy(tmp_path / "x") if (tmp_path / "x").mkdir() is None else None, {"deny": examples})
    gate, ctx = make(mode="goal", rules={"deny": examples})
    assert isinstance(gate, Gate)
    assert gate.check(shell(), {"command": "Remove-Item a.txt"}, ctx).verdict == "deny"
    assert gate.check(browser("browser_click", url="https://www.mybank.com/pay"), {"id": 1}, ctx).verdict == "deny"
    assert gate.check(shell(), {"command": "Get-ChildItem"}, ctx).verdict == "allow"


# ---- a new home ----------------------------------------------------------------------------------

def test_a_new_home_has_every_tool_set_that_is_on_by_default(tmp_path):
    home = store.ensure_home(tmp_path / "home")
    assert config_module._load_home(home / "cuse.toml").toolsets == config_module.DEFAULT_TOOLSETS


def test_a_home_that_names_its_tool_sets_keeps_them(tmp_path):
    home = store.ensure_home(tmp_path / "home")
    path = home / "cuse.toml"
    path.write_text(store.set_value(path.read_text(encoding="utf-8"), "", "toolsets", ["core", "files"]), encoding="utf-8")
    store.ensure_home(home)
    assert tomllib.loads(path.read_text(encoding="utf-8"))["toolsets"] == ["core", "files"]


def test_settings_has_a_name_for_every_tool_set():
    source = (UI / "views" / "settings.js").read_text(encoding="utf-8")
    named = set(re.findall(r"(\w+): \[?'", re.search(r"export const TOOLSETS = \{(.*?)\n?\}", source, re.S).group(1)))
    assert named == set(config_module.KNOWN_TOOLSETS)


# ---- a long command in an approval ---------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("box, says", [
    ({"scrollHeight": 60, "clientHeight": 60, "scrollTop": 0}, ""),
    ({"scrollHeight": 61, "clientHeight": 60, "scrollTop": 0}, ""),                       # a rounding pixel is no line
    ({"scrollHeight": 340, "clientHeight": 200, "scrollTop": 0}, "7 more lines below. Read to the end before you answer."),
    ({"scrollHeight": 220, "clientHeight": 200, "scrollTop": 0}, "1 more line below. Read to the end before you answer."),
    ({"scrollHeight": 340, "clientHeight": 200, "scrollTop": 140}, ""),                    # read to the end
])
def test_the_card_says_how_much_of_the_command_is_out_of_sight(tmp_path, box, says):
    import json
    got = node(tmp_path, ["ui/left.js"], {}, f"""const {{ linesBelow }} = await import('./ui/left.js');
      console.log(JSON.stringify(linesBelow({json.dumps(box)}, 20)));""")
    assert got == says


# ---- a checker that cannot be reached (harness.md, "The gate" 4)

def _click(label="5", submits=False):
    from cuse.types import Tool, ToolResult
    facts = {"role": "button", "label": label, "app": "Calculator", "submits": submits}
    return Tool(name="app_click", description="", parameters={}, run=lambda a, c: ToolResult("pressed"),
                toolset="app", effect="write", facts=lambda a, c: facts)


def test_another_harness_still_clicks_without_a_checker(tmp_path):
    """The MCP server and the SDK have no checker by design: the program that drives them has its own
    approvals. A plain press runs as before; one that submits a form is asked."""
    from cuse import mcp_device
    from cuse.config import Config
    dev = mcp_device.Device("goal", "press 5 in Calculator", ("app",), config=Config(root=tmp_path), root=tmp_path / "s")
    try:
        dev.tools["app_click"] = _click()
        assert dev.call("app_click", {"id": 1}).text.endswith("pressed")
        dev.tools["app_click"] = _click("Send", submits=True)
        assert not dev.call("app_click", {"id": 2}).ok
    finally:
        dev.close()


def test_a_sub_agent_of_another_harness_gets_a_gate_that_judges(tmp_path, monkeypatch):
    """Its clicks are chosen by cuse's own model, not by the program that drives the MCP server."""
    from cuse import loop, mcp_device
    from cuse.config import Config
    from cuse.tools import agents, registry
    dev = mcp_device.Device("goal", "press 5", ("app", "agents"), config=Config(root=tmp_path), root=tmp_path / "s")
    try:
        given = []
        monkeypatch.setattr(agents, "_provider", lambda *a, **k: None)
        monkeypatch.setattr(loop, "run", lambda *a, **k: given.append(k) or (_ for _ in ()).throw(RuntimeError("caught")))
        said = dev.call("delegate", {"task": "look around", "toolsets": ["app"]}).text
        assert given, said
        assert given[0]["gate"] is None                  # so the run makes its own, with its checker
    finally:
        dev.close()


def test_a_click_nobody_judged_is_not_called_unasked(tmp_path):
    from cuse import prompts
    from cuse.types import Decision
    unjudged = Decision("ask", "unasked_change", "the checker could not be asked (down)", kinds=("unasked_change", "unjudged"))
    judged = Decision("ask", "unasked_change", "Not asked for: it empties the cart.", kinds=("unasked_change",))
    assert "did not ask for it" in prompts.unasked_refused(judged)
    text = prompts.unasked_refused(unjudged)
    assert "did not ask for it" not in text and "The checker could not be asked (down). " in text and "another tool" in text


# ---- what the page says about a key and about the cost limit (audit of the app, 25 Dec 2026) --------

def left(tmp_path, expression):
    return node(tmp_path, ["ui/left.js"], {}, f"const m = await import('./ui/left.js'); console.log(JSON.stringify({expression}));")


@needs_node
@pytest.mark.parametrize("error, trouble", [
    ("no model of driver answered: deepseek:deepseek-flash: DEEPSEEK_API_KEY is not set", "missing"),
    ("no model of driver answered: openai:gpt: OPENAI_API_KEY is not set | ollama:qwen: could not connect (refused)", "missing"),
    ('openai:gpt: HTTP 401 {"error": {"message": "Incorrect API key provided"}}', "refused"),
    ("anthropic:claude: HTTP 403 forbidden", "refused"),
    ("deepseek:x: HTTP 429 rate limit", ""),
    ("deepseek:x: no answer in 60s", ""),
    ('503 Service Unavailable\n  File "cuse/llm.py", line 403, in complete', ""),
    ("the key service is not running (services.msc, cuse-keys)", ""),
    ("", ""),
])
def test_an_error_about_a_key_is_known_as_one(tmp_path, error, trouble):
    import json
    assert left(tmp_path, f"m.keyTrouble({json.dumps(error)})") == trouble


@pytest.mark.parametrize("name", ["views/task.js", "app.js"])
def test_an_error_about_a_key_leads_to_where_it_is_set(name):
    """The end of a run, and every error message that passes through a toast."""
    source = (UI / name).read_text(encoding="utf-8")
    assert "keyTrouble(" in source and "openSettings('models')" in source


@needs_node
@pytest.mark.parametrize("cfg, models, says", [
    ({"unpriced": ["acme:big-1"], "limits": {"cost": 2, "limit_by": "cost", "tokens": 0}}, ["acme:big-1"],
     "No price is known for big-1, so the $2.00 cost limit cannot count it. The limit of 2,000,000 new tokens a run holds instead."),
    ({"unpriced": ["a:x", "b:y"], "limits": {"cost": 0.5, "limit_by": "both", "tokens": 90000}}, ["a:x", "b:y", "c:z"],
     "No price is known for x and y, so the $0.50 cost limit cannot count them. The limit of 90,000 new tokens a run holds instead."),
    ({"unpriced": ["acme:big-1"], "limits": {"cost": 2, "limit_by": "cost"}}, ["ollama:qwen3"], ""),     # local: costs nothing
    ({"unpriced": ["acme:big-1"], "limits": {"cost": 2, "limit_by": "tokens"}}, ["acme:big-1"], ""),
    ({}, None, ""),
])
def test_the_page_says_when_the_cost_limit_cannot_hold_a_model(tmp_path, cfg, models, says):
    import json
    assert left(tmp_path, f"m.noPrice({json.dumps(cfg)}, {json.dumps(models)})") == says


def test_the_token_limit_the_page_names_is_the_one_that_holds():
    from cuse import limits
    assert f"const TOKENS = {limits.get_default('tokens')};" in (UI / "ui" / "left.js").read_text(encoding="utf-8")


# ---- why a run stopped (26 Dec 2026): the harness puts the reason in the end event's answer ----------

REFUSED = ('No model could be reached: no model of driver answered: deepseek:deepseek-flash: HTTP 401 '
           '{"error":{"message":"Authentication Fails, Your api key: ****0000 is invalid"}}')


@needs_node
@pytest.mark.parametrize("end, why", [
    ({"status": "error", "answer": REFUSED}, REFUSED),
    ({"status": "error", "answer": "", "error": "503 Service Unavailable"}, "503 Service Unavailable"),
    ({"status": "gave_up", "answer": "I could not sign in."}, ""),      # an answer, shown as one
    ({"status": "error", "answer": ""}, ""),
    (None, ""),
])
def test_the_reason_a_run_failed_is_read_where_the_harness_writes_it(tmp_path, end, why):
    import json
    assert left(tmp_path, f"m.whyEnded({json.dumps(end)})") == why


@needs_node
@pytest.mark.parametrize("error, says", [
    (REFUSED, "Cuse stopped because the model service did not accept its key."),
    ("No model could be reached: no model of driver answered: deepseek:x: could not connect (refused)",
     "Cuse stopped because the model service stopped answering."),
    ("No model could be reached: no model of driver answered: deepseek:x: no answer in 60s",
     "Cuse stopped because the model service stopped answering."),
    ("The policy file has a mistake in line 3.", "Cuse stopped because something went wrong."),
])
def test_a_failed_run_says_why(tmp_path, error, says):
    import json
    assert left(tmp_path, f"m.failWords('error', {json.dumps(error)})") == says


@pytest.mark.parametrize("name", ["views/task.js", "views/run.js", "classic/views/task.js", "classic/views/run.js"])
def test_both_looks_read_the_reason_the_same_way(name):
    assert "whyEnded(end)" in (UI / name).read_text(encoding="utf-8")


def test_the_mock_ends_a_failed_run_as_the_harness_does():
    """It had a field of its own for the reason, so the missing reason was never seen in the mock."""
    assert "error=(" not in (UI / "dev" / "mock_server.py").read_text(encoding="utf-8")
