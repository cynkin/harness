"""Dates on a page, with how far away they are: typesafe-computer-use's dates.py.

Jev reads dates as text and compares them badly: "the next upcoming event",
"the closest date" need arithmetic it does not do. So each line of page text
with a date gets "(2026-10-20, in 26 days)" after it, a control whose label
holds one gets a `when`, and the state carries today's date. The comparing is
then between numbers the engine worked out.

Only dates that mean one day: "20 October 2026", "Oct 20", "Tue, 20 Oct",
"2026-10-20". Numeric dates like 05/10/2026 are left alone, since the order is
ambiguous. A date written without a year is taken as the one nearest today:
this year's, or next year's once this year's is more than half a year gone.
"""
import datetime as dt
import re

MONTHS = {m: n for n, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_M = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
PATTERNS = (
    re.compile(rf"\b{_DAY}\s+(?:of\s+)?{_M},?(?:\s+(\d{{4}}))?\b", re.I),      # 20 October 2026
    re.compile(rf"\b{_M}\s+{_DAY}\b(?:,?\s+(\d{{4}}))?", re.I),               # October 20, 2026
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),                              # 2026-10-20
)
MAX_LINES = 60                  # a long page: the first ones are what the decision needs


def today():
    """Replaceable in tests."""
    return dt.date.today()


def first_date(text, now=None):
    """The first date `text` means, as a date, or None."""
    now = now or today()
    found = []
    for n, pattern in enumerate(PATTERNS):
        for m in pattern.finditer(text):
            if n == 0:
                day, month, year = m.group(1), m.group(2), m.group(3)
            elif n == 1:
                month, day, year = m.group(1), m.group(2), m.group(3)
            else:
                year, month, day = m.group(1), m.group(2), m.group(3)
            month = MONTHS[month[:3].lower()] if not month.isdigit() else int(month)
            try:
                date = dt.date(int(year) if year else now.year, month, int(day))
            except ValueError:
                continue
            if not year and (now - date).days > 182:
                date = date.replace(year=now.year + 1)
            found.append((m.start(), date))
    return min(found)[1] if found else None


def distance(date, now=None):
    """'today', 'tomorrow', 'in 26 days', '3 days ago'."""
    days = (date - (now or today())).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    return f"in {days} days" if days > 0 else f"{-days} days ago"


def when(text, now=None):
    """'2026-10-20, in 26 days' for a label with a date in it, else None."""
    date = first_date(text, now)
    return f"{date.isoformat()}, {distance(date, now)}" if date else None


def annotate(text, now=None):
    """`text` with each line that holds a date followed by its date and distance."""
    lines = text.split("\n")
    for i, line in enumerate(lines[:MAX_LINES]):
        if (said := when(line, now)):
            lines[i] = f"{line} ({said})"
    return "\n".join(lines)


def today_line(now=None):
    now = now or today()
    return f"{now.strftime('%A')} {now.isoformat()}"
