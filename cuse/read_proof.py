"""Prove a finish from the window's reads, with no model (internal notes, FF-019).

Freefall's table proof ends a desktop task when its accessibility table already shows the effect.
Here the same idea checks a finish: after the run's last action on an app window, the window's
read before and after that action are compared (`tools/app._report` keeps the rows the action
brought in), and a finish whose named values (numbers, names, quoted words) all show in those new
rows is proved. The proof stands in for the model check only when every condition holds; any doubt
leaves the check to the model, as before:

- the request does not send, delete, pay, sign in or the like (`risk_words.risky`): there a
  false done would hide a step that matters;
- nothing of the run was refused, failed, asked about or denied, and no finish was turned down;
- the run's last action is a press on an app window (app_click, app_select, app_key) that ran and
  changed it, not typing (the run's own input is no answer from the app); only reads and the
  run's own notes came after it;
- the window's latest read is still the one taken after that action, settled (not busy, not
  loading, not cut short), with no dialog or menu open;
- the answer names at least one value, and each one shows in a row the action brought in. A row
  the run typed into does not count.

A proof never adds or removes a question from the gate, and the gate never reads it. It replaces
only a check that has not run, so it can never turn a refused finish into an accepted one.
`run.read_proof`: "shadow" (default) works the proof out and logs it beside the model check, which
still decides; "on" lets a proof decide; "off" skips it. The conditions follow Freefall's
`src/freefall/brain/table_proof.py` (MIT; THIRD_PARTY_NOTICES.md), rewritten for cuse's reads.
"""
from __future__ import annotations

import re

from . import risk_words, verify

PRESSES = ("app_click", "app_select", "app_key")
QUOTED = re.compile(r'"([^"\n]{2,80})"|“([^”\n]{2,80})”')
# The run's own bookkeeping: never an action on the world.
OWN = ("update_plan", "note", "finish", "wait", "use_tools", "find_tools")


def values(answer: str) -> set[str]:
    """What the answer names that a window could show: verify's numbers and names, and quoted words."""
    out = set(verify._values(answer))
    for m in QUOTED.finditer(answer or ""):
        out.add((m.group(1) or m.group(2)).strip())
    return {v for v in out if v}


def why_not(goal: str, answer: str, events: list[dict], state: dict, effects: dict[str, str],
            refused_finish: bool = False) -> str | None:
    """None when the reads prove the finish, else why not (for the log)."""
    if risk_words.risky(goal or ""):
        return "the request sends, deletes, pays or signs in"
    if refused_finish:
        return "a finish of this run was turned down"
    named = values(answer)
    if not named:
        return "the answer names no value a window can show"
    last = None
    for e in events:
        kind = e.get("type")
        if kind == "approval" and e.get("verdict") != "allow":
            return "a call of this run was asked about or refused"
        if kind == "verify" and e.get("ok") is False:
            return "a finish of this run was turned down"
        if kind not in ("tool", "substep") or e.get("name") in OWN:
            continue
        if e.get("ran") is False or not e.get("ok", True):
            return "a call of this run failed or did not run"
        if kind == "tool" and e.get("name") in ("do_steps", "replay", "run_plan", "plan_words"):
            continue                    # its steps are the substeps
        if effects.get(e.get("name") or "", "read") != "read":
            last = e
    if last is None:
        return "no action ran"
    if last.get("name") not in PRESSES:
        return f"the last action was {last.get('name')}, not a press on an app window"
    if last.get("changed") is not True:
        return "the last action changed nothing"
    proof = state.get("app_proof") or {}
    seen = (state.get("app_seen") or {})
    hwnd = (last.get("data") or {}).get("hwnd")
    if not proof or proof.get("hwnd") != hwnd or not proof.get("changed"):
        return "no read of the window after the last action"
    if seen.get("hwnd") != hwnd or (seen.get("state") or {}).get("fingerprint") != proof.get("fingerprint"):
        return "the window was read or changed again since the last action"
    if not proof.get("settled"):
        return "the window was still working when it was read"
    if proof.get("open"):
        return "a dialog or menu is open"
    rows = "\n".join(proof.get("rows") or ())
    missing = [v for v in named if not verify._has(v, rows)]
    if missing:
        return f"{len(missing)} of the answer's {len(named)} values are not in a row the last action brought"
    return None
