"""The read-only investigator: evidence for a bug, gathered on this PC and
handed to Agent Y, round after round, until Agent Y can say what is wrong.

    the person reproduces the bug
    -> the first sweep (first_sweep): screen, windows, terminals, event log, ...
    -> Agent Y reads it, asks for more by tool name (agent_y.py)
    -> the investigator collects exactly that (collect.py), and hands it back
    -> ... until Agent Y diagnoses, is stuck, or the rounds run out

It observes and reports; it never fixes. Nothing outside its own folder is
written (workspace.py), and no command is ever run: every piece of evidence
comes from a read-only tool. docs/designs/investigator.md.
"""
import json
import time

from .. import config
from . import agent_y, collect
from .workspace import Workspace

# The first sweep reads one app window, the frontmost (or --window), and every
# dialog, error window or hung window: not every window open, since what it
# reads goes to Agent Y, a hosted model, and other apps hold chats and mail.
FIRST_WINDOWS = 1


def _plan_first(window=None, path=None):
    """The first sweep's requests: what is likely to matter for any bug, and
    every window that looks like it is about one (a dialog, an error in its
    title, not responding)."""
    plan = [("system", {}), ("windows", {}), ("screenshot", {"name": "screen", "unread": True}),
            ("terminals", {"lines": 60})]
    if window:
        plan += [("window_text", {"window": window}), ("screenshot", {"window": window})]
    picked = []
    try:
        shown = collect.all_windows()
    except Exception:
        shown = []
    for w in shown:
        odd = w["class"] == collect.DIALOG_CLASS or w["not_responding"] or collect.ERRORISH.search(w["title"])
        app = not w["minimised"] and w["class"] not in collect.TERMINAL_CLASSES \
            and w["class"] not in ("Progman", "WorkerW", "Shell_TrayWnd")
        if odd or (app and not window and sum(1 for p in picked if not p[1]) < FIRST_WINDOWS):
            picked.append((w, bool(odd)))
    for w, _ in picked[:FIRST_WINDOWS + 3]:
        plan += [("window_text", {"window": w["title"]}), ("screenshot", {"window": w["title"]})]
    plan += [("event_log", {"log": "Application", "minutes": 30}),
             ("event_log", {"log": "System", "minutes": 30}),
             ("processes", {"limit": 15})]
    if path:
        plan.append(("recent_files", {"path": path, "minutes": 60}))
    return plan


def first_sweep(ws, window=None, path=None):
    """The first sweep's evidence, collected and saved in evidence/initial."""
    items = [collect.run(ws, "evidence/initial", tool, args) for tool, args in _plan_first(window, path)]
    _save(ws, "evidence/initial", items)
    return items


def _save(ws, folder, items):
    ws.write(items, folder, "evidence.json")
    ws.write(agent_y.evidence_message(items, f"# Evidence: {folder}"), folder, "evidence.md")


def investigate(description, path=None, window=None, rounds=None, ask_person=input, log=print, root=None):
    """Investigate the bug the person described. Returns the result as a dict;
    report.md in the workspace says the same for a person."""
    ws = Workspace(root)
    rounds = rounds or config.INVESTIGATE_ROUNDS
    log(f"  .. investigation folder: {ws.root}")
    started = time.monotonic()
    items = first_sweep(ws, window, path)
    log(f"  .. first sweep: {len(items)} pieces of evidence in {time.monotonic() - started:.0f} s")
    messages = [{"role": "system", "content": agent_y.system_prompt()},
                {"role": "user", "content": f"The person describes the bug: {description}\n\n"
                                            + agent_y.evidence_message(items, "First evidence, collected "
                                                                              "right after they reproduced it:")}]
    history, reply = [], {}
    for n in range(1, rounds + 1):
        reply, raw = agent_y.ask(messages)
        messages.append({"role": "assistant", "content": raw})
        ws.write(reply, "responses", f"round_{n:02}.json")
        history.append(reply)
        log(f"  .. Agent Y, round {n}: {reply.get('status')} - {str(reply.get('analysis', ''))[:300]}")
        if reply.get("status") in ("diagnosed", "stuck"):
            break
        note = ""
        if reply.get("status") == "need_user" and reply.get("ask_user"):
            answer = ask_person(f"\n  Agent Y asks you: {reply['ask_user']}\n"
                                f"  Press Enter when done (or type 'skip' if you cannot): ")
            note = ("The person could not do it." if (answer or "").strip().lower() == "skip"
                    else "The person did what you asked; this evidence was collected after.")
        requests = reply["requests"]
        ws.write(requests, "requests", f"round_{n:02}.json")
        if not requests:
            messages.append({"role": "user", "content": (note + " " if note else "")
                             + "Nothing was asked for. Diagnose with what you have, or ask for evidence."})
            continue
        folder = f"evidence/round_{n:02}"
        items = []
        for q in requests:
            log(f"     collecting {q['tool']}({json.dumps(q.get('args') or {})[:120]})")
            items.append(collect.run(ws, folder, q["tool"], q.get("args") or {}))
        _save(ws, folder, items)
        messages.append({"role": "user", "content": agent_y.evidence_message(
            items, (note + "\n" if note else "") + f"Round {n} evidence, as you asked:")})
    else:
        messages.append({"role": "user", "content": "No more rounds: diagnose now with what you have "
                                                    "(status diagnosed or stuck)."})
        reply, raw = agent_y.ask(messages)
        ws.write(reply, "responses", f"round_{rounds + 1:02}_final.json")
        history.append(reply)
    ws.write(messages, "conversation.json")
    result = {"workspace": str(ws.root), "status": reply.get("status"), "diagnosis": reply.get("diagnosis"),
              "solution": reply.get("solution"), "confidence": reply.get("confidence"),
              "rounds": len(history), "seconds": round(time.monotonic() - started)}
    ws.write(_report(description, result, history), "report.md")
    return result


def _report(description, result, history):
    lines = [f"# Investigation", "", f"**The bug, as described:** {description}", "",
             f"**Status:** {result['status']} (confidence {result['confidence']}), "
             f"{result['rounds']} rounds, {result['seconds']} s", "",
             "## Diagnosis", "", str(result["diagnosis"] or "(none)"), "",
             "## Suggested fix", "", str(result["solution"] or "(none)"), "",
             "## Rounds", ""]
    for n, h in enumerate(history, 1):
        lines.append(f"{n}. **{h.get('status')}**: {h.get('analysis', '')}")
        for q in h.get("requests") or ():
            lines.append(f"   - asked for `{q.get('tool')}` {json.dumps(q.get('args') or {})}: {q.get('why', '')}")
        if h.get("ask_user"):
            lines.append(f"   - asked you: {h['ask_user']}")
    lines += ["", "Evidence is in `evidence/` (initial, then one folder per round); Agent Y's "
                  "replies in `responses/`, its requests in `requests/`, the whole exchange in "
                  "`conversation.json`."]
    return "\n".join(lines) + "\n"
