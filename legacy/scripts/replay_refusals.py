"""Every "already tried" refusal in the recorded runs, judged again by the new rule.

    python scripts/replay_refusals.py                     # every run with a bench verdict
    python scripts/replay_refusals.py runs/trajectories/desktop-save-graph-1-*.jsonl

docs/designs/tried-on-this-screen.md: an action is refused as already tried
only when the screen has not moved since it was tried. A rule about refusals is
measured against the whole recorded history before it goes live, not against
the one run that showed the problem. A refusal is a decision whose next prompt
ends with the refusal note, and it would now be allowed when its screen differs
from the screen of every earlier decision with the same action that was carried
out. The trace holds prompts, not fingerprints, so a changed screen description
stands in for a moved screen.
No model, no screen.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
TRIED = "That action was already tried and changed nothing"


def _section(prompt, start, end):
    """The text of `prompt` between two of plan_prompt's headings."""
    head = prompt.find(start)
    if head < 0:
        return ""
    body = prompt[head + len(start):]
    return body[:body.find(end)].strip() if end in body else body.strip()


def screen(prompt):
    return _section(prompt, "CURRENT SCREEN:\n", "\n\nALREADY DONE")


def last_line(prompt):
    lines = _section(prompt, "ALREADY DONE (do not repeat):\n", "\n\nNext action:").splitlines()
    return lines[-1][2:] if lines else ""


def refusals(lines):
    """(n, action, the n it repeats or None, allowed now) for each refusal as already tried."""
    decisions = [d for d in lines if d.get("type") == "decision"]
    refused = {i for i in range(len(decisions) - 1)
               if last_line(decisions[i + 1]["prompt"]).startswith(TRIED)}
    for i in sorted(refused):
        action = f"{decisions[i]['verb']}: {decisions[i]['arg']}"
        earlier = [j for j in range(i) if j not in refused
                   and f"{decisions[j]['verb']}: {decisions[j]['arg']}" == action]
        if not earlier:
            yield decisions[i].get("n", i), action, None, False
            continue
        now = screen(decisions[i]["prompt"])
        moved = all(screen(decisions[j]["prompt"]) != now for j in earlier)
        yield decisions[i].get("n", i), action, decisions[earlier[-1]].get("n", earlier[-1]), moved


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    paths = ([pathlib.Path(a) for a in argv] if argv
             else sorted((ROOT / "runs" / "trajectories").glob("*.jsonl")))
    runs = total = allowed = allowed_passing = 0
    for path in paths:
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                 if line.strip()]
        verdict = next((line["verdict"] for line in lines if line.get("type") == "verdict"), None)
        if verdict is None:
            continue                        # not a bench run: nothing to judge it by
        runs += 1
        for n, action, tried, moved in refusals(lines):
            total += 1
            allowed += moved
            allowed_passing += moved and verdict == "pass"
            why = (f" (the screen differs from [{tried}])" if moved
                   else "" if tried is not None else " (no earlier try recorded)")
            print(f"{path.name}  {verdict}  [{n}] {action[:70]}  refused -> "
                  f"{'allowed' if moved else 'refused'}{why}")
    print(f"{total} refusals as already tried in {runs} judged run(s): {allowed} would now "
          f"be allowed ({allowed_passing} in passing runs)")


if __name__ == "__main__":
    main()
