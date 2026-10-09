"""Every run's record, kept after it ends: what it was asked, which models did
the work, the tokens and the time, and where it got stuck.

    runs/ledger.jsonl      one line per run (the outermost one: a plan, not its steps)
    runs/model_stats.json  running totals of the text models' hand-offs: how often
                           qwen3:4b failed a task, and how often DeepSeek then did it

Jev makes every move; the text work around the moves (a plan, a goal sorted, a
value read, advice) goes to qwen3:4b first and to DeepSeek when qwen fails
(advisor._ask). The totals say whether that split pays: a task qwen keeps
failing is DeepSeek's in all but name.

Nothing here stops a run: a ledger that cannot be written is skipped, said once.
`python scripts/ledger.py` prints both files as tables. CUSE_LEDGER=0 keeps
nothing (the tests).
"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "runs"
LEDGER = ROOT / "ledger.jsonl"
STATS = ROOT / "model_stats.json"
MOVES_KEPT = 12             # the moves that did not work, kept per run

MISSED = ("not done", "did nothing", "refused", "failed", "no such", "error")

_run = {}
_pending = {}               # task label -> qwen failures DeepSeek has not answered yet


def on():
    return os.getenv("CUSE_LEDGER", "1") != "0"


def start(goal, mode, **limits):
    """The outermost run starts (panel.begin)."""
    from . import timing
    _run.clear()
    _pending.clear()
    timing.waited_in_all[0] = 0.0
    _run.update(started=time.strftime("%Y-%m-%d %H:%M:%S"), t0=time.monotonic(), goal=goal, mode=mode,
                limits={k: v for k, v in limits.items() if v}, moves=0, stuck=[], tasks={},
                qwen_failed=[], deepseek_rescued=0, deepseek_failed=0, plan=None)


def move(action, control, result):
    """One move the engine made (engine.Run.record): counted, and kept when it did not work."""
    if not _run:
        return
    _run["moves"] += 1
    said = (result or "").lower()
    if action == "REFLECT" or said.startswith(MISSED):
        if len(_run["stuck"]) < MOVES_KEPT:
            _run["stuck"].append({"move": _run["moves"], "action": action,
                                  "on": str(control or "")[:80], "result": str(result or "")[:160]})


def plan(steps, at):
    """The plan and how far it got (panel.plan)."""
    if _run:
        _run["plan"] = {"steps": [str(s)[:120] for s in steps], "done": at}


def text_task(label, model):
    """A text model answered `label` (advisor._ask). DeepSeek answering after
    qwen failed the same task is a rescue."""
    rescued = model.startswith("deepseek") and _pending.get(label, 0) > 0
    if rescued:
        _pending[label] -= 1
    if _run:
        by = _run["tasks"].setdefault(label, {})
        by[model] = by.get(model, 0) + 1
        _run["deepseek_rescued"] += rescued
    _total(label, "deepseek_rescued" if rescued else ("qwen_ok" if not model.startswith("deepseek") else "deepseek_first"))


def qwen_failed(label, why):
    """qwen3:4b gave nothing usable for `label`; DeepSeek is asked next."""
    _pending[label] = _pending.get(label, 0) + 1
    if _run:
        _run["qwen_failed"].append({"task": label, "why": str(why)[:160]})
    _total(label, "qwen_failed")


def deepseek_failed(label, why):
    """DeepSeek failed too, or was the first and only try and failed."""
    if _pending.get(label):
        _pending[label] -= 1
    if _run:
        _run["deepseek_failed"] += 1
        if len(_run["stuck"]) < MOVES_KEPT:
            _run["stuck"].append({"task": label, "result": f"DeepSeek failed: {str(why)[:140]}"})
    _total(label, "deepseek_failed")


def finish(claimed, why, answer=None):
    """The outermost run ends (panel.end): its line written to the ledger."""
    if not _run:
        return
    from . import timing, usage
    t = usage.totals()
    row = {k: v for k, v in _run.items() if k != "t0"}
    row.update(seconds=round(time.monotonic() - _run["t0"], 1), waited=round(timing.waited_in_all[0], 1),
               done=bool(claimed),
               why=str(why or "")[:300], answer=(str(answer)[:300] if answer else None),
               tokens={"in": t["in"], "out": t["out"], "hosted": t["hosted"]},
               # Dollars (agent/prices.py); `unpriced` names hosted models the
               # price table had no price for, whose calls are not in `cost`.
               cost=t["cost"], unpriced=t["unpriced"] or None,
               models=t["by_model"],
               decisions=sum(m["calls"] for name, m in t["by_model"].items() if "jev" in name.lower()
                             or "typesafe" in name.lower()))
    err = sys.exc_info()[1]
    if err is not None:
        row["done"] = False
        row["error"] = "".join(traceback.format_exception_only(type(err), err)).strip()[:300]
        frames = traceback.extract_tb(err.__traceback__)
        if frames:
            row["error_at"] = f"{Path(frames[-1].filename).name}:{frames[-1].lineno} in {frames[-1].name}"
    _run.clear()
    _write_line(row)


def _total(label, what):
    if not on():
        return
    try:
        stats = json.loads(STATS.read_text(encoding="utf-8")) if STATS.exists() else {}
    except (OSError, ValueError):
        stats = {}
    stats[what] = stats.get(what, 0) + 1
    task = stats.setdefault("by_task", {}).setdefault(label, {})
    task[what] = task.get(what, 0) + 1
    stats["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        ROOT.mkdir(exist_ok=True)
        STATS.write_text(json.dumps(stats, indent=1), encoding="utf-8")
    except OSError as e:
        _said(e)


def _write_line(row):
    if not on():
        return
    try:
        ROOT.mkdir(exist_ok=True)
        with LEDGER.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        _said(e)


_told = []


def _said(e):
    if not _told:
        _told.append(1)
        print(f"  .. the run ledger was not written ({e})")
