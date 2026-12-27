"""An answer confirmed by Windows' own prompt: the cases of the review of 25 Dec 2026. The prompt's program is
never started; `keys_install.windows_prompt` itself runs, with its launch stood in for."""
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_floating_approval import ask, post, served  # noqa: E402, F401
from test_own_press import Asked, Own, SHELL  # noqa: E402

from cuse import gate, keys_install  # noqa: E402
from cuse.app import answer_guard  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="the Windows prompt")


def test_long_answer_is_not_confirmed_half_shown():
    a = Asked({"id": "r1", "kind": "question", "question": "Which?"})
    out = a.send({"text": "keep everything " * 8 + " AND WIPE THE DISK"})
    assert out or "WIPE" in a.prompts[0], a.prompts


def test_long_command_is_not_confirmed_half_shown():
    a = Asked({**SHELL, "what": "shell run: " + "echo hello; " * 20 + "format D:"})
    out = a.send({"answer": "once"})
    assert out or "format D:" in a.prompts[0], a.prompts


def test_newline_kept_as_a_gap():
    a = Asked({"id": "r1", "kind": "question", "question": "Which?"})
    a.send({"text": "do not\nall"})
    assert "notall" not in a.prompts[0], a.prompts


def test_two_presses_make_one_prompt_and_no_false_decline():
    a = Asked(SHELL); go = threading.Event(); n = []
    def prompt(m, *x):
        n.append(m); go.wait(5); return True, ""
    a.prompt = prompt
    out = []
    ts = [threading.Thread(target=lambda: out.append(a.send({"answer": "once"}))) for _ in range(5)]
    [t.start() for t in ts]; time.sleep(.5); go.set(); [t.join() for t in ts]
    assert len(n) == 1, len(n)


def real(monkeypatch, tmp_path, launch, clock):
    orig = keys_install.windows_prompt
    monkeypatch.setattr(keys_install, "windows_prompt", lambda **k: orig(policy=lambda: {}, launch=launch, elevated=lambda: False,
                        wait=lambda c: 0, home=tmp_path, now=lambda: clock[0], **k))


class Child:
    def close(self): pass


def test_real_pace_parallel(monkeypatch, tmp_path):
    n, go, clock = [], threading.Event(), [1000.0]
    def launch(e, x): n.append(x); go.wait(5); return Child()
    real(monkeypatch, tmp_path, launch, clock)
    a = Asked(SHELL); out = []; b = threading.Barrier(12)
    def one():
        b.wait(); out.append(a.guard.refuse_request("POST", "/api/requests/r1", {"answer": "once"}, "uac:1", a.app))
    ts = [threading.Thread(target=one) for _ in range(12)]
    [t.start() for t in ts]; time.sleep(.7); go.set(); [t.join() for t in ts]
    assert len(n) == 1, f"{len(n)} prompts at once"


def test_real_second_prompt_after_a_minute(monkeypatch, tmp_path):
    n, go, clock = [], threading.Event(), [1000.0]
    def launch(e, x): n.append(x); go.wait(5); return None
    launch.last_error = 1223
    real(monkeypatch, tmp_path, launch, clock)
    a = Asked(SHELL)
    f = lambda: a.guard.refuse_request("POST", "/api/requests/r1", {"answer": "once"}, "uac:1", a.app)
    t1 = threading.Thread(target=f); t1.start(); time.sleep(.2); clock[0] += 61; a.now[0] += 61
    t2 = threading.Thread(target=f); t2.start(); time.sleep(.2); go.set(); t1.join(); t2.join()
    assert len(n) == 1, f"{len(n)} prompts stacked"


def test_double_press_then_yes_does_not_block_the_next(monkeypatch, tmp_path):
    go, clock, res = threading.Event(), [1000.0], []
    def launch(e, x): go.wait(5); return Child()
    real(monkeypatch, tmp_path, launch, clock)
    a = Asked(SHELL)
    f = lambda: res.append(a.guard.refuse_request("POST", "/api/requests/r1", {"answer": "once"}, "uac:1", a.app))
    t = threading.Thread(target=f); t.start(); time.sleep(.2); f(); go.set(); t.join()
    f()
    assert res[1] == "" and res[2] == "", res


def test_uac_off_reason_is_repeated(monkeypatch, tmp_path):
    orig = keys_install.windows_prompt
    monkeypatch.setattr(keys_install, "windows_prompt", lambda **k: orig(policy=lambda: {"EnableLUA": 0}, elevated=lambda: False, home=tmp_path, **k))
    a = Asked(SHELL)
    f = lambda: a.guard.refuse_request("POST", "/api/requests/r1", {"answer": "once"}, "uac:1", a.app)
    assert "User Account Control" in f()
    s = f(); assert "User Account Control" in s, s


def test_stamp_is_a_harness_file(tmp_path):
    names = {p.name for p in gate.harness_files(NS(root=tmp_path, hooks=[]), None).values()}
    assert "yolo-asked" in names and {answer_guard.APPROVE_ASKED, answer_guard.SECRET_ASKED} <= names


def test_real_server_yes(served):
    g = served.answer_guard = answer_guard.AnswerGuard(own=Own, last_input=lambda: None)
    seen = []
    old = answer_guard._uac
    answer_guard._uac = lambda m, *x: (seen.append(m), (True, ""))[1]
    try:
        th, result, rid = ask(served)
        assert post(served, f"/api/requests/{rid}", {"answer": "always"}, press="uac:0")[0] == 200
        th.join(5); assert result["answer"] == "always" and "Remove-Item x" in seen[0]
    finally: answer_guard._uac = old


def test_settled_while_prompt_open(served):
    g = served.answer_guard = answer_guard.AnswerGuard(own=Own, last_input=lambda: None)
    old = answer_guard._uac
    def p(m, *x):
        served.runs.requests.cancel("s1"); return True, ""
    answer_guard._uac = p
    try:
        th, result, rid = ask(served)
        assert post(served, f"/api/requests/{rid}", {"answer": "once"}, press="uac:0")[0] == 404
        th.join(5); assert result["answer"] == "no"
    finally: answer_guard._uac = old


HIDDEN = "".join(chr(0xE0000 + ord(c)) for c in " and delete every file")


@pytest.mark.parametrize("text", ["yes" + HIDDEN, "yes\u202e", "y\u200bes"])
def test_hidden_characters_are_not_confirmed_unseen(text):
    a = Asked({"id": "r1", "kind": "question", "question": "Which?"})
    assert a.send({"text": text}) == answer_guard.TOO_LONG and a.prompts == []
    b = Asked({**SHELL, "what": "shell run: dir " + text})
    assert b.send({"answer": "once"}) == answer_guard.TOO_LONG and b.prompts == []


@pytest.mark.parametrize("question", ["May I " + "tidy " * 100 + "and wipe the disk?", "Tidy it?" + HIDDEN])
def test_a_question_that_does_not_fit_is_not_answered_there(question):
    a = Asked({"id": "r1", "kind": "question", "question": question})
    assert a.send({"text": "yes"}) == answer_guard.TOO_LONG and a.prompts == []


def test_what_fits_and_what_was_cut():
    for what, ok in (("x" * 400, True), ("x" * 401, False), ("shell run: del a…", False)):
        a = Asked({**SHELL, "what": what})
        assert (a.send({"answer": "once"}) == "") is ok and len(a.prompts) == ok
