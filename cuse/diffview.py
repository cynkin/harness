"""A file change as rows a person reads (docs/designs/prompt-diffs-screens.md, 5).

compute(before, after) gives {added, removed, rows, more, new}: each row [kind, old_no, new_no,
text], kind " " (context), "-", "+" or "…" (a gap between hunks). Kept small: at most `cap` rows,
`more` counts the rest. The terminal and the app draw the same rows.
"""
from __future__ import annotations

import difflib

MAX_BYTES = 1_000_000
LINE_CHARS = 400


def _clip(s: str) -> str:
    return s if len(s) <= LINE_CHARS else s[:LINE_CHARS] + "…"


def compute(before: str | None, after: str, context: int = 3, cap: int = 200) -> dict | None:
    """The diff of `before` (None: a new file) and `after`; None when too large to be worth it."""
    if len(after) > MAX_BYTES or (before is not None and len(before) > MAX_BYTES):
        return None
    if "\0" in after[:8192] or (before and "\0" in before[:8192]):
        return None
    b = after.splitlines()
    if before is None:
        rows = [["+", None, i + 1, _clip(t)] for i, t in enumerate(b[:cap])]
        return {"added": len(b), "removed": 0, "rows": rows, "more": max(0, len(b) - cap), "new": True}
    a = before.splitlines()
    rows: list = []
    added = removed = 0
    groups = difflib.SequenceMatcher(None, a, b, autojunk=False).get_grouped_opcodes(context)
    for n, group in enumerate(groups):
        if n:
            rows.append(["…", None, None, ""])
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                rows += [[" ", i1 + k + 1, j1 + k + 1, _clip(a[i1 + k])] for k in range(i2 - i1)]
                continue
            if tag in ("replace", "delete"):
                rows += [["-", i1 + k + 1, None, _clip(a[i1 + k])] for k in range(i2 - i1)]
                removed += i2 - i1
            if tag in ("replace", "insert"):
                rows += [["+", None, j1 + k + 1, _clip(b[j1 + k])] for k in range(j2 - j1)]
                added += j2 - j1
    more = max(0, len(rows) - cap)
    return {"added": added, "removed": removed, "rows": rows[:cap], "more": more, "new": False}
