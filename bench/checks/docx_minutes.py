"""Bench check for the meeting-minutes hand-over: minutes.docx in the working folder is tidy
minutes made from meeting-notes.txt: a heading with the meeting's title first, the four
attendees, a "Decisions" heading with the decisions as list items, and an "Action items" heading
with one list item per action, each starting with the person who owns it.

Exit 0 when it passes, else 1 with the reason on stdout. Needs python-docx (in the venv)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

PEOPLE = ["Priya", "Tom", "Alex", "Mei"]
OWNERS = {"Tom": r"timeline", "Mei": r"venue", "Alex": r"press release", "Priya": r"legal"}
DECISIONS = [r"15\s*Jan", r"5\s*k|5,000|5000"]


def fail(why: str) -> None:
    print(why)
    sys.exit(1)


def is_heading(p) -> bool:
    name = (p.style.name if p.style is not None else "") or ""
    return name.lower().startswith(("heading", "title"))


def is_list(p) -> bool:
    name = ((p.style.name if p.style is not None else "") or "").lower()
    if "list" in name:
        return True
    ppr = p._p.pPr
    if ppr is not None and ppr.numPr is not None:
        return True
    return p.text.lstrip().startswith(("•", "- ", "– ", "* "))   # typed bullets also read as a list


def main() -> None:
    path = Path("minutes.docx")
    if not path.exists():
        fail("no minutes.docx in the working folder")
    try:
        import docx
        doc = docx.Document(str(path))
    except Exception as e:
        fail(f"minutes.docx does not open: {type(e).__name__}: {e}")
    paras = [p for p in doc.paragraphs if p.text.strip()]
    if not paras:
        fail("minutes.docx is empty")
    first = paras[0]
    if not (is_heading(first) and re.search(r"team meeting", first.text, re.I)
            and re.search(r"9\s*Dec", first.text, re.I)):
        fail(f"first line is not the heading 'Team meeting - 9 December': {first.text!r} "
             f"({first.style.name if first.style is not None else ''})")
    whole = "\n".join(p.text for p in paras)
    for name in PEOPLE:
        if name not in whole:
            fail(f"{name} is not named")

    def section(title: str) -> list:
        start = next((i for i, p in enumerate(paras)
                      if is_heading(p) and re.fullmatch(rf"\s*{title}\s*:?\s*", p.text, re.I)), None)
        if start is None:
            fail(f"no heading {title!r}")
        out = []
        for p in paras[start + 1:]:
            if is_heading(p):
                break
            out.append(p)
        return out

    decisions = section("Decisions")
    if not [p for p in decisions if is_list(p)]:
        fail("Decisions are not a list")
    text = "\n".join(p.text for p in decisions)
    for pat in DECISIONS:
        if not re.search(pat, text, re.I):
            fail(f"Decisions lack /{pat}/")
    actions = [p for p in section("Action items") if is_list(p)]
    if len(actions) < 4:
        fail(f"Action items: {len(actions)} list items, wanted 4")
    for name, what in OWNERS.items():
        hit = [p.text for p in actions
               if re.match(rf"[\s•\-–*]*{name}\b", p.text, re.I) and re.search(what, p.text, re.I)]
        if not hit:
            fail(f"no action item starting with {name} about {what}")


if __name__ == "__main__":
    main()
