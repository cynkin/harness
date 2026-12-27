"""Record the gate's verdicts for the fixed set of calls (internal notes, FF-036, "never laxer").

    python scripts/record_gate_verdicts.py --at main      the record: the verdicts of `main`'s gate
    python scripts/record_gate_verdicts.py                after a deliberate loosening: this checkout's

`tests/harness/test_gate_never_laxer.py` fails when a call's verdict is looser (allow < ask < deny) than
the one recorded here for this platform. Re-record only for a loosening that was meant, and say so in
the commit. Each platform keeps its own record (the gate reads paths and shells by platform); one with
none is recorded the first time this runs on it.

`--at REF` judges with the `cuse` of REF, checked out in a temporary git worktree; the set of calls
always comes from this checkout's `tests/harness/gate_verdicts.py`. Only this platform's entry of the
record is written; the others are kept. A call taken out of the set fails the test until it is put
back or the record is written again.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "harness"
RECORD = HARNESS / "fixtures" / "gate_verdicts.json"

CHILD = """
import json, sys
sys.path[:0] = [{root!r}, {harness!r}]
import gate_verdicts as g
cases = g.cases()
out = {{"strict_off": g.judge(cases, False), "strict_on": g.judge(cases, True)}}
open({out!r}, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False))
"""


def _git(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def judge(root: Path) -> dict:
    """{strict_off: {id: verdict}, strict_on: {...}} from the `cuse` in `root`."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "verdicts.json"
        code = CHILD.format(root=str(root), harness=str(HARNESS), out=str(out))
        # -I: nothing from the current folder or the environment comes before `root` on the path.
        subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp, check=True)
        return json.loads(out.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--at", metavar="REF", help="judge with the cuse of this git ref (default: this checkout)")
    args = ap.parse_args(argv)
    sys.path.insert(0, str(HARNESS))
    import gate_verdicts                                              # noqa: E402
    if args.at:
        sha = _git("rev-parse", "--short", args.at)
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree"
            _git("worktree", "add", "--detach", str(tree), sha)
            try:
                got, source = judge(tree), f"{args.at} @ {sha}"
            finally:
                _git("worktree", "remove", "--force", str(tree))
    else:
        got, source = judge(ROOT), f"this checkout ({_git('rev-parse', '--short', 'HEAD')}, uncommitted changes included)"
    record = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.is_file() else {}
    record.setdefault("about", "The gate's verdicts for tests/harness/gate_verdicts.py's calls, per platform. "
                               "Written by scripts/record_gate_verdicts.py; read by test_gate_never_laxer.py.")
    record.setdefault("platforms", {})[gate_verdicts.platform()] = {"from": source, **got}
    RECORD.parent.mkdir(parents=True, exist_ok=True)
    RECORD.write_text(json.dumps(record, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    n = len(got["strict_off"])
    print(f"recorded {n} calls x 2 ({gate_verdicts.platform()}, from {source}) in {RECORD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
