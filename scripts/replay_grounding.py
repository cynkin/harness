"""Which groundings landed on a control the planner's words did not name?

    python scripts/replay_grounding.py            # every log in runs/bench/
    python scripts/replay_grounding.py runs/bench/desktop-save-graph-fail.log

Reads the bench logs (`[n] click|fill|select: <words>` followed by
`-> found the '<name>' <Kind>`) and says, for each grounding, whether every
word of the control's name is in the planner's words, and whether the click
then missed (`screen did not change`, `did not reach`). Over the 18 September
bench that was 68 groundings, 60 named, 8 not: three misses in the native tasks
with the right control in the walk, the search box named by its placeholder,
and two descriptions that named no control (docs/designs/grounding-by-name.md). The logs hold the found
control only, not the walk, so this shows what happened, not what the rule
would pick: the rule's own cases are its tests.
"""
import glob
import re
import sys

ACT = re.compile(r"^\[\d+\] (click|fill|select): (.*?)(?:\s+\[step.*)?\s+\(\d")
FOUND = re.compile(r"^\s+-> found the '(.*)' (\w+Control)")
MISSED = ("did not change", "did not reach")


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def groundings(lines):
    """(verb, words, name, kind, named, missed) for each grounded action in a log."""
    for i, line in enumerate(lines):
        m = ACT.match(line)
        if not m:
            continue
        verb, desc = m.groups()
        if verb != "click":
            desc = desc.split(" = ")[0]          # the field, not the value
        for j in range(i + 1, min(i + 3, len(lines))):
            f = FOUND.match(lines[j])
            if f:
                name, kind = f.groups()
                after = "\n".join(lines[j + 1:j + 3])
                named = bool(words(name)) and words(name) <= words(desc)
                yield verb, desc, name, kind, named, any(s in after for s in MISSED)
                break


def main(paths):
    rows, by_name = [], 0
    for path in paths:
        lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
        by_name += sum(FOUND.match(l) is not None and "(by its name)" in l for l in lines)
        verdict = next((l.split(":", 1)[1].strip() for l in lines if l.startswith("verdict:")), "?")
        rows += [(path.replace("\\", "/").rsplit("/", 1)[-1], verdict, *g) for g in groundings(lines)]
    named = sum(r[6] for r in rows)
    print(f"groundings on a named control: {len(rows)}; the words carried the name: "
          f"{named}; they did not: {len(rows) - named}")
    # The tier that decided, once the logs carry it (grounding-by-name.md).
    print(f"found by its name, no vision call: {by_name}")
    for title, keep in (("the words did not carry the name, and the click then missed:",
                         lambda r: not r[6] and r[7]),
                        ("the words did not carry the name, no sign of a miss:",
                         lambda r: not r[6] and not r[7]),
                        ("the words carried the name but the click still missed:",
                         lambda r: r[6] and r[7])):
        print(f"--- {title}")
        for r in rows:
            if keep(r):
                print(f"  {r[0]} [{r[1]}] {r[2]}: {r[3]!r} -> {r[4]!r} {r[5]}")


if __name__ == "__main__":
    main(sys.argv[1:] or sorted(glob.glob("runs/bench/*.log")))
