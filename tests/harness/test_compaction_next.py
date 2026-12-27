"""compaction-next.md: the threshold (context.compact_at_pct), side costs that count toward the
spend limit, and pins kept word for word by every compaction."""
from types import SimpleNamespace

import pytest

from cuse import aside, context, limits, loop, spend
from cuse.config import Config
from cuse.session import Session
from cuse.types import Reply, Usage

from .test_context import Helper, call


def config(tmp_path, **lim):
    c = Config(root=tmp_path)
    c.limits.update(lim)
    return c


def make_run(tmp_path, session, cfg, control=None):
    ctx = loop.Context(goal="g", session=session, workdir=tmp_path, config=cfg,
                       state={"control": control if control is not None else {}})
    return loop.Run(ctx, {}, driver=SimpleNamespace(chat=lambda *a, **k: None), checker=None, strong=None,
                    helper=Helper())


def history(tmp_path, steps=10, size=1000, root="s"):
    s = Session.new("g", root=tmp_path / root)
    s.append("system", content="SYS")
    s.append("user", content="Goal: g", turn=1)
    for n in range(steps):
        s.append("assistant", message=call(n, "shell_run"))
        s.append("tool", call_id=f"c{n}", name="shell_run", args={}, content=f"{n}:" + "x" * size, ok=True)
    return s


class PinHelper(Helper):
    """Answers the pin question with `picks`, every other call with a summary."""

    def __init__(self, picks, **kw):
        super().__init__(**kw)
        self.picks = picks

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        if "JSON list of the indexes" in messages[0]["content"]:
            self.asked.append(messages)
            return Reply(str(self.picks), [], Usage(prompt=100, completion=5), {"role": "assistant"}, "helper")
        return super().chat(messages, tools, max_tokens=max_tokens, thinking=thinking)


# ---- 1. the threshold -----------------------------------------------------------------------------

def test_limit_in_catalogue_with_floor_and_ceiling():
    lim = limits.CATALOG["context.compact_at_pct"]
    assert lim.default == 80 and lim.floor == 50 and lim.ceiling == 95 and lim.unit == "percent"
    assert context.threshold(None, 100_000) == 80_000
    with pytest.raises(ValueError):
        limits.check("context.compact_at_pct", 30)


def test_run_compacts_at_the_percent_and_not_below(tmp_path):
    s = history(tmp_path, steps=10, size=1000)              # about 2.9k tokens
    size = context.estimate(s.messages())
    cfg = config(tmp_path, context_tokens=int(size / 0.6), **{"context.compact_at_pct": 70})   # at 60%: under 70%
    run = make_run(tmp_path, s, cfg)
    run.compact()
    assert not any(e["type"] == "compaction" for e in s.events())
    cfg.limits["context.compact_at_pct"] = 50                # now over the threshold
    run.compact()
    assert any(e["type"] == "compaction" for e in s.events())


def test_context_figures_report_threshold(tmp_path):
    s = history(tmp_path, steps=2)
    r = loop.context_figures(s, config(tmp_path, **{"context.compact_at_pct": 60}))
    assert r["compact_at"] == 60 and r["threshold"] == int(r["limit"] * 0.6)
    assert r["pins"] == [] and r["side_costs"] == {"aside": 0.0, "compact": 0.0, "pending": 0.0}


def test_aside_over_threshold_is_trimmed_on_a_copy(tmp_path):
    s = history(tmp_path, steps=20, size=3000)
    log = (s.dir / "events.jsonl").read_bytes()
    full = context.estimate(s.messages())
    cfg = config(tmp_path, context_tokens=full // 2, **{"context.compact_at_pct": 80})
    seen = []

    class Model:
        def chat(self, messages, tools=None, *, max_tokens=None, **_):
            seen.append(messages)
            return Reply("ok", [], Usage(prompt=1, completion=1), {"role": "assistant"}, "")

    aside.ask(s, cfg, "what did you do?", helper=Model())
    sent = seen[0][:-1]
    assert context.estimate(sent) <= context.threshold(cfg, full // 2)
    assert sent[0]["content"] == "SYS" and sent[1]["content"] == "Goal: g"
    assert sent[-1] == s.messages()[-1]                     # the newest kept as it is
    assert (s.dir / "events.jsonl").read_bytes().startswith(log)
    assert [e["type"] for e in s.events()[len(s.events()) - 1:]] == ["usage"]
    assert not list((s.dir).glob("out/*"))                  # nothing saved for the trim


def test_fit_keeps_calls_with_results_and_pins(tmp_path):
    s = history(tmp_path, steps=8, size=2000)
    entries = s.entries()
    pinned = {entries[2][0], entries[3][0]}                 # the first call and its result
    out = context.fit(entries, 1500, pinned)
    roles = [m["role"] for m in out]
    for i, r in enumerate(roles):                           # no orphan result
        if r == "tool":
            assert roles[i - 1] in ("assistant", "tool")
    assert entries[3][1]["content"] in [m["content"] for m in out]


# ---- 2. side costs ----------------------------------------------------------------------------------

def test_usage_events_count_into_the_next_run_and_not_messages(tmp_path):
    s = history(tmp_path, steps=2)
    before = s.messages()
    spend.charge(s, "aside", Usage(prompt=100, completion=10), 0.5)
    spend.charge(s, "compact", Usage(prompt=50), 0.25)
    assert s.messages() == before
    usage, cost = spend.pending(s)
    assert (usage.prompt, usage.completion, cost) == (150, 10, 0.75)
    run = make_run(tmp_path, s, config(tmp_path))
    assert run.cost == 0.75 and run.usage.prompt == 150
    s.append("end", status="done", answer="", steps=0, seconds=0, usage={}, verified="")
    assert spend.pending(s) == (Usage(), 0.0)               # counted once: the next run starts clean


def test_refused_at_the_spend_limit(tmp_path):
    s = history(tmp_path, steps=2)
    cfg = config(tmp_path, cost=1.0, limit_by="cost")
    spend.charge(s, "aside", Usage(prompt=1), 1.0)
    line = spend.refusal(s, cfg)
    assert "spend limit" in line and "$1.00 of $1.00" in line
    with pytest.raises(aside.SpendLimit):
        aside.ask(s, cfg, "q", helper=Helper())
    s2 = history(tmp_path, steps=2, root="s2")
    assert spend.refusal(s2, cfg) == ""


def test_live_run_aside_adds_to_run_usage(tmp_path):
    s = history(tmp_path, steps=2)
    control = {}
    run = make_run(tmp_path, s, config(tmp_path), control)
    assert spend.live_run(control) is run
    aside.ask(s, None, "q", helper=Helper(), run=run)
    assert run.usage.prompt == 500 and run.calls == 1
    event = s.events()[-1]
    assert event["type"] == "usage" and event["run"] is True
    assert spend.pending(s) == (Usage(), 0.0)               # the live run counted it already
    run.end("done")
    assert "run" not in control


def test_compact_now_charges_a_usage_event(tmp_path):
    s = history(tmp_path, steps=20)
    loop.compact_now(s, config(tmp_path), helper=Helper())
    usage = [e for e in s.events() if e["type"] == "usage"]
    assert len(usage) == 1 and usage[0]["source"] == "compact" and usage[0]["usage"]["prompt"] == 500


# ---- 3. pins ------------------------------------------------------------------------------------------

def test_pins_survive_stage_1_stage_2_and_a_later_compaction(tmp_path):
    s = history(tmp_path, steps=20, size=9000)
    entries = s.entries()
    idx = next(i for i, (_, m) in enumerate([e for e in entries if e[1]["role"] != "system"])
               if m["role"] == "tool" and m["content"].startswith("2:"))
    helper = PinHelper([idx])
    r = loop.compact_now(s, config(tmp_path), keep="the third result", helper=helper)
    assert r["pinned"] == 1 and r["stage"] == 2
    group = s.pins()[0]
    assert len(group) == 2                                 # the call and its result together
    full = next(e["content"] for e in s.events() if e["type"] == "tool" and e["content"].startswith("2:"))
    msgs = s.messages()
    assert full in [m.get("content") for m in msgs]         # word for word, inside the summarised range
    ev = [e for e in s.events() if e["type"] == "compaction" and e.get("stage") == 2][-1]
    assert ev["kept"] == group
    assert "the third result" in helper.asked[-1][0]["content"]          # the summary still gets the words
    assert "tool: 2:" not in helper.asked[-1][1]["content"]                # not summarised
    assert "tool: 3:" in helper.asked[-1][1]["content"]
    stage1 = [e for e in s.events() if e["type"] == "compaction" and e.get("stage") == 1]
    assert stage1 and all(str(seq) not in (e.get("stubs") or {}) for e in stage1 for seq in group)
    # A later auto-compaction, after more history: the pin is still there.
    for n in range(20, 40):
        s.append("assistant", message=call(n, "shell_run"))
        s.append("tool", call_id=f"c{n}", name="shell_run", args={}, content=f"{n}:" + "y" * 9000, ok=True)
    context.compact(s, limit=1000, helper=Helper())
    assert full in [m.get("content") for m in s.messages()]
    assert [m["role"] for m in s.messages()].count("tool") >= 1
    with pytest.raises(ValueError, match="pinned"):
        context.drop(s, group[1])


def test_unpin_lets_a_later_compaction_fold_it(tmp_path):
    s = history(tmp_path, steps=20, size=9000)
    group = context.groups(s, [s.entries()[5][0]])[0]
    context.pin(s, [group], "x")
    context.compact(s, limit=1000, helper=Helper())
    pinned_text = next(e["content"] for e in s.events() if e["seq"] == group[-1])
    assert pinned_text in [m.get("content") for m in s.messages()]
    context.unpin(s, group[0])
    assert s.pins() == []
    assert pinned_text in [m.get("content") for m in s.messages()]     # unpin alone changes nothing
    for n in range(20, 40):
        s.append("assistant", message=call(n, "shell_run"))
        s.append("tool", call_id=f"c{n}", name="shell_run", args={}, content=f"{n}:" + "y" * 9000, ok=True)
    context.compact(s, limit=1000, helper=Helper())
    assert pinned_text not in [m.get("content") for m in s.messages()]
    with pytest.raises(ValueError):
        context.unpin(s, group[0])


def test_pins_over_the_threshold_are_reported(tmp_path):
    s = history(tmp_path, steps=20, size=9000)
    groups = context.groups(s, [seq for seq, m in s.entries() if m["role"] == "tool"][:6])
    context.pin(s, groups, "x")
    cfg = config(tmp_path, context_tokens=4000, **{"context.compact_at_pct": 50})
    r = loop.compact_now(s, cfg, helper=Helper())
    assert r["pins_over"] > r["threshold"] == 2000 and r["stage"] >= 1


def test_pins_listed_in_context_figures(tmp_path):
    s = history(tmp_path, steps=4)
    context.pin(s, context.groups(s, [s.entries()[3][0]]), "x")
    pins = loop.context_figures(s, config(tmp_path))["pins"]
    assert len(pins) == 1 and pins[0]["tokens"] > 0 and pins[0]["seqs"] == s.pins()[0]


def test_bad_pin_answer_pins_nothing(tmp_path):
    s = history(tmp_path, steps=4)

    class Odd(Helper):
        def chat(self, messages, tools=None, **_):
            return Reply("I think message three", [], Usage(prompt=1), {"role": "assistant"}, "")
    assert context.choose_pins(s, Odd(), "three") == []


def test_cli_compact_at_pins_and_unpin(tmp_path, monkeypatch):
    from cuse.tui import commands
    saved = {}
    monkeypatch.setattr("cuse.settings_api.limit_set", lambda cfg, k, v: saved.update({k: v}) or {"key": k, "value": v})
    s = history(tmp_path, steps=4)
    said = []
    conv = SimpleNamespace(session=s, cfg=config(tmp_path), running=False, _run=None,
                           say=lambda text, style=None, indent=2: said.append(str(text)))
    commands.dispatch(conv, "/context compact-at 70")
    assert saved == {"context.compact_at_pct": 70} and "70%" in said[-1]
    commands.dispatch(conv, "/context compact-at 20")
    assert "50" in said[-1]
    commands.dispatch(conv, "/pins")
    assert "Nothing is pinned" in said[-1]
    context.pin(s, context.groups(s, [s.entries()[3][0]]), "x")
    commands.dispatch(conv, "/pins")
    assert said[-1].startswith("1 ")
    commands.dispatch(conv, "/unpin 1")
    assert s.pins() == [] and "Unpinned" in said[-1]
    limits.set_current(None)


# ---- the Opus review of 0dff3a3 ---------------------------------------------------------------------

def _more(s, start, stop, size=500):
    for n in range(start, stop):
        s.append("assistant", message=call(n, "shell_run"))
        s.append("tool", call_id=f"c{n}", name="shell_run", args={}, content=f"{n}:" + "y" * size, ok=True)


def test_a_pin_on_a_summarys_first_message_keeps_the_old_summary(tmp_path):
    s = history(tmp_path, steps=20, size=500)
    first = [seq for seq, m in s.entries() if m["role"] == "assistant"][0]
    context.pin(s, context.groups(s, [first]), "keep first")
    context.compact(s, limit=0, helper=Helper(answer="FIRST SUMMARY"))
    ev1 = [e for e in s.events() if e["type"] == "compaction" and e.get("summary")][-1]
    assert ev1["covers"][0] == first and ev1["kept"] == sorted(set(ev1["kept"]))
    _more(s, 20, 40)
    h = Helper(answer="SECOND SUMMARY")
    context.compact(s, limit=0, helper=h)
    ev2 = [e for e in s.events() if e["type"] == "compaction" and e.get("summary")][-1]
    assert "FIRST SUMMARY" in h.asked[-1][1]["content"]           # the old summary was folded in
    assert len(ev2["kept"]) == len(set(ev2["kept"])) == 2          # no duplicates
    texts = [m.get("content") for m in s.messages()]
    assert any("SECOND SUMMARY" in (t or "") for t in texts)
    assert not any("FIRST SUMMARY" in (t or "") for t in texts)
    pinned_result = next(e["content"] for e in s.events() if e["seq"] == ev2["kept"][1])
    assert pinned_result in texts


def test_summary_rows_cannot_be_pinned(tmp_path):
    s = history(tmp_path, steps=20, size=500)
    context.compact(s, limit=0, helper=Helper(answer="A SUMMARY"))
    rows = [m for seq, m, real in s.rows() if real and m.get("role") != "system"]
    assert not any("A SUMMARY" in (m.get("content") or "") for m in rows)
    every = list(range(len(s.entries())))
    chosen = context.choose_pins(s, PinHelper(every), "everything")
    summary_seq = next(seq for seq, m in s.entries() if "A SUMMARY" in (m.get("content") or ""))
    first_real = {seq for seq, _, real in s.rows() if real}
    assert all(seq in first_real for g in chosen for seq in g)
    assert context.choose_pins(s, PinHelper([True]), "x") == []    # a bool is not an index
    assert summary_seq is not None


def test_a_pick_of_everything_is_capped_at_half_the_threshold(tmp_path):
    s = history(tmp_path, steps=40, size=2000)
    cfg = config(tmp_path, context_tokens=20_000, **{"context.compact_at_pct": 80})    # threshold 16k
    every = list(range(len(s.entries())))
    r = loop.compact_now(s, cfg, keep="all of it", helper=PinHelper(every))
    assert r["pins_left"] > 0 and r["pinned"] > 0
    assert context.pinned_tokens(s) <= r["threshold"] // 2
    assert r["stage"] == 2 and r["after"] < r["before"]           # the rest still folds
    assert "pins_over" not in r


def test_unpin_does_not_bring_an_old_stub_back(tmp_path):
    s = history(tmp_path, steps=6, size=3000)
    seq = next(q for q, m in s.entries() if m["role"] == "tool")
    context.drop(s, seq)
    stub = dict(s.entries())[seq]["content"]
    context.pin(s, context.groups(s, [seq]), "x")
    full = next(e["content"] for e in s.events() if e["seq"] == seq)
    assert dict(s.entries())[seq]["content"] == full
    context.unpin(s, seq)
    assert dict(s.entries())[seq]["content"] == full               # waits for the next compaction
    assert seq not in s.stubbed() and stub != full                 # a later stage 1 may stub it again
