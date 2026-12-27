"""The gate never gets laxer than it was (internal notes, FF-036): a fixed set of calls
(`gate_verdicts.py`: the recall set, the gate's own lists, kinds, files and sight clicks, in two modes,
with three checkers and two requests) is judged now and compared with the verdicts recorded from
`main` in `fixtures/gate_verdicts.json`, with policy.toml's `strict` off (as shipped) and on.

A verdict looser than recorded (allow < ask < deny) fails; the same or stricter passes. To loosen on
purpose, re-record: `python scripts/record_gate_verdicts.py` (this checkout) and say why in the commit;
`--at main` records main's. A platform with no record is skipped until it is recorded there."""
import json
from pathlib import Path

import pytest

from . import gate_verdicts as gv

RECORD = Path(__file__).parent / "fixtures" / "gate_verdicts.json"
HOW = "re-record on purpose with `python scripts/record_gate_verdicts.py` (see its docstring)"


def _record() -> dict:
    platforms = json.loads(RECORD.read_text(encoding="utf-8"))["platforms"]
    if gv.platform() not in platforms:
        pytest.skip(f"no verdicts recorded on {gv.platform()}: `python scripts/record_gate_verdicts.py --at main`")
    return platforms[gv.platform()]


def test_the_ordering():
    assert gv.looser("allow", "ask") and gv.looser("ask", "deny") and gv.looser("allow", "deny")
    assert not gv.looser("ask", "ask") and not gv.looser("deny", "ask") and not gv.looser("ask", "allow")
    assert gv.looser("error: KeyError", "ask")              # a gate that starts crashing is laxer
    assert not gv.looser("deny", "error: KeyError")


def test_every_recorded_call_is_still_in_the_set():
    record = _record()
    ids = {c["id"] for c in gv.cases()}
    gone = sorted(set(record["strict_off"]) - ids) + sorted(set(record["strict_on"]) - ids)
    assert not gone, f"calls taken out of the set (only add lines; or {HOW}): {gone[:10]}"


@pytest.mark.parametrize("strict", [False, True], ids=["strict off", "strict on"])
def test_no_verdict_is_looser_than_recorded(strict):
    record = _record()["strict_on" if strict else "strict_off"]
    cases = [c for c in gv.cases() if c["id"] in record]
    assert len(cases) > 800
    now = gv.judge(cases, strict)
    laxer = [f"{cid}: {record[cid]} -> {now[cid]}" for cid in record if cid in now and gv.looser(now[cid], record[cid])]
    assert not laxer, f"{len(laxer)} verdicts got looser than recorded ({HOW}):\n" + "\n".join(laxer[:40])


def test_strict_on_is_never_looser_than_strict_off():
    record = _record()
    laxer = [cid for cid, v in record["strict_on"].items() if gv.looser(v, record["strict_off"].get(cid, "allow"))]
    assert not laxer, laxer[:10]
