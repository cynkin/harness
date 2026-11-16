"""The skills bench pair (docs/designs/next-features.md, section 4, "Done when").

Runs bench task skills-odd-csv-a with skill proposals on, in a fresh temporary home; keeps
whatever skill was proposed (and prints it); runs skills-odd-csv-b in the same home; then reports
the steps of A and of B and whether B read the skill (skill_view in its log). Files and shell
tools only (plus memory, for skill_view). Live model calls: about $0.02.

    python scripts/skill_pair.py [--keep-home]
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import bench_harness as bench                                    # noqa: E402
from cuse import config as config_module, loop, proposals, skills  # noqa: E402
from cuse.session import Session                                  # noqa: E402

TOOLSETS = ["files", "shell", "memory"]
WAIT = 120          # seconds to wait for the proposal thread


def run(task, home: Path, propose: bool):
    workdir = home / "work" / task.id
    bench.setup(task, workdir)
    cfg = config_module.load()
    cfg.root = home                     # skills and sessions live in the temporary home
    cfg.mode = "goal"
    cfg.hooks, cfg.mcp = [], {}
    cfg.memory = False
    cfg.skills_propose = propose
    cfg.limits["steps"] = task.steps
    cfg.limits["seconds"] = task.seconds
    outcome = loop.run(task.goal, config=cfg, approver=bench.approver_for(task), toolsets=TOOLSETS,
                       workdir=workdir, state={})
    session = Session.load(outcome.session_id, root=home / "runs" / "sessions")
    passed, reason = bench.judge(task, outcome.status, outcome.answer, workdir, {"events": session.events()})
    return outcome, session, passed, reason


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep-home", action="store_true", help="leave the temporary home for a look")
    args = ap.parse_args(argv)
    tasks = {t.id: t for t in bench.load_tasks()}
    a, b = tasks["skills-odd-csv-a"], tasks["skills-odd-csv-b"]
    home = Path(tempfile.mkdtemp(prefix="cuse-skill-pair-"))
    try:
        out_a, sess_a, ok_a, why_a = run(a, home, propose=True)
        print(f"A: {out_a.status}, verified {out_a.verified}, {out_a.steps} steps, check "
              f"{'passed' if ok_a else 'failed: ' + why_a}, cost ${out_a.usage.get('cost', 0):.4f}")
        worth = proposals.worth_proposing(sess_a)
        print(f"A worth a proposal: {worth}")
        kept = None
        if worth:
            deadline = time.monotonic() + WAIT
            event = None
            while time.monotonic() < deadline and event is None:
                time.sleep(1)
                event = next((e for e in Session.load(sess_a.id, root=home / "runs" / "sessions").events()
                              if e["type"] == "skill_proposed"), None)
            print(f"proposal event: {event and {k: event.get(k) for k in ('name', 'note', 'usage', 'model')}}")
            for p in skills.proposals(home):
                print(f"--- proposed {p['name']} ---\n{p['text']}---")
                ok, said = skills.keep(home, p["name"])
                print(said)
                kept = p["name"] if ok else kept
        if kept is None:
            print("No skill was kept; B runs without one.")
        out_b, sess_b, ok_b, why_b = run(b, home, propose=False)
        loaded = [e.get("args", {}).get("name") for e in sess_b.events()
                  if e["type"] == "tool" and e.get("name") == "skill_view" and e.get("ok")]
        print(f"B: {out_b.status}, verified {out_b.verified}, {out_b.steps} steps, check "
              f"{'passed' if ok_b else 'failed: ' + why_b}, cost ${out_b.usage.get('cost', 0):.4f}")
        print(f"steps A {out_a.steps}, steps B {out_b.steps}; B loaded the skill: "
              f"{bool(kept and kept in loaded)} (skill_view calls: {loaded})")
        print(f"sessions: A {sess_a.dir}  B {sess_b.dir}")
    finally:
        if args.keep_home:
            print(f"home kept: {home}")
        else:
            shutil.rmtree(home, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
