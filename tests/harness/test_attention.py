"""A Windows notification when a run waits for the person and cuse is not in front (docs/designs/app.md,
"Notifications"). No real toast is shown here: the program that shows it is stood in for."""
import threading

import pytest

from agent import notify
from cuse.app import attention
from cuse.app.runs import Hub, Runs

QUESTION = {"kind": "question", "question": "Which size?\nShort or full.", "options": ["Short", "Full"]}
APPROVAL = {"kind": "approval", "tool": "shell_run", "what": "shell run: pip install rich", "why": "installs"}


@pytest.fixture
def told():
    """(ask, seen): ask(body, front) raises a request as a run does; seen holds the notifications."""
    seen = []

    def ask(body, front=False, alert=None):
        runs = Runs(Hub())
        note = attention.Attention(front=lambda: front, alert=alert or (lambda *a: seen.append(a)))
        runs.attention = note
        out = runs.requests.ask("s1", body, 0.01)
        note.wait(5)
        return out
    return ask, seen


def test_a_question_notifies_with_its_words(told):
    ask, seen = told
    ask(QUESTION)
    assert seen == [("cuse has a question", "Which size? Short or full.")]


def test_a_permission_request_notifies_with_what_it_would_do(told):
    ask, seen = told
    ask(APPROVAL)
    assert seen == [("cuse needs your permission", "shell run: pip install rich")]


def test_nothing_is_sent_while_cuse_is_in_front(told):
    ask, seen = told
    ask(QUESTION, front=True)
    assert seen == []


def test_a_long_question_is_cut(told):
    ask, seen = told
    ask({**QUESTION, "question": "why " * 200})
    assert len(seen[0][1]) <= attention.CHARS and seen[0][1].endswith("…")


def test_a_notification_that_hangs_or_fails_never_holds_the_request(told):
    ask, _ = told
    gate, started = threading.Event(), threading.Event()

    def slow(*a):
        started.set()
        gate.wait(5)
        raise OSError("no PowerShell")
    runs = Runs(Hub())
    runs.attention = attention.Attention(front=lambda: False, alert=slow)
    stream = runs.hub.subscribe()
    asking = threading.Thread(target=runs.requests.ask, args=("s1", QUESTION, 5), daemon=True)
    asking.start()
    assert started.wait(5) and stream.get(timeout=5)["type"] == "request"
    runs.requests.answer(runs.requests.pending()[0]["id"], {"text": "Full"})
    asking.join(2)
    assert not asking.is_alive()            # answered while the notification still hung
    gate.set()


def test_the_words_never_become_part_of_the_command(monkeypatch):
    """The words are the agent's, or a page's: PowerShell takes ’ as a quote too."""
    calls = []
    monkeypatch.setattr(notify, "sound", lambda: None)
    monkeypatch.setattr("agent.panel.connected", lambda: False)
    monkeypatch.setattr(notify.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))
    evil = "it’s '); calc; (' $(calc) `calc <b>&\x00\x07 done"
    notify.alert(evil, evil)
    (cmd, kw), = calls
    assert "calc" not in " ".join(cmd)
    assert "calc" in kw["env"]["CUSE_TOAST_TEXT"] and "\x00" not in kw["env"]["CUSE_TOAST_TEXT"]


@pytest.mark.skipif(attention.sys.platform != "win32", reason="Windows PowerShell")
def test_the_real_script_keeps_odd_words_as_words(monkeypatch):
    """The real PowerShell, up to the point of showing: it prints the notification it would show."""
    import subprocess
    evil = "it’s '); Write-Output HACKED; (' $(1+1) <b>& é"
    script = notify.TOAST.rsplit("[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier", 1)[0]
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n" + script
                        + "\n$xml.GetElementsByTagName('text') | ForEach-Object { $_.InnerText }"],
                       env=notify.words("T", evil), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.stdout.split("\n")[:2] == ["T", evil], r.stderr
