"""More hook events (docs/designs/hooks-more.md): model_reply, question, stall and note are told
to the person's hooks, and none of them can block."""
import json
import queue

from cuse import hooks, loop
from cuse.config import Config
from tests.harness.test_loop import Checker, Driver, Gate, PLAN, Strong, done, reply  # noqa: F401
from tests.harness.test_loop import add, only_core_and_test_tools  # noqa: F401
from cuse.types import ToolResult


def events_logged(tmp_path, *script, state=None):
    log = tmp_path / "events.log"
    cfg = Config(root=tmp_path)
    cfg.hooks = [{"on": e, "kind": "log", "path": str(log)} for e in ("model_reply", "question", "stall", "note")]
    loop.run("find it", config=cfg, driver=Driver(*script), gate=Gate(), checker=Checker(True),
             strong=Strong(), toolsets=["test"], state=state or {})
    return [json.loads(l)["data"] if "data" in json.loads(l) else json.loads(l)
            for l in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def test_the_new_events_are_known_and_never_block():
    for e in ("model_reply", "question", "stall", "note"):
        assert e in hooks.EVENTS and e not in hooks.BLOCKING


def test_model_reply_note_question_and_stall_reach_a_log_hook(tmp_path):
    add("look", run=lambda a, c: ToolResult("the page", signature="s1"))
    inbox = queue.Queue()
    inbox.put("use the red one")
    asked = []
    rows = events_logged(tmp_path, reply(PLAN), reply(("ask_user", {"question": "Which colour?", "options": [], "multi": False})),
                         reply(("look", {"text": "a"})), reply(("look", {"text": "a"})),
                         reply(("look", {"text": "a"})), reply(done()),
                         state={"inbox": inbox, "ask_user": lambda q, *a, **k: asked.append(q) or "blue"})
    text = json.dumps(rows)
    assert '"model_reply"' in text and '"note"' in text and "use the red one" in text
    assert '"question"' in text and "Which colour?" in text
    assert '"stall"' in text
