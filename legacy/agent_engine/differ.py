"""Whether a person would answer a form field differently from their saved profile.

Split out of agent/loop.py when the engine was retired: it asks the advisor,
and only the old engine fills forms from the profile.
"""
import functools
import json
import re

from . import advisor

DIFFER_SCHEMA = {
    "type": "object",
    "properties": {"likely_different": {"type": "boolean"}},
    "required": ["likely_different"],
}


# Profile entries that are plain facts, the same wherever they are given.
PLAIN_FACTS = re.compile(r"\b(name|email|e-mail|phone|mobile|age|birth|dob|address|street|city|"
                         r"town|country|zip|postcode|postal|state|job|title|company|employer|"
                         r"website|linkedin|github)\b", re.I)
WRITTEN_FOR_A_SITE = re.compile(r"\b(about|bio|note|message|reason|headline|summary|cover)\b", re.I)


@functools.lru_cache(maxsize=256)
def might_differ(key, value, field, goal):
    """Would the person likely give another answer here than their profile's?

    A plain fact (a name, an email, an age) is the same wherever it is given,
    and needs no model. Anything else is a judgement DeepSeek makes: a bio is
    written for a site and a motto may not be. It is given the entry's name,
    the field and the goal, never the value itself. Cached, because the graph
    re-runs a node when a question it asked is answered, and a second opinion
    that differed from the first would ask a different question from the one
    that was answered. With no answer it says yes: asking is the safe side.
    """
    if PLAIN_FACTS.search(key) and not WRITTEN_FOR_A_SITE.search(f"{key} {field}"):
        return False
    raw = advisor.write(
        "A form field is about to be filled in from a person's saved profile.\n"
        f"Profile entry: {key}\n"
        f"Form field: {field}\n"
        f"The person's task: {goal}\n\n"
        "Would this person quite likely give a DIFFERENT answer in this field "
        "than the saved one?\n"
        "- true for things people write differently depending on the site or "
        "the purpose: a bio, an 'about me', a cover note, a reason for "
        "applying, a headline, a message.\n"
        "- false for plain facts that are the same wherever they are given. "
        "Someone who wanted a different one of those would have said so in "
        "the task.\n\n"
        'Answer as JSON: {"likely_different": true or false}', DIFFER_SCHEMA)
    try:
        return bool(json.loads(raw)["likely_different"])
    except (json.JSONDecodeError, KeyError, TypeError):
        return True
