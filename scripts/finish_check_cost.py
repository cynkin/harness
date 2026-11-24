"""What the checked finish costs: for every run with a review, the tokens and dollars of the run's
own model calls against the rest of the end total (the acceptance list, the quick pass and the
review), from runs/sessions/*/events.jsonl. Read-only.

    python scripts/finish_check_cost.py [--root runs/sessions] [--since 20261123]
"""
import argparse
import json
import statistics
from pathlib import Path

KEYS = ("prompt", "cached", "completion")


def load(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def one(folder: Path):
    events = load(folder / "events.jsonl")
    end = next((e for e in reversed(events) if e.get("type") == "end" and e.get("usage")), None)
    if not end:
        return None
    total = end["usage"]
    driver = {k: 0 for k in KEYS}
    for e in events:
        if e.get("type") == "assistant" and isinstance(e.get("usage"), dict):
            for k in KEYS:
                driver[k] += int(e["usage"].get(k) or 0)
    reviews = sorted((folder / "review").glob("*/events.jsonl"))
    verdicts = [x for r in reviews for x in load(r) if x.get("type") == "review_verdict"]
    return {"total": {k: int(total.get(k) or 0) for k in KEYS}, "driver": driver,
            "cost": float(total.get("cost") or 0), "reviews": len(reviews),
            "quick": sum(1 for v in verdicts if v.get("quick")),
            "forked": sum(1 for v in verdicts if v.get("forked")),
            "status": end.get("status")}


def price(u: dict, p: dict) -> float:
    fresh = max(0, u["prompt"] - u["cached"])
    return (u["cached"] * p["hit"] + fresh * p["miss"] + u["completion"] * p["out"]) / 1e6


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="runs/sessions")
    ap.add_argument("--since", default="")
    # DeepSeek list prices per million tokens; only the share matters, so exact prices are not needed.
    ap.add_argument("--hit", type=float, default=0.028)
    ap.add_argument("--miss", type=float, default=0.28)
    ap.add_argument("--out", type=float, default=0.42)
    a = ap.parse_args()
    p = {"hit": a.hit, "miss": a.miss, "out": a.out}
    rows = []
    for folder in sorted(Path(a.root).iterdir()):
        if folder.name < a.since or not (folder / "review").is_dir():
            continue
        r = one(folder)
        if r:
            rows.append(r)
    if not rows:
        print("no reviewed runs")
        return
    share_tok, share_cost, extra_tok, extra_cost = [], [], [], []
    for r in rows:
        rest = {k: max(0, r["total"][k] - r["driver"][k]) for k in KEYS}
        t_all = r["total"]["prompt"] + r["total"]["completion"]
        t_rest = rest["prompt"] + rest["completion"]
        c_all, c_rest = price(r["total"], p), price(rest, p)
        share_tok.append(t_rest / t_all if t_all else 0)
        share_cost.append(c_rest / c_all if c_all else 0)
        extra_tok.append(t_rest)
        extra_cost.append(c_rest)
    print(f"reviewed runs: {len(rows)}  (quick pass only: {sum(1 for r in rows if r['quick'] and not r['forked'])}, "
          f"forked review: {sum(1 for r in rows if r['forked'])}, more than one review: "
          f"{sum(1 for r in rows if r['reviews'] > 1)})")
    print(f"checking tokens per run: median {statistics.median(extra_tok):,.0f}, mean {statistics.mean(extra_tok):,.0f}")
    print(f"share of the run's tokens: median {statistics.median(share_tok):.0%}, mean {statistics.mean(share_tok):.0%}")
    print(f"checking cost per run at the prices given: median ${statistics.median(extra_cost):.4f}, "
          f"mean ${statistics.mean(extra_cost):.4f}")
    print(f"share of the run's cost: median {statistics.median(share_cost):.0%}, mean {statistics.mean(share_cost):.0%}")
    print("(the rest = end total minus the driver's own replies: acceptance list, quick pass, review, "
          "and any other side call)")


if __name__ == "__main__":
    main()
