"""Keys and tokens taken out of text that may be shown or written down (internal notes, FF-079).

A provider's error body, a connection error's URL or a proxy's message can carry the key that was
sent: an echoed Authorization header, `?key=` in a URL, `user:password@` in a proxy address. Every
such text passes through `redact` before it reaches an exception, the transcript or the screen.
Pure text; it errs toward cutting too much.
"""
from __future__ import annotations

import re

MARK = "[redacted]"
_MIN_KEY = 8                    # a configured value shorter than this is not looked for (too many hits)
SCAN = 64 * 1024                # at most this much text is scanned; the rest is cut

_PATTERNS = [
    # Authorization: <scheme> <token>, and a bare Bearer/Basic token
    (re.compile(r"(?i)(\bauthorization\b[\"']?\s*[:=]\s*[\"']?)(?:[A-Za-z][\w-]*\s+)?[^\s\"',;}]+"), r"\1" + MARK),
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MARK),
    # key-shaped prefixes used by common providers
    (re.compile(r"\b(?:sk|pk|rk)-(?:ant-|proj-|or-v1-|live-|test-)?[A-Za-z0-9_-]{12,}"), MARK),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{16,}"), MARK),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), MARK),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), MARK),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}"), MARK),
    # query values and JSON fields that hold keys or signatures
    (re.compile(r"(?i)([?&;](?:key|api[_-]?key|apikey|access[_-]?token|token|auth|sig|signature|"
                r"x-amz-signature|x-amz-security-token|x-goog-signature|client[_-]?secret|password)=)[^&#\s\"']+"),
     r"\1" + MARK),
    (re.compile(r"(?i)([\"'](?:api[_-]?key|access[_-]?token|secret|client[_-]?secret|password|x-api-key)[\"']\s*:\s*[\"'])"
                r"[^\"']+"), r"\1" + MARK),
    (re.compile(r"(?i)(\bx-api-key\b[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]+"), r"\1" + MARK),
    # user:password@ in a URL
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + MARK + "@"),
]


def redact(text, keys=()) -> str:
    """`text` with key-like values and every value in `keys` (8 characters or more) replaced."""
    if text is None:
        return ""
    text = str(text)
    if len(text) > SCAN:
        text = text[:SCAN] + " [cut]"
    for value in sorted({str(k) for k in keys or () if k and len(str(k)) >= _MIN_KEY}, key=len, reverse=True):
        text = text.replace(value, MARK)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text
