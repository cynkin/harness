"""A command line as its own shell reads it, for the gate (issue 99).

The gate splits a line on `;`, `&`, `|` and line ends outside plain `'` and `"`. A comment (`# it's`), an escaped quote, a
here-document, a block comment or a typographic quote leaves that split believing a quote is open, and the commands after it are then
taken for quoted text. `readings` gives the line again with those resolved: comments gone, every quote that is left opening or closing
a string, and a sign that only stands for itself inside one written as a mark (`handed` turns the marks back, for a string that is
given to a shell). The gate judges the line as written and each reading, and the strictest verdict stands, so a mistake here can
only refuse more. Every step moves forward in the text, so the time grows with its length alone."""
import bisect
import re

SMART_1, SMART_2 = "\u2018\u2019\u201a\u201b", "\u201c\u201d\u201e"       # PowerShell takes these for ' and "
_TRICK = re.compile(r"[#\r'\"\u2018-\u201e]|<<|`")
_NEEDS = re.compile(r"[#\r\\`\u2018-\u201e]|<<|@['\"]|\$['\"]|\$\(|\$\{|--%|''|\"\"")
_HERE_STRING = re.compile(r"[ \t]*\n")
_MARKS = {'"': "\x01", "'": "\x02", "$": "\x03", "\\": "\x04", "`": "\x05"}
_LINE_END = "\x06n"                       # `n in a string: no line end for the rules, until a shell is given the string
_MARK = str.maketrans(_MARKS)
_BACK = str.maketrans({v: k for k, v in _MARKS.items()})
_IN_ONE = str.maketrans({"'": "\x02", **dict.fromkeys(SMART_1, "\x02")})
_IN_TWO = str.maketrans({'"': "\x01", **dict.fromkeys(SMART_2, "\x01")})
_NO_QUOTES = re.compile("['\"\u2018-\u201e]")
_DOC_WORD = re.compile(r"-?[ \t]*(?P<word>(?:\\\n|\\.|\$?'[^'\n]*'|\$?\"(?:\\.|[^\"\\\n])*\"|[^\s;&|<>()'\"\\])+)")
_PS_EXPRESSION = "$'\"([@-+!,0123456789" + SMART_1 + SMART_2
_PS_KEYWORD = re.compile(r"(?:return|throw|exit|if|elseif|while|until|switch|foreach|for|in)(?![\w-])", re.I)
_CASE = re.compile(r"case(?=[ \t]+[^\n;|&]{1,200}?[ \t\n]in[ \t\n])|esac(?![\w-])")
_STARTS = re.compile(r"(?:\A|[;|&(\n{!]|(?<![\w-])(?:do|then|else|if|while|until))\s*\Z")
# What may run a here-document's body, or keep it as a script, anywhere in the text beside the bodies.
_RUN = re.compile(r"(?<![\w-])(?:(?:ba|z|da|k|a|c|fi)?sh|busybox|source|eval|powershell|pwsh|cmd|ssh)(?![\w-])|\.(?:sh|bash|ps1|psm1|bat|cmd)\b|/dev/(?:stdin|fd)"
                  r"|\$\{?SHELL\b|(?m:(?:^|[;&|({])[ \t]*\.[ \t])", re.I)


def readings(text: str, shell: str = "") -> list[str]:
    """How `shell` ("powershell", "bash", "cmd", "" when not known: the first two) reads `text`, where that may differ from what is
    written; cmd has none of this."""
    if not _TRICK.search(text) or not _NEEDS.search(text):
        return []
    written, text, found = text, unmarked(text).replace("\r\n", "\n"), []
    if shell in ("bash", ""):
        reader = _Reader(text)
        found += [reader.read(), "\n".join(reader.run)]             # what a shell is fed, on its own too: it may stand in a bracket
    if shell in ("powershell", ""):
        # `#` inside a word starts a comment in an expression (`$x=1# a`) and is a letter in an argument (`echo a#b`). Which of the two
        # it is, is worked out; as that may fail, both are read for the whole text too.
        text = text.replace("`\r", " \n").replace("\r", "\n")
        found += [_Reader(text, True, hashes).read() for hashes in (("", "word", "comment") if "#" in text else ("",))]
    return [t for t in dict.fromkeys(found) if t != written and t.strip()]


def unmarked(text: str) -> str:
    """`text` with no sign in it that could be taken for one of the marks."""
    return re.sub("[\x01-\x06]", "\x07", text)


def handed(text: str) -> str:
    """A string of a reading as the program that is given it sees it."""
    return text.replace(_LINE_END, "\n").translate(_BACK)


class _Reader:
    def __init__(self, text: str, ps: bool = False, hashes: str = ""):
        self.text, self.ps, self.hashes = text, ps, hashes
        self.one, self.two = ("'" + SMART_1, '"' + SMART_2) if ps else ("'", '"')
        self.out: list[str] = []
        self.stack: list[str] = []          # what is open: '"', "$(", "(", "((", "${"
        self.modes: list[bool] = []         # `expression` where each of them was opened
        self.cases: list[int] = []          # bash's `case` commands open in each of them
        self.strings = 0                    # how many of them are '"': inside one, a quote is a mark
        self.escaped = self.glued = -1      # up to here a word goes on: after an escape, after a string or a bracket
        self.fresh, self.expression = True, False      # PowerShell: at a statement's start; it is an expression, not a command
        self.docs: list[tuple] = []         # here-documents whose body starts at the next line
        self.bodies: list[tuple] = []       # (place in out, body): written there when something may run it
        self.run: list[str] = []            # the bodies that something may run, as read
        self.ends: dict | None = None       # each line's places, for the ends of here-documents
        self.no_end: set = set()            # quotes of here-strings with no end from here on

    def open(self, what: str) -> None:
        self.stack.append(what)
        self.modes.append(self.expression)
        self.cases.append(0)
        self.strings += what == '"'
        self.fresh = what != '"'

    def close(self) -> str:
        what = self.stack.pop()
        self.cases.pop()
        self.expression, self.fresh = self.modes.pop(), False
        self.strings -= what == '"'
        return what

    def inside(self, text: str) -> str:
        """Text for `out`, with its " as marks when a string is open around it."""
        return text.translate(_IN_TWO) if self.strings else text

    def comment(self, i: int) -> bool:
        if i == self.escaped or (self.stack and self.stack[-1] in ("((", "${")):
            return False
        if self.ps and (self.hashes == "comment" or (not self.hashes and self.expression)):
            return True
        if i == self.glued:
            return False
        return not i or self.text[i - 1].isspace() or self.text[i - 1] in (";|&(){}," if self.ps else ";|&()")

    def read(self) -> str:
        i, n = 0, len(self.text)
        while i < n:
            i = self.in_string(i) if self.stack and self.stack[-1] == '"' else self.in_code(i)
        if self.bodies and _RUN.search("".join(self.out)):
            for place, body in self.bodies:
                self.run.append(_Reader(body).read())
                self.out[place] = self.run[-1] + "\n"
        return "".join(self.out)

    def in_string(self, i: int) -> int:
        text, ch = self.text, self.text[i]
        after = text[i + 1:i + 2]
        if ch == ("`" if self.ps else "\\") and after:
            if after == "\n":
                self.out.append(_LINE_END if self.ps else "")
            elif self.ps:
                self.out.append(_LINE_END if after in "nr" else "'" if after in self.one else '"'.translate(_MARK) if after in self.two else after.translate(_MARK))
            else:
                self.out.append(after.translate(_MARK) if after in '"$`\\' else ch + after)
            return i + 2
        if ch in self.two:
            if self.ps and after and after in self.two:
                self.out.append("\x01")
                return i + 2                        # "" is a quote inside it
            self.close()
            self.out.append("\x01" if self.strings else '"')
            self.glued = i + 1
            return i + 1
        if text.startswith("$(", i):
            return self.substitution(i)
        if text.startswith("${", i):
            return self.braces(i)
        if ch == "`" and not self.ps:
            return self.backticks(i)
        self.out.append(ch)
        return i + 1

    def substitution(self, i: int) -> int:
        arithmetic = not self.ps and self.text.startswith("$((", i)
        self.out.append("$((" if arithmetic else "$(")
        self.open("$(")
        if arithmetic:
            self.open("((")
        return i + 2 + arithmetic

    def braces(self, i: int) -> int:
        if self.ps:                                 # ${any name}
            m = re.compile(r"(?:`.|[^`}])*\}?", re.S).match(self.text, i)
            self.out.append(_NO_QUOTES.sub("", m.group(0)))
            self.glued = m.end()
            return max(m.end(), i + 1)
        self.out.append("${")
        self.open("${")
        return i + 2

    def backticks(self, i: int) -> int:
        """bash's `...`: it ends at the next backtick, whatever is open inside."""
        m = re.compile(r"(?:\\.|[^`\\])*", re.S).match(self.text, i + 1)
        body = re.sub(r"\\([`\\$])", r"\1", m.group(0))
        inner = _Reader(body)
        said = inner.read()
        if inner.stack:                             # never closed: bash refuses what is inside and goes on
            said = _NO_QUOTES.sub("", said)
        self.out.append("`" + self.inside(said) + "`")
        self.glued = m.end() + 1
        return m.end() + 1

    def in_code(self, i: int) -> int:
        text, ps, ch = self.text, self.ps, self.text[i]
        after, top = text[i + 1:i + 2], self.stack[-1] if self.stack else ""
        if ch == ("`" if ps else "\\") and after:
            self.fresh = self.fresh and after == "\n"
            if after == "\n":
                self.out.append(" " if ps else "")
                if not ps and i and not text[i - 1].isspace() and text[i - 1] not in ";|&()":
                    self.escaped = i + 2
                return i + 2
            self.out.append(after.translate(_IN_ONE).translate(_IN_TWO) if after in "'\"" + SMART_1 + SMART_2 else ch + after)
            self.escaped = i + 2
            return i + 2
        if ch == "`" and not ps:
            return self.backticks(i)
        if ps and text.startswith("<#", i):
            if self.comment(i):
                end = text.find("#>", i + 2)
                self.out.append(" ")
                return len(text) if end < 0 else end + 2
            self.out.append("<#")
            self.escaped = i + 2
            return i + 2
        if ch == "#" and self.comment(i):
            end = text.find("\n", i)
            return len(text) if end < 0 else end
        if ps and self.fresh and not ch.isspace():
            if word := _PS_KEYWORD.match(text, i):
                self.out.append(word.group(0))
                return word.end()
            self.fresh, self.expression = False, ch in _PS_EXPRESSION
        if ps and ch == "@" and after and after in self.one + self.two and (after in self.one) not in self.no_end \
                and (m := _HERE_STRING.match(text, i + 2)):
            single = after in self.one
            ends = re.compile("\n[" + (self.one if single else self.two) + "]@").search(text, m.end() - 1)
            if ends:                                # written as one, for the rules that know its form
                quote, body = ("'", text[m.end():ends.start()].translate(_IN_ONE)) if single else ('"', text[m.end():ends.start()].translate(_IN_TWO))
                self.out.append(self.inside(body) if self.strings else f"@{quote}\n{body}\n{quote}@")
                self.glued = ends.end()
                return ends.end()
            self.no_end.add(single)
        if ps and text.startswith("--%", i) and (not i or text[i - 1].isspace() or text[i - 1] in ")}" or i == self.glued):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            self.out.append(_NO_QUOTES.sub("", text[i:end]))
            return end
        if ch in self.one:
            if self.strings and not ps and top == "${":         # "${x:-it's}": a letter there
                self.out.append(ch)
                return i + 1
            return self.single(i, False)
        if not ps and ch == "$" and after and after in "'\"" and not (self.strings and top == "${"):
            return self.single(i + 1, True) if after == "'" else i + 1        # the $ is a part of the quote
        if ch in self.two:
            self.out.append("\x01" if self.strings else '"')
            self.open('"')
            return i + 1
        if text.startswith("$(", i):
            return self.substitution(i)
        if text.startswith("${", i):
            return self.braces(i)
        if not ps and ch == "$" and after and after in "$#":
            self.out.append(ch + after)             # a variable's name
            self.glued = i + 2
            return i + 2
        if not ps and top == "$(" and ch in "ce" and (word := _CASE.match(text, i)) and _STARTS.search(text[max(0, i - 20):i]):
            self.cases[-1] = max(0, self.cases[-1] + (1 if ch == "c" else -1))
            self.out.append(word.group(0))
            return word.end()
        if ch == ")" and top == "$(" and self.cases[-1]:            # the end of a pattern: `case a in a) ...`
            self.out.append(ch)
            return i + 1
        if ch == "(":
            double = not ps and after == "("
            self.out.append("((" if double else "(")
            self.open("(")
            if double:
                self.open("((")
            return i + 1 + double
        if ch == ")" and top in ("(", "((", "$("):
            if self.close() == "$(" or ps:
                self.glued = i + 1                  # `$(x)#a` is one word
            if ps and text[i - 1:i] != "(":
                self.glued = -1 if top == "(" else self.glued
        elif ch == "}" and top == "${":
            self.close()
            self.glued = i + 1
        elif ch == "\n":
            self.out.append(ch)
            self.fresh = True
            return self.past_bodies(i + 1)
        elif ps and text.startswith("<<", i):
            self.out, self.bodies = [], []          # no PowerShell: it refuses the whole text, and runs none of it
            return len(text)
        elif not ps and ch == "<" and after == "<":
            if text.startswith("<<<", i):
                self.out.append("<<<")
                return i + 3
            m = _DOC_WORD.match(text, i + 2)
            if m and top not in ("((", "${") and not re.search(r"\[[^\s\]]{0,99}\Z", text[max(0, i - 100):i]):
                raw = m.group("word").replace("\\\n", "")
                word = re.sub(r"\\(.)|\$?'([^']*)'|\$?\"((?:\\.|[^\"\\])*)\"", lambda q: next((g for g in q.groups() if g is not None), ""), raw)
                self.docs.append((word, m.group(0).startswith("-"), not re.search(r"['\"\\]", raw)))
                self.out.append(" ")
                return m.end()
        if ch in ";|&{}" or (ch == "=" and self.expression):
            self.fresh = True
        self.out.append(ch)
        return i + 1

    def single(self, i: int, escapes: bool) -> int:
        """A '...' string from its first quote on; `escapes`: $'...'."""
        text, one = self.text, re.escape(self.one)
        pattern = r"(?:\\.|[^'\\])*" if escapes else rf"(?:[^{one}]|[{one}][{one}])*" if self.ps else r"[^']*"
        m = re.compile(pattern, re.S).match(text, i + 1)
        body = m.group(0)
        if escapes:
            body = re.sub(r"\\(.)", lambda q: _LINE_END if q.group(1) in "nr" else q.group(1), body, flags=re.S)
        elif self.ps:
            body = re.sub(rf"([{one}])[{one}]", r"\1", body)
        self.out.append(self.inside("'" + body.translate(_IN_ONE) + "'"))
        self.glued = m.end() + 1
        return m.end() + 1

    def end_of(self, word: str, dash: bool, i: int) -> tuple[int, int]:
        """(start, end) of the line that closes a here-document whose body starts at `i`; (-1, -1): there is none."""
        if self.ends is None:
            self.ends, at = {}, 0
            for line in self.text.split("\n"):
                self.ends.setdefault(line.lstrip("\t"), []).append((at, at + len(line)))
                at += len(line) + 1
        places = self.ends.get(word, [])
        for start, end in places[bisect.bisect_left(places, (i, 0)):][:50]:
            if dash or end - start == len(word):
                return start, end
        return -1, -1

    def past_bodies(self, i: int) -> int:
        """Past the bodies of the here-documents of the line that ends before `i`."""
        docs, self.docs = self.docs, []
        for word, dash, expands in docs:
            start, end = self.end_of(word, dash, i)
            if start < 0:
                return i                            # not one, or never closed: the lines stay to be judged
            body = self.text[i:start]
            i = min(len(self.text), end + 1)
            self.bodies.append((len(self.out), body))
            self.out.append('echo "' + body.translate(_IN_TWO) + '"\n' if expands and re.search(r"\$\(|`", body) and not self.strings else "")
        return i
