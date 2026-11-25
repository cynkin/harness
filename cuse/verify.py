"""The finish check: does the answer meet the goal?

"Done" is not the driver's say-so. The checker role gets the goal, the answer, the evidence,
the plan and notes, and a fresh read of the surface the run last touched. Jev answers first
with a probability and no words; its "no" counts only when it is confident, and even then a
chat model must agree and say in one sentence what is missing, which is what the driver is
told. A refusal with no reason only sends the driver hunting, so there is none. When no
checker can be reached the run is accepted as "unverified" rather than held hostage by an
outage; the outcome records that.

What it is shown is evidence the run cannot talk its way around: the head and tail of a file
the goal names (or a plain "not found"), else the tool results that hold the answer's values.
Every part is capped so the whole question stays under QUESTION_CHARS; a long answer or page
never pushes the rest out.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import limits
from .tools.core import render_plan
from .types import Context

try:
    from .llm import ProviderError
except Exception:                       # cuse.llm not there (yet): a stand-in with the same meaning
    class ProviderError(Exception):
        """Every model in a chain failed."""

CAPS = {"goal": 600, "background": 300, "answer": 1500, "evidence": 1200, "plan": 500, "notes": 500, "earlier": 300}
FILE_HEAD, FILE_TAIL = 600, 300         # of one file the goal names
QUESTION = ("Do the answer and the evidence satisfy what the goal asked, given the facts? Say yes "
            "unless something the goal asked for is concretely missing from the answer, or a value "
            "in it is contradicted by the tool results, files or surface shown. The evidence is the "
            "run's own claim, not proof.")
RECHECK = ("An earlier check refused this answer for the reason under 'Earlier refusal'. Do the "
           "answer and the evidence now satisfy what the goal asked, given the facts? Say no only "
           "if something concrete is still missing, or contradicted by the tool results, files or "
           "surface shown, and name it.")
UNVERIFIED = "unverified"

_KEYS = {"SURFACE_CHARS": "verify.surface_chars", "QUESTION_CHARS": "verify.question_chars", "FILES": "verify.files",
         "RESULT_CHARS": "verify.result_chars", "RESULTS": "verify.results", "SNIPPET": "verify.snippet",
         "JEV_NO": "verify.jev_no"}


def __getattr__(name):
    """The caps are limits (Settings > Limits); `verify.JEV_NO` and the others give the value now."""
    if name in _KEYS:
        return limits.get(None, _KEYS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
NO_REASON = ("the checker is sure the goal is not met but gave no reason: compare the answer with "
             "every part of the goal")
# A name like report.csv; web addresses (example.com) are not files.
FILE_NAME = re.compile(r"(?<![\w./\\-])[\w-]{2,}(?:\.[\w-]+)*\.([A-Za-z][A-Za-z0-9]{0,4})\b(?![./\\]\w)")
DOMAINS = {"com", "org", "net", "io", "gov", "edu", "uk", "de", "in", "co", "ai", "dev", "app", "info",
           "example", "html", "htm", "php", "aspx"}


def _cap(text, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[:n] + " ...(cut)"


def _file_names(goal: str) -> list[str]:
    """Names in the goal that look like files (books.csv), not web addresses."""
    names = []
    for m in FILE_NAME.finditer(goal):
        name = m.group(0)
        if m.group(1).lower() not in DOMAINS and name not in names:
            names.append(name)
    return names


def _show(p: Path) -> str:
    data = p.read_bytes()
    if b"\0" in data[:4096]:
        return f"{p} (a binary file, {len(data):,} bytes)"
    text = data.decode("utf-8", errors="replace")
    lines = text.count("\n") + (not text.endswith("\n"))
    if len(text) <= FILE_HEAD + FILE_TAIL:
        return f"{p} ({len(data):,} bytes, {lines} lines):\n{text}"
    return (f"{p} ({len(data):,} bytes, {lines} lines), its head:\n{text[:FILE_HEAD]}\n...\nits end:\n"
            f"{text[-FILE_TAIL:]}")


def _named_files(goal: str, answer: str, ctx: Context) -> list[str]:
    """Each file the goal names, as it is now: found among the files this run read or wrote,
    in the working folder, or at a path the answer gives (a script may have written it). A
    named file found nowhere is said to be missing: an answer cannot claim it into being."""
    seen = [Path(p) for p in sorted(ctx.state.get("files_read") or ())]
    low = goal.lower()
    names = _file_names(goal) + [p.name for p in seen if p.name and p.name.lower() in low]
    out, done = [], set()
    for name in names:
        if len(out) >= limits.get(ctx.config, 'verify.files') or name.lower() in done:
            continue
        done.add(name.lower())
        places = [p for p in seen if p.name.lower() == name.lower()] + [Path(ctx.workdir) / name]
        places += [Path(m) for m in re.findall(r"[A-Za-z]:\\[^\s`'\"*?<>|]*?" + re.escape(name), answer)]
        found = next((p for p in places if p.is_file()), None)
        try:
            out.append(_show(found) if found else
                       f"{name}: not found in the working folder ({ctx.workdir}), among the files this "
                       f"run touched, or at a path the answer gives.")
        except OSError:
            continue
    return out


def _values(answer: str) -> set[str]:
    """What an answer could be caught out on: numbers and capitalised names."""
    nums = {n.strip(",.") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", answer)}
    names = set(re.findall(r"\b[A-Z][\w'.-]+(?: [A-Z][\w'.-]+)+", answer))
    return {v for v in nums | names if len(v) >= 2}


def _has(value: str, text: str) -> bool:
    """`value` stands on its own in `text`: 10 is not found in 100 or 10.69."""
    return re.search(r"(?<![\w.])" + re.escape(value) + r"(?!\w|\.\d)", text) is not None


def _snippets(text: str, values: set[str]) -> str:
    """The parts of a long result around the values it holds, joined; touching spans merge."""
    spans = []
    for v in values:
        if m := re.search(r"(?<![\w.])" + re.escape(v) + r"(?!\w|\.\d)", text):
            spans.append((max(m.start() - limits.get(None, 'verify.snippet'), 0), min(m.end() + limits.get(None, 'verify.snippet'), len(text))))
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return " ... ".join(" ".join(text[a:b].split()) for a, b in merged)


def _results(goal: str, answer: str, ctx: Context) -> list[str]:
    """The tool results that hold most of the answer's values (a long one shown around those
    values), else the last few, then the answer's values that no result holds. Only the latest
    results would miss a count read twenty steps ago."""
    session = getattr(ctx, "session", None)
    try:
        events = session.events() if session is not None else []
    except Exception:
        return []
    tools = [e for e in events if e.get("type") == "tool"
             and e.get("name") not in ("finish", "update_plan", "note")]
    texts = [str(e.get("content") or "") for e in tools]
    values = _values(answer)
    hits = []
    for n, text in enumerate(texts):
        found = {v for v in values if _has(v, text)}
        if found:
            hits.append((len(found), n, found))
    if hits:
        best = sorted(sorted(hits, key=lambda h: (-h[0], -h[1]))[:limits.get(ctx.config, 'verify.results')], key=lambda h: h[1])
        chosen = [(tools[n], texts[n] if len(texts[n]) <= limits.get(ctx.config, 'verify.result_chars') else _snippets(texts[n], found))
                  for _, n, found in best]
    else:
        chosen = [(e, text) for e, text in zip(tools[-limits.get(ctx.config, 'verify.results'):], texts[-limits.get(ctx.config, 'verify.results'):])]
    out = [f"{e.get('name')}({_cap(json.dumps(e.get('args') or {}, ensure_ascii=False), 120)}) -> "
           f"{'ok' if e.get('ok', True) else 'failed'}: {_cap(text, limits.get(ctx.config, 'verify.result_chars'))}" for e, text in chosen]
    seen = "\n".join(texts + [goal] + list(ctx.state.get("notes") or []))
    # Numbers only: a capitalised run of words is as often a sentence's start as a name.
    if tools and (unseen := sorted(v for v in values if v[0].isdigit() and not _has(v, seen))):
        out.append("Values in the answer that no tool result holds as written (a sum or a "
                   "reformatted value may be fine): " + _cap(", ".join(unseen), 300))
    return out


def facts(goal: str, answer: str, evidence: str, ctx: Context, earlier: str = "",
          background: str = "") -> str:
    """What the checker is shown, as plain text, under QUESTION_CHARS with the question.
    `background`: in a follow-up, the conversation's first goal; `goal` is then the latest
    request, which is what the answer is judged against."""
    parts = [f"Goal: {_cap(goal, CAPS['goal'])}"]
    if background:
        parts = [f"Earlier in this conversation (background only, already handled): "
                 f"{_cap(background, CAPS['background'])}",
                 f"Goal (the person's latest request, the one to judge): {_cap(goal, CAPS['goal'])}"]
    parts += [f"Answer: {_cap(answer, CAPS['answer'])}",
             f"Evidence: {_cap(evidence, CAPS['evidence']) or '(none given)'}"]
    if earlier:
        parts.append(f"Earlier refusal: {_cap(earlier, CAPS['earlier'])}")
    if ctx.state.get("plan"):
        parts.append("Plan:\n" + _cap(render_plan(ctx.state["plan"]), CAPS["plan"]))
    if ctx.state.get("notes"):
        parts.append("Notes:\n" + _cap("\n".join(f"- {n}" for n in ctx.state["notes"]), CAPS["notes"]))
    if files := _named_files(f"{goal}\n{background}" if background else goal, answer, ctx):
        parts.append("Files the goal names, as they are now:\n" + "\n\n".join(files))
    elif results := _results(goal, answer, ctx):
        parts.append("Tool results of this run (the parts that hold the answer's values):\n" + "\n".join(results))
    read = ctx.state.get("surface_read")
    budget = limits.get(ctx.config, 'verify.question_chars') - len(QUESTION) - len("\n\n".join(parts)) - 40
    if read and budget > 200:
        try:
            surface = str(read() or "")
        except Exception as e:          # a closed tab, a gone window: say so, do not fail the check
            surface = f"(could not be read: {type(e).__name__}: {e})"
        parts.append("Surface now:\n" + _cap(surface, min(limits.get(ctx.config, 'verify.surface_chars'), budget)))
    text = "\n\n".join(parts)
    return _cap(text, limits.get(ctx.config, 'verify.question_chars') - len(QUESTION) - 10)


def decide(jev: float | None, chat: tuple | None, recheck: bool = False) -> tuple[bool, str]:
    """(ok, reason) from Jev's p(yes) and the chat model's (yes, confidence, reason). Jev's no
    stands only when confident and the chat model also says no; on a recheck the chat model's
    no must name what is still missing."""
    if chat is None:
        if jev is None:
            return True, UNVERIFIED
        if jev >= limits.get(None, 'verify.jev_no'):
            return True, "the checker agrees the goal is met"
        return False, NO_REASON
    if jev is not None and jev >= limits.get(None, 'verify.jev_no') and not recheck:
        return True, "the checker agrees the goal is met"
    yes, _confidence, reason = chat
    if yes or (recheck and not reason):
        return True, reason or "the checker agrees the goal is met"
    return False, reason or NO_REASON


def check(goal: str, answer: str, evidence: str, ctx: Context, checker, earlier: str = "",
          background: str = "") -> tuple[bool, str]:
    """(ok, reason). ok with reason "unverified" when no checker could answer. `earlier`: the
    reason a finish with this same answer was refused, so the chat model rechecks that point.
    `background`: a follow-up's first goal; `goal` is then the latest request.
    What each model said goes into ctx.state["last_check"] for the log."""
    if checker is None:
        return True, UNVERIFIED
    question = RECHECK if earlier else QUESTION
    text = facts(goal, answer, evidence, ctx, earlier, background)
    if not hasattr(checker, "jev_p"):   # a plain yes/no checker
        try:
            yes, confidence, reason = checker.yes_no(question, text)
        except ProviderError:
            return True, UNVERIFIED
        ctx.state["last_check"] = {"answer": yes, "confidence": confidence}
        if yes:
            return True, reason or "the checker agrees the goal is met"
        return False, reason or NO_REASON
    jev, chat = None, None
    if earlier:
        chat = checker.second_opinion(question, text)
    if chat is None:
        jev = checker.jev_p(question, text)
        if jev is None or jev < limits.get(ctx.config, 'verify.jev_no'):
            chat = checker.second_opinion(question, text)
    ctx.state["last_check"] = {"jev": jev, "chat": list(chat) if chat else None}
    return decide(jev, chat, recheck=bool(earlier and chat))
