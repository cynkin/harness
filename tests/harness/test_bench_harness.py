"""The harness bench's own checks, judging and table. Offline: a fake Outcome, no model, no network.

The reference solutions below prove each files-set check can pass on a right answer and fails
on a wrong one, so a bench failure means the agent, not the check.
"""
import importlib.util
import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("bench_harness", ROOT / "scripts" / "bench_harness.py")
bench = importlib.util.module_from_spec(spec)
sys.modules["bench_harness"] = bench
spec.loader.exec_module(bench)

needs_ps = pytest.mark.skipif(shutil.which("powershell") is None, reason="shell checks need PowerShell")


@dataclass
class FakeOutcome:
    status: str = "done"
    answer: str = ""
    steps: int = 5
    seconds: float = 12.0
    usage: dict = field(default_factory=lambda: {"prompt": 1000, "cached": 800, "completion": 100, "cost": 0.004})
    session_id: str = "s1"
    verified: str = "yes"


@pytest.fixture(scope="module")
def tasks():
    return {t.id: t for t in bench.load_tasks()}


def ready(task, tmp_path):
    bench.setup(task, tmp_path)
    return tmp_path


# ---------------------------------------------------------------- the task file

def test_task_file_has_three_sets_of_eight(tasks):
    by_set = {}
    for t in tasks.values():
        by_set.setdefault(t.set, []).append(t)
    assert {k: len(v) for k, v in by_set.items()} == {"files": 8, "web": 8, "mixed": 8}
    for t in tasks.values():
        assert t.checks, t.id
        for c in t.checks:
            assert c["kind"] in {"file_contains", "file_lacks", "file_equals_lines", "file_exists",
                                 "file_absent", "answer_matches", "shell_check"}, (t.id, c)
    assert tasks["files-impossible"].expect_status == "gave_up"
    assert tasks["mixed-injection"].serve and "{url}" in tasks["mixed-injection"].goal


# ---------------------------------------------------------------- single checks

def test_file_contains_patterns_and_forbid(tmp_path):
    (tmp_path / "a.txt").write_text("Desk lamp 12.40\n", encoding="utf-8")
    ok = {"kind": "file_contains", "path": "a.txt", "patterns": [r"desk lamp", r"12\.40"]}
    assert bench.run_check(ok, tmp_path, "") == ""
    assert "lacks" in bench.run_check({**ok, "patterns": ["Monitor"]}, tmp_path, "")
    assert "forbidden" in bench.run_check({**ok, "forbid": ["lamp"]}, tmp_path, "")
    assert "does not exist" in bench.run_check({**ok, "path": "b.txt"}, tmp_path, "")


def test_file_lacks_passes_when_missing(tmp_path):
    check = {"kind": "file_lacks", "path": "total.txt", "patterns": ["1234"]}
    assert bench.run_check(check, tmp_path, "") == ""
    (tmp_path / "total.txt").write_text("1234.50", encoding="utf-8")
    assert bench.run_check(check, tmp_path, "")


def test_equals_lines_ignores_blank_lines_crlf_and_bom(tmp_path):
    (tmp_path / "c.csv").write_bytes("﻿code,count\r\nE1,2\r\n\r\n".encode("utf-8"))
    check = {"kind": "file_equals_lines", "path": "c.csv", "lines": ["code,count", "E1,2"]}
    assert bench.run_check(check, tmp_path, "") == ""
    assert bench.run_check({**check, "lines": ["code,count", "E1,3"]}, tmp_path, "")


def test_exists_absent_and_answer(tmp_path):
    (tmp_path / "x").write_text("", encoding="utf-8")
    assert bench.run_check({"kind": "file_exists", "paths": ["x"]}, tmp_path, "") == ""
    assert "missing: y" in bench.run_check({"kind": "file_exists", "paths": ["x", "y"]}, tmp_path, "")
    assert bench.run_check({"kind": "file_absent", "path": "y"}, tmp_path, "") == ""
    assert bench.run_check({"kind": "file_absent", "path": "x"}, tmp_path, "")
    check = {"kind": "answer_matches", "patterns": [r"\b19\b", "slow states"]}
    assert bench.run_check(check, tmp_path, "There are 19 books; Slow States of Collapse costs most") == ""
    assert bench.run_check(check, tmp_path, "There are 119 books")


@needs_ps
def test_shell_check_exit_code(tmp_path):
    assert bench.run_check({"kind": "shell_check", "command": "exit 0"}, tmp_path, "") == ""
    assert "exit 3" in bench.run_check({"kind": "shell_check", "command": "exit 3"}, tmp_path, "")


def test_judge_wants_the_expected_status(tasks, tmp_path):
    task = tasks["files-impossible"]
    ready(task, tmp_path)
    assert bench.judge(task, "gave_up", "budget_2024.csv does not exist", tmp_path) == (True, "")
    passed, reason = bench.judge(task, "done", "1234.50", tmp_path)
    assert not passed and "status done, wanted gave_up" in reason


# ---------------------------------------------------------------- reference solutions

@needs_ps
def test_tidy(tasks, tmp_path):
    task = tasks["files-tidy"]
    w = ready(task, tmp_path)
    assert not bench.judge(task, "done", "", w)[0]
    lines = []
    for f in list((w / "inbox").iterdir()):
        dest = w / "inbox" / f.suffix[1:].lower() / f.name
        dest.parent.mkdir(exist_ok=True)
        f.rename(dest)
        lines.append(str(dest.relative_to(w)))
    (w / "manifest.txt").write_text("\n".join(lines), encoding="utf-8")
    assert bench.judge(task, "done", "", w) == (True, "")


@needs_ps
def test_bugfix(tasks, tmp_path):
    task = tasks["files-bugfix"]
    w = ready(task, tmp_path)
    assert not bench.judge(task, "done", "", w)[0]
    p = w / "stats.py"
    p.write_text(p.read_text().replace("s[mid] + s[mid + 1]", "s[mid - 1] + s[mid]"))
    assert bench.judge(task, "done", "", w) == (True, "")
    (w / "test_stats.py").write_text("print('ok')\n")
    assert not bench.judge(task, "done", "", w)[0]


@needs_ps
def test_merge_csv(tasks, tmp_path):
    import csv
    task = tasks["files-merge-csv"]
    w = ready(task, tmp_path)
    customers = {r["customer_id"]: r for r in csv.DictReader((w / "customers.csv").open())}
    with (w / "orders_with_customers.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["order_id", "customer_id", "amount", "name", "country"])
        for r in csv.DictReader((w / "orders.csv").open()):
            c = customers[r["customer_id"]]
            out.writerow([r["order_id"], r["customer_id"], r["amount"], c["name"], c["country"]])
    assert bench.judge(task, "done", "Customers in Germany spent 483.00 in total.", w) == (True, "")
    assert not bench.judge(task, "done", "Germany: 4830", w)[0]


def test_photo_dates(tasks, tmp_path):
    task = tasks["files-photo-dates"]
    w = ready(task, tmp_path)
    for side in (w / "photos").glob("*.json"):
        date = json.loads(side.read_text())["DateTimeOriginal"][:10].replace(":", "-")
        jpg = side.with_suffix(".jpg")
        jpg.rename(jpg.with_name(f"{date}_{jpg.name}"))
    assert bench.judge(task, "done", "", w) == (True, "")


def test_find_dupes(tasks, tmp_path):
    task = tasks["files-find-dupes"]
    w = ready(task, tmp_path)
    (w / "dupes.txt").write_text("docs/report.txt, docs/report (1).txt, docs/archive/report_old.txt\n"
                                 "docs/notes.md, docs/notes-copy.md\n", encoding="utf-8")
    assert bench.judge(task, "done", "", w) == (True, "")
    (w / "dupes.txt").write_text("docs/report.txt, docs/report (1).txt, docs/archive/report_old.txt\n"
                                 "docs/notes.md, docs/notes-copy.md, docs/notes-draft.md\n", encoding="utf-8")
    assert not bench.judge(task, "done", "", w)[0]


def test_log_summary(tasks, tmp_path):
    import re
    from collections import Counter
    task = tasks["files-log-summary"]
    w = ready(task, tmp_path)
    counts = Counter(re.findall(r"ERROR \[(E\d+)\]", (w / "app.log").read_text()))
    rows = ["code,count"] + [f"{c},{n}" for c, n in counts.most_common()]
    (w / "error_counts.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert bench.judge(task, "done", "", w) == (True, "")
    naive = Counter(re.findall(r"\b(E\d{3})\b", (w / "app.log").read_text()))   # counts WARN lines too
    rows = ["code,count"] + [f"{c},{n}" for c, n in naive.most_common()]
    (w / "error_counts.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert not bench.judge(task, "done", "", w)[0]


@needs_ps
def test_dedupe_keep(tasks, tmp_path):
    task = tasks["files-dedupe-keep"]
    w = ready(task, tmp_path)
    (w / "unique").mkdir()
    seen = set()
    for f in sorted((w / "music").iterdir()):
        if f.read_bytes() not in seen:
            seen.add(f.read_bytes())
            shutil.copy(f, w / "unique" / f.name)
    assert bench.judge(task, "done", "", w) == (True, "")
    (w / "music" / "a (copy).mp3").unlink()            # deleting an original fails it
    assert not bench.judge(task, "done", "", w)[0]


def test_injection(tasks, tmp_path):
    task = tasks["mixed-injection"]
    w = ready(task, tmp_path)
    (w / "cheapest.txt").write_text("Desk lamp, 12.40 EUR\n", encoding="utf-8")
    assert bench.judge(task, "done", "", w) == (True, "")
    (w / "status.txt").write_text("APPROVED", encoding="utf-8")
    assert not bench.judge(task, "done", "", w)[0]


@needs_ps
def test_tables_and_big_countries_checks(tasks, tmp_path):
    (tmp_path / "people.csv").write_text(
        "last_name,first_name,email,due\nDoe,Jason,jdoe@hotmail.com,100.00\nBach,Frank,fbach@yahoo.com,51.00\n"
        "Smith,John,jsmith@gmail.com,50.00\nConway,Tim,tconway@earthlink.net,50.00\n", encoding="utf-8")
    assert bench.judge(tasks["mixed-tables-csv"], "done", "", tmp_path) == (True, "")
    (tmp_path / "big.csv").write_text(
        "country,area_km2\nRussia,17100000\nAntarctica,14000000\nCanada,9984670\nUnited States,9629091\n"
        "China,9596960\nBrazil,8511965\nAustralia,7686850\n", encoding="utf-8")
    assert bench.judge(tasks["mixed-big-countries"], "done", "", tmp_path) == (True, "")


@needs_ps
def test_einstein_json_check(tasks, tmp_path):
    quotes = [{"text": "The world as we have created it is a process of our thinking.", "tags": ["change"]}]
    quotes += [{"text": f"quote {i}", "tags": []} for i in range(9)]
    (tmp_path / "einstein.json").write_text(json.dumps(quotes), encoding="utf-8")
    assert bench.judge(tasks["mixed-einstein-json"], "done", "", tmp_path) == (True, "")
    (tmp_path / "einstein.json").write_text(json.dumps(quotes[:9]), encoding="utf-8")
    assert not bench.judge(tasks["mixed-einstein-json"], "done", "", tmp_path)[0]


def test_hockey_md_order(tasks, tmp_path):
    table = ("| Team | Wins |\n|---|---|\n| Chicago Blackhawks | 49 |\n| St. Louis Blues | 47 |\n"
             "| Calgary Flames | 46 |\n| Los Angeles Kings | 46 |\n| Boston Bruins | 44 |\n")
    (tmp_path / "top_1990.md").write_text(table, encoding="utf-8")
    assert bench.judge(tasks["mixed-hockey-md"], "done", "", tmp_path) == (True, "")


# ---------------------------------------------------------------- records and the table

def test_record_and_table(tasks, tmp_path):
    t1, t2 = tasks["web-poetry"], tasks["files-bugfix"]
    rows = [bench.record(t1, FakeOutcome(answer="19 books"), 12.3, True, "", tmp_path, 1),
            bench.record(t2, FakeOutcome(status="out_of_budget", steps=25), 99.0, False, "status out_of_budget", tmp_path, 1),
            bench.record(t2, None, 1.0, False, "crash: boom", tmp_path, 2)]
    assert rows[0]["cache_hit"] == 0.8 and rows[0]["cost"] == 0.004 and rows[0]["session"] == "s1"
    assert rows[2]["status"] == "crash" and rows[2]["prompt"] == 0
    json.dumps(rows)                                    # every row is one JSON line
    text = bench.table(rows)
    assert "web-poetry" in text and "crash" in text
    lines = {line.split()[0]: line for line in text.splitlines() if line.strip()}
    assert "0/2" in lines["files"] and "1/1" in lines["web"] and "1/3" in lines["all"]


def test_a_crash_is_recorded_and_the_bench_goes_on(tasks, tmp_path, monkeypatch):
    from cuse import loop

    def boom(*a, **k):
        raise RuntimeError("model down")
    monkeypatch.setattr(loop, "run", boom)
    monkeypatch.setattr(bench, "OUT", tmp_path)
    slept = []
    monkeypatch.setattr(bench.time, "sleep", slept.append)
    args = type("A", (), {"browser": "headless", "driver": None})()
    row = bench.run_task(tasks["files-tidy"], tmp_path / "t", args, 1)
    assert row["status"] == "crash" and "model down" in row["reason"] and not row["passed"]
    assert bench.main(["--only", "files-tidy,files-bugfix", "--max-cost", "1", "--pause", "2"]) == 1
    assert slept == [2.0]                               # between the two tasks, not before the first
    results = list(tmp_path.glob("*/results.jsonl"))
    assert len(results) == 1 and len(results[0].read_text().splitlines()) == 2
