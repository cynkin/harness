"""A route hook picks the model per driver call (docs/designs/agents-next.md, 4)."""
import json
import sys

from cuse import hooks, loop
from cuse.config import Config
from tests.harness.test_loop import Checker, Driver, Gate, PLAN, Strong, done, reply  # noqa: F401
from tests.harness.test_loop import only_core_and_test_tools  # noqa: F401


def test_route_is_a_known_event():
    assert "route" in hooks.EVENTS and "model" in hooks.ANSWER_KEYS


def test_a_route_hook_sends_a_step_to_the_helper(tmp_path):
    script = tmp_path / "route.py"
    script.write_text("import json,sys\nd=json.load(sys.stdin)\n"
                      "print(json.dumps({'model': 'helper' if d['step'] == 2 else 'driver'}))\n", encoding="utf-8")
    cfg = Config(root=tmp_path)
    cfg.hooks = [{"on": "route", "run": f'"{sys.executable}" "{script}"'}]
    main, helper = Driver(reply(PLAN), reply(done())), Driver(reply(("echo", {"text": "a"})))
    out = loop.run("find it", config=cfg, driver=main, gate=Gate(), checker=Checker(True),
                   strong=Strong(), helper=helper, toolsets=["test"], state={})
    assert len(helper.seen) == 1
    events = [json.loads(l) for l in (tmp_path / "runs" / "sessions" / out.session_id / "events.jsonl")
              .read_text(encoding="utf-8").splitlines()]
    assert any(e.get("type") == "route" and e.get("role") == "helper" for e in events)


def test_no_route_hook_keeps_the_driver(tmp_path):
    main = Driver(reply(PLAN), reply(done()))
    loop.run("find it", config=Config(root=tmp_path), driver=main, gate=Gate(), checker=Checker(True),
             strong=Strong(), toolsets=["test"], state={})
    assert len(main.seen) >= 2


def test_an_unknown_role_or_a_missing_model_is_the_driver(tmp_path):
    script = tmp_path / "route.py"
    script.write_text("import json\nprint(json.dumps({'model': 'nonsense'}))\n", encoding="utf-8")
    cfg = Config(root=tmp_path)
    cfg.hooks = [{"on": "route", "run": f'"{sys.executable}" "{script}"'}]
    main = Driver(reply(PLAN), reply(done()))
    out = loop.run("find it", config=cfg, driver=main, gate=Gate(), checker=Checker(True),
                   strong=Strong(), toolsets=["test"], state={})
    assert len(main.seen) >= 2
    log = (tmp_path / "runs" / "sessions" / out.session_id / "events.jsonl").read_text(encoding="utf-8")
    assert '"type": "route"' not in log and '"type":"route"' not in log


def test_model_is_only_heard_from_a_route_hook(tmp_path):
    script = tmp_path / "say.py"
    script.write_text("import json\nprint(json.dumps({'model': 'strong'}))\n", encoding="utf-8")
    from tests.harness.test_hooks import ctx_for
    ctx = ctx_for(tmp_path, [{"on": "run_start", "run": f'"{sys.executable}" "{script}"'}])
    said = hooks.fire("run_start", ctx)
    assert said.model == ""


def test_the_sample_router_in_examples(tmp_path):
    import subprocess
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / "examples" / "route_hook.py"

    def ask(d):
        out = subprocess.run([sys.executable, str(script)], input=json.dumps(d), capture_output=True, text=True,
                             timeout=30)
        return json.loads(out.stdout)["model"]
    assert ask({"step": 1, "reason": "first"}) == "driver"
    assert ask({"step": 4, "reason": "next", "last": ["a -> failed", "b -> failed"]}) == "strong"
    assert ask({"step": 2, "reason": "next", "images": True}) == "strong"
