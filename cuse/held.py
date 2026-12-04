"""Secrets held out of the model and the log (docs/designs/free-mode.md, "Secrets held out").

A password, code, PIN, CVV or card number the person writes in their request is replaced by a
placeholder such as {{password_1}} before the request is written to the session log. The log is
what every model request is made from, so the model never sees the value; it types the
placeholder, and the browser tool puts the value in at the device layer after the gate.

The map from placeholder to value lives only in memory, on the Session object: never in a file,
an event or a tool result. Every event the session writes has each held value replaced by its
placeholder first (`scrub`), whatever read it back (a page that shows the field, a shell echo).
Which placeholders the person supplied (not a model writing a sub-agent's task) is kept beside
the map (`Session.given`); only those count as the person's secret at the gate.

When a value is held (review of 4 Dec, B3):
- after a free-standing label ("password", "PIN", "one-time code", "CVV", "security answer")
  followed by "is", "was", ":" or "=", or a quoted value; never a label glued to a word
  ("pin-1234.txt", "otp-generator") and never a word such as true, null or none;
- a card number only when it passes the Luhn check and the text says it is a card;
- and only when the request names a website (an address with a scheme, localhost, or a domain
  name that is not a file name). Placeholders are released only into browser fields, so holding
  a value for a file or shell task ("set password=admin123 in docker-compose.yml") would only
  break the task: there the value stays in the request, as before this change.
"""
from __future__ import annotations

import re
from urllib.parse import quote, quote_plus

# label words -> the placeholder's name
LABELS = [
    (r"pass(?:word|phrase|code)|pwd", "password"),
    (r"pin(?:\s*code)?", "pin"),
    (r"(?:one[- ]time|verification|security|confirmation|login|2fa|otp)\s*code|otp|2fa", "code"),
    (r"cvv2?|cvc2?|card\s*(?:security\s*)?code", "cvv"),
    (r"security\s*answer|answer\s*to\s*(?:my|the)\s*security\s*question", "answer"),
]
_LABEL = "|".join(f"(?P<l{n}>{p})" for n, (p, _) in enumerate(LABELS))
# The label stands alone: not after or before a letter, digit, "-", "_" or "." ("pin-1234.txt",
# "check_password", "otp-generator"). "my" before it is kept: it says the value is the person's.
_HEAD = rf"(?<![\w.-])(?P<my>my\s+)?(?:the\s+)?(?:{_LABEL})(?![\w.-])\s*"
_SAYS = r"(?P<says>(?:is|was)\s+|[:=]\s*)"
# A quoted value, after the label with or without "is" / ":" / "=": password 'a b c'.
QUOTED = re.compile(_HEAD + _SAYS + r"?(?:\"(?P<dq>[^\"\n]{1,128})\"|'(?P<sq>[^'\n]{1,128})')", re.I)
# A bare value after "is" / ":" / "=": my password is hunter2, password: Hunter2!
BARE = re.compile(_HEAD + _SAYS + r"(?P<bare>[^\s\"']{3,128})", re.I)
# A number after a PIN, code or CVV label (review R3): "cvv 123", "the code is 834211", "OTP 554433".
NUMBER = re.compile(rf"(?<![\w.-])(?P<my>my\s+)?(?:the\s+)?(?:(?:{_LABEL})|(?P<plain>code))(?![\w.-])\s*"
                    + _SAYS + r"?(?P<num>\d{3,10})(?![\w.,/:-]\d|[\w])", re.I)
# Without "is" / ":" / "=", only these labels take a number right after them.
NUMBER_RIGHT_AFTER = re.compile(r"cvv2?|cvc2?|otp|2fa|(?:one[- ]time|verification|security|login|2fa|otp)\s*code",
                                re.I)
YEAR = re.compile(r"(?:19|20)\d\d")
CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
CARD_WORDS = re.compile(r"\b(?:card|credit|debit|cvv|cvc|expir\w*)\b", re.I)
PLACEHOLDER = re.compile(r"\{\{(password|pin|code|cvv|answer|card)_(\d+)\}\}")
TRAILING = ".,;:)]}"           # sentence punctuation; ! and ? stay (common in passwords)
NOT_VALUES = {"is", "was", "the", "my", "your", "and", "for", "from", "here", "there", "below", "above",
              "saved", "stored", "unknown", "please", "required", "forgotten", "true", "false", "null",
              "none", "nil", "undefined", "empty", "blank", "yes", "no", "n/a", "na", "tbd", "todo",
              "missing", "wrong", "incorrect", "invalid", "expired", "reset", "field", "changed"}
# A website the request names: an address with a scheme, localhost or an IP with a port, or a
# domain name. A name ending in a file's extension is a file, not a site.
SITE = re.compile(r"\b[a-z][\w+.-]*://[^\s'\"<>]+|\blocalhost\b|\b\d{1,3}(?:\.\d{1,3}){3}:\d+"
                  r"|(?<![\w@.\-])(?:[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?\.)+(?P<tld>[a-z]{2,})(?![\w\-])", re.I)
FILE_ENDINGS = {"txt", "md", "csv", "tsv", "json", "yml", "yaml", "toml", "ini", "cfg", "conf", "env", "py",
                "js", "ts", "jsx", "tsx", "mjs", "cjs", "html", "htm", "css", "xml", "log", "sh", "ps1", "bat",
                "cmd", "exe", "dll", "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "zip", "gz", "tar",
                "png", "jpg", "jpeg", "gif", "svg", "sql", "db", "sqlite", "lock", "java", "go", "rs", "rb",
                "php", "cs", "cpp", "c", "h", "kt", "swift", "vue", "ipynb", "bak", "tmp", "key", "pem"}


def luhn(digits: str) -> bool:
    total, odd = 0, False
    for ch in reversed(digits):
        n = int(ch)
        if odd:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
        odd = not odd
    return total % 10 == 0


def names_a_site(text: str) -> bool:
    """Does `text` name a website (see SITE)?"""
    for m in SITE.finditer(text or ""):
        tld = m.group("tld")
        if tld is None or tld.lower() not in FILE_ENDINGS:
            return True
    return False


def _name(match) -> str:
    for n, (_, name) in enumerate(LABELS):
        if match.group(f"l{n}"):
            return name
    return "password"


def _looks_secret(value: str) -> bool:
    """A bare word without "my" is held only when it does not read as a word: it has a digit or a
    sign, or capitals past its first letter ("Hunter2", "p@ss", "xKq"; not "test", "changeme")."""
    return bool(re.search(r"[^A-Za-z]", value) or re.search(r"[A-Z]", value[1:]))


def _values(text: str) -> list[tuple[int, int, str, str]]:
    """(start, end, kind, value) of each secret the labels in `text` give (review R2 and R3)."""
    found: list[tuple[int, int, str, str]] = []

    def taken(start: int) -> bool:
        return any(s <= start < e for s, e, _, _ in found)

    def add(start: int, end: int, kind: str, value: str) -> None:
        if len(value) >= 3 and value.lower() not in NOT_VALUES and not PLACEHOLDER.search(value) \
                and not taken(start):
            found.append((start, end, kind, value))
    for m in QUOTED.finditer(text):
        group = "dq" if m.group("dq") is not None else "sq"
        add(*m.span(group), _name(m), m.group(group))
    for m in NUMBER.finditer(text):
        num, kind = m.group("num"), "code" if m.group("plain") else _name(m)
        label = m.group(0)[:m.start("num") - m.start()]
        if m.group("says") is None and not NUMBER_RIGHT_AFTER.search(label):
            continue                        # "the pin 12345 issue": a PIN needs "is" / ":" / "="
        if m.group("plain") and len(num) < 4:
            continue                        # "the code is 500": too short to be a one-time code
        if kind == "password" and len(num) < 4:
            continue                        # "passcode: 123456" is held; three digits are not a password
        if len(num) == 4 and YEAR.fullmatch(num) and not (m.group("my") and m.group("says")):
            continue                        # "pin 2024" may be a year; "my pin is 2024" is a PIN
        add(*m.span("num"), kind, num)
    for m in BARE.finditer(text):
        value = m.group("bare")
        start, end = m.span("bare")
        stripped = value.rstrip(TRAILING)
        end -= len(value) - len(stripped)
        value = stripped
        if not m.group("my") and not _looks_secret(value):
            continue                        # "the password: test fails", "otp is sent to my phone"
        if not m.group("my") and value.isdigit():
            continue                        # numbers: NUMBER's rules
        add(start, end, _name(m), value)
    return found


def hold(text: str, held: dict[str, str] | None = None, context: str = "") -> tuple[str, dict[str, str]]:
    """(`text` with each secret replaced by a placeholder, the map placeholder -> value).
    `held` is the map so far (its values keep their placeholders; new ones are numbered after).
    Nothing new is held unless `text` or `context` (the request it belongs to) names a website."""
    held = dict(held or {})
    if not text:
        return text, held
    if held:                                         # values already held keep their placeholder
        text = scrub(text, held)
    if not names_a_site(text) and not names_a_site(context):
        return text, held
    found = _values(text)
    if CARD_WORDS.search(text):
        for m in CARD.finditer(text):
            digits = re.sub(r"\D", "", m.group())
            if 13 <= len(digits) <= 19 and luhn(digits) and not any(s <= m.start() < e for s, e, _, _ in found):
                found.append((m.start(), m.end(), "card", m.group()))
    if not found:
        return text, held
    out, at = [], 0
    for start, end, kind, value in sorted(found):
        if start < at:
            continue
        name = next((p for p, v in held.items() if v == value), None)
        if name is None:
            n = 1 + sum(1 for p in held if p.startswith("{{" + kind + "_"))
            name = "{{" + f"{kind}_{n}" + "}}"
            held[name] = value
        out.append(text[at:start] + name)
        at = end
    out.append(text[at:])
    return "".join(out), held


SHORT_LABEL = r"(?:cvv2?|cvc2?|pin|passcode|password|code|otp|2fa|security\s*code)"


def _pattern(value: str, placeholder: str) -> tuple[re.Pattern, bool] | None:
    """(what finds `value` in text, whether the match keeps a label before the value).

    On letter and digit boundaries, so "4821" is not found in "148210"; a card by its digits,
    with or without spaces and dashes; the value as an address writes it (percent-encoded).
    A short number (a CVV: fewer than four digits) is found only after its label or as a
    whole text: "Order 123 items" keeps its 123 (review R2), "CVV: 123" does not."""
    if not value:
        return None
    if placeholder.startswith("{{card_"):
        digits = re.sub(r"\D", "", value)
        body = r"[ -]?".join(re.escape(d) for d in digits)
    elif value.isdigit() and len(value) < 4:
        return re.compile(rf"(?P<pre>(?<![\w-]){SHORT_LABEL}(?![\w-])[^\w\n]{{0,3}}(?:(?:is|was)\s+)?)"
                          rf"{re.escape(value)}(?!\d)|^{re.escape(value)}$", re.I), True
    else:
        body = "|".join(re.escape(v) for v in dict.fromkeys((value, quote(value, safe=""), quote_plus(value))))
    return re.compile(r"(?<![A-Za-z0-9])(?:" + body + r")(?![A-Za-z0-9])"), False


def scrub(value, held: dict[str, str] | None):
    """`value` (a string, or dicts and lists of them) with every held value replaced by its
    placeholder. Longest values first, so a value inside another is not half replaced."""
    if not held:
        return value
    pairs = [(got, p) for p, v in sorted(held.items(), key=lambda x: -len(x[1] or ""))
             if (got := _pattern(v, p)) is not None]

    def one(text: str) -> str:
        for (pat, labelled), p in pairs:
            if labelled:
                text = pat.sub(lambda m, p=p: (m.group("pre") or "") + p, text)
            else:
                text = pat.sub(lambda _m, p=p: p, text)
        return text

    def walk(v):
        if isinstance(v, str):
            return one(v)
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, tuple):
            return tuple(walk(x) for x in v)
        return v
    return walk(value)


def release(text: str, held: dict[str, str] | None) -> str:
    """`text` with each held placeholder replaced by its value, for the device layer only. A
    placeholder that is not held stays as it is."""
    if not text or not held:
        return text
    return PLACEHOLDER.sub(lambda m: held.get(m.group(0), m.group(0)), text)


def typed(text: str, ctx) -> str:
    """What the browser types for `text`: the person's value when `text` is exactly one
    placeholder they gave, else `text` unchanged. A placeholder inside longer text is never
    released ("q {{password_1}}" in a search box would send the secret anywhere; review R1)."""
    return given(ctx).get(text, text) if isinstance(text, str) else text


def embedded(text: str, ctx) -> bool:
    """`text` holds a held placeholder or value but is not exactly one placeholder: the gate
    refuses it in every mode (review R1)."""
    if not isinstance(text, str) or not text:
        return False
    held = of(ctx)
    if not held or text in held:
        return False
    if any(p in text for p in held):
        return True
    return any(v and len(v) >= 6 and v in text and v != text for v in held.values())


def of(ctx) -> dict[str, str]:
    """The held map of a run's session ({} when none)."""
    return dict(getattr(getattr(ctx, "session", None), "held", None) or {})


def given(ctx) -> dict[str, str]:
    """The part of the held map the person supplied (their request, their notes, a parent run's
    person-held secrets). A value a model wrote into a sub-agent's task is held but not given."""
    session = getattr(ctx, "session", None)
    names = getattr(session, "given", None) or set()
    return {p: v for p, v in of(ctx).items() if p in names}


def value_of(text: str, ctx, only_given: bool = False) -> str | None:
    """The held value `text` stands for: `text` is exactly a held placeholder, or exactly a held
    value. None otherwise. `only_given`: the person's secrets only."""
    held = given(ctx) if only_given else of(ctx)
    t = (text or "").strip()
    if not t or not held:
        return None
    if t in held:
        return held[t]
    return t if t in held.values() else None


def kind_of(text: str, ctx) -> str:
    """"card" | "password" | "pin" | "code" | "cvv" | "answer" for a held placeholder or value, else ""."""
    held = of(ctx)
    t = (text or "").strip()
    name = t if t in held else next((p for p, v in held.items() if v == t), "")
    m = PLACEHOLDER.fullmatch(name)
    return m.group(1) if m else ""
