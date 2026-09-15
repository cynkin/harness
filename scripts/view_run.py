"""Read a recorded run as a page: every decision, what came of it, and every reflection.

    python scripts/view_run.py runs/trajectories/popup-graph-0-1789414924.jsonl
    python scripts/view_run.py --latest 5          # the five newest runs, with an index

Writes runs/views/<run>.html (and runs/views/index.html for more than one) and
prints where. Open it in a browser. Offline: it reads files, nothing else.

A run log says what happened; this shows why. Each decision carries the exact
prompt the planner was shown, so a wrong turn can be read against what the
planner could see at that moment — the step it was on, the screen description,
the notes the engine had written. That is observability for an agent: not
metrics, but the inputs behind each choice, laid out in order.
"""
import argparse
import html
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
TRAJECTORIES = ROOT / "runs" / "trajectories"
VIEWS = ROOT / "runs" / "views"

STYLE = """
:root { --bg:#fbfaf7; --card:#fff; --ink:#1d1d1f; --muted:#6b6b70; --line:#e4e2dc;
  --progress:#1f7a4d; --dead:#b3261e; --neutral:#8a8a90; --reflect:#9a6700; --code:#f3f1ec; }
@media (prefers-color-scheme: dark) { :root { --bg:#161618; --card:#1f1f22; --ink:#ececef;
  --muted:#9b9ba3; --line:#2e2e33; --progress:#5cc38f; --dead:#ff8a80; --neutral:#8d8d95;
  --reflect:#e0b252; --code:#26262a; } }
body { background:var(--bg); color:var(--ink); font:15px/1.5 system-ui, sans-serif;
  margin:0 auto; max-width:980px; padding:28px 20px 60px; }
h1 { font-size:20px; margin:0 0 4px; } .muted { color:var(--muted); }
.summary { background:var(--card); border:1px solid var(--line); border-radius:10px;
  padding:14px 18px; margin:14px 0 22px; }
.summary ol, .summary ul { margin:6px 0 0; padding-left:22px; }
.badge { display:inline-block; font-size:12px; font-weight:600; padding:1px 8px;
  border-radius:99px; border:1px solid currentColor; }
.pass, .progress { color:var(--progress); } .fail, .dead { color:var(--dead); }
.neutral { color:var(--neutral); } .reflection-badge { color:var(--reflect); }
.card { background:var(--card); border:1px solid var(--line); border-left:4px solid var(--neutral);
  border-radius:8px; padding:10px 14px; margin:8px 0; }
.card.progress { border-left-color:var(--progress); } .card.dead { border-left-color:var(--dead); }
.card.reflection { border-left-color:var(--reflect); }
.card .head { display:flex; gap:10px; align-items:baseline; flex-wrap:wrap; color:var(--ink); }
.action { font-family:ui-monospace, Consolas, monospace; font-size:14px; overflow-wrap:anywhere; }
.step { font-size:13px; color:var(--muted); margin-top:2px; }
details { margin-top:6px; } summary { cursor:pointer; color:var(--muted); font-size:13px; }
pre { background:var(--code); border-radius:6px; padding:10px; overflow-x:auto;
  white-space:pre-wrap; font-size:12.5px; margin:6px 0 0; }
table { border-collapse:collapse; width:100%; } td, th { text-align:left; padding:6px 8px;
  border-bottom:1px solid var(--line); } a { color:inherit; }
"""

OUTCOME_CLASS = {"progress": "progress", "dead end": "dead", "neutral": "neutral"}


def load(path):
    """(records in order, end line or {}, verdict line or {}) from a recorded run."""
    records, end, verdict = [], {}, {}
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = record.get("type")
        if kind in ("decision", "reflection"):
            records.append(record)
        elif kind == "end":
            end = record
        elif kind == "verdict":
            verdict = record
    return records, end, verdict


def _e(text):
    return html.escape(str(text if text is not None else ""))


def _card(record):
    if record["type"] == "reflection":
        said = (f"<div><b>Problem:</b> {_e(record.get('problem'))}</div>"
                f"<div><b>Instead:</b> {_e(record.get('next'))}</div>"
                if record.get("next") else "<div class='muted'>(no usable answer)</div>")
        return (f"<div class='card reflection'><div class='head'>"
                f"<span class='badge reflection-badge'>reflection</span>"
                f"<span class='muted'>before decision {_e(record.get('n'))}</span></div>"
                f"<div class='step'>on: {_e(record.get('step'))}</div>{said}"
                f"<details><summary>what reflection was shown</summary>"
                f"<pre>{_e(record.get('prompt'))}</pre></details></div>")
    outcome = record.get("outcome") or "neutral"
    css = OUTCOME_CLASS.get(outcome, "neutral")
    excluded = (f" <span class='muted'>(not allowed: {_e(', '.join(record['excluded']))})</span>"
                if record.get("excluded") else "")
    return (f"<div class='card {css}'><div class='head'>"
            f"<span class='muted'>[{_e(record.get('n'))}]</span>"
            f"<span class='action'>{_e(record.get('verb'))}: {_e(record.get('arg'))}</span>"
            f"<span class='badge {css}'>{_e(outcome)}</span>{excluded}</div>"
            f"<div class='step'>step: {_e(record.get('step'))}</div>"
            f"<details><summary>what the planner was shown</summary>"
            f"<pre>{_e(record.get('prompt'))}</pre></details></div>")


def render(path):
    """One recorded run as a complete HTML page."""
    records, end, verdict = load(path)
    name = pathlib.Path(path).stem
    decisions = [r for r in records if r["type"] == "decision"]
    counts = {k: sum(1 for d in decisions if (d.get("outcome") or "neutral") == k)
              for k in ("progress", "dead end", "neutral")}
    judged = verdict.get("verdict")
    badge = f"<span class='badge {'pass' if judged == 'pass' else 'fail'}'>{_e(judged)}</span>" \
        if judged else "<span class='muted'>not judged</span>"
    steps = "".join(f"<li>{_e(s)}</li>" for s in end.get("subgoals") or [])
    unmet = "".join(f"<li>{_e(s)}</li>" for s in end.get("unmet") or [])
    lessons = "".join(f"<li>{_e(s)}</li>" for s in end.get("lessons") or [])
    how = end.get("result") or end.get("stopped") or ("unfinished" if end else "no end line")
    summary = (f"<div class='summary'><div><b>Goal:</b> {_e(end.get('goal'))}</div>"
               f"<div><b>Verdict:</b> {badge} &nbsp; <b>Ended:</b> {_e(how)}</div>"
               f"<div class='muted'>{len(decisions)} decisions: {counts['progress']} progress, "
               f"{counts['dead end']} dead end, {counts['neutral']} neutral; "
               f"{len(records) - len(decisions)} reflections</div>"
               + (f"<div><b>Plan</b><ol>{steps}</ol></div>" if steps else "")
               + (f"<div><b>Not done</b><ul>{unmet}</ul></div>" if unmet else "")
               + (f"<div><b>Lessons from earlier runs</b><ul>{lessons}</ul></div>"
                  if lessons else "") + "</div>")
    body = "".join(_card(r) for r in records) or "<p class='muted'>No decisions recorded.</p>"
    return (f"<!doctype html><html><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{_e(name)}</title><style>{STYLE}</style></head><body>"
            f"<h1>{_e(name)}</h1><div class='muted'>{_e(path)}</div>{summary}{body}"
            f"</body></html>")


def render_index(paths):
    rows = []
    for path in paths:
        records, end, verdict = load(path)
        judged = verdict.get("verdict")
        css = "pass" if judged == "pass" else "fail" if judged else "muted"
        decisions = sum(1 for r in records if r["type"] == "decision")
        rows.append(f"<tr><td><a href='{_e(path.stem)}.html'>{_e(path.stem)}</a></td>"
                    f"<td class='{css}'>{_e(judged or 'not judged')}</td>"
                    f"<td>{decisions}</td><td>{_e(end.get('goal'))}</td></tr>")
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>Runs</title>"
            f"<style>{STYLE}</style></head><body><h1>Recorded runs</h1>"
            f"<table><tr><th>Run</th><th>Verdict</th><th>Decisions</th><th>Goal</th></tr>"
            f"{''.join(rows)}</table></body></html>")


def main(argv=None):
    p = argparse.ArgumentParser(description="Turn recorded runs into pages to read.")
    p.add_argument("paths", nargs="*", type=pathlib.Path, help="runs/trajectories/*.jsonl files")
    p.add_argument("--latest", type=int, help="view the N newest recorded runs")
    args = p.parse_args(argv)
    paths = list(args.paths)
    if args.latest:
        paths += sorted(TRAJECTORIES.glob("*.jsonl"), key=lambda f: f.stat().st_mtime,
                        reverse=True)[:args.latest]
    if not paths:
        p.error("give a recorded run, or --latest N")
    VIEWS.mkdir(parents=True, exist_ok=True)
    for path in paths:
        out = VIEWS / f"{path.stem}.html"
        out.write_text(render(path), encoding="utf-8")
        print(out)
    if len(paths) > 1:
        index = VIEWS / "index.html"
        index.write_text(render_index(paths), encoding="utf-8")
        print(index)


if __name__ == "__main__":
    sys.exit(main())
