"""A batch file (.bat, .cmd) as cmd.exe reads it, for the gate (issue 95).

The gate's rules know the lines of PowerShell and of a Unix shell. `plain` writes a batch file out as such lines, one simple
command on each: comments, labels and `@` gone, carets and `%VAR%` resolved, the commands of `if`, `for`, `call`, `start` and
`( )` blocks standing alone. Nothing is run. It is a reading, not an interpreter: `goto` is not followed (every line is
judged), a variable holds what the file last gave it, and what is typed or worked out at run time (`set /p`, `set /a`, `%1`) is
not known. It goes over the text twice, forward only; what variables and `for` lists may add to it is bounded, and a file
past a bound is not read in part: `plain` raises TooTangled, and the gate refuses it."""
import copy
import os
import re

SUFFIXES = (".bat", ".cmd")
VALUE_CHARS, ADDED_CHARS = 32_767, 200_000       # of one variable (Windows holds no more); by all of them together, and `for` lists


class TooTangled(Exception):
    """Commands nested, or written with variables, past what is read. Its text, if any, says what to change."""


# Few words: the gate cuts a reason short.
_LONG = "shorter variables and lists needed: this batch file's are too long"
_OPEN_REM = "a `rem` in the batch file ends in ^, remove it"
_REM = re.compile(r"[\s;,=@]*rem(?:[\s;,=]+(?![\s;,=&|])|[\s;,=]*\Z)", re.I)      # a line that is a comment to its end

_LABEL = re.compile(r"[\s;,=]*:")
_REF = re.compile(r"%%|%~[a-z$:]*(?P<own>\d)|%(?P<arg>[\d*])|%(?P<name>[^%\n:]+)(?::(?P<cut>[^%\n]*))?%", re.I)
_LATE = re.compile(r"!(?P<name>[^!\n:]+)(?::(?P<cut>[^!\n]*))?!")
_SLICE = re.compile(r"~\s*(-?\d+)?\s*(?:,\s*(-?\d+)\s*)?\Z")
_WORD = r'(?:"[^"]*"|[^\s"=,;])'
_IF = re.compile(rf"if[\s,;=]+(?:/i\s+)?(?:not\s+)?(?:/i\s+)?(?:(?:exist|defined|errorlevel|cmdextversion)\s+{_WORD}+"
                 rf"|{_WORD}*\s*(?:==|(?<=[\s\"])(?:equ|neq|lss|leq|gtr|geq)(?=[\s\"]))\s*{_WORD}*)(?=[\s\"(,;=]|\Z)[\s,;=]*", re.I)
_FOR_IN = re.compile(r"for[\s,;=].*?%\S+[\s,;=]+in[\s,;=]*\Z", re.I | re.S)
_FOR = re.compile(r"for[\s,;=](?P<how>.*?)%(?P<var>\S)[\s,;=]+in[\s,;=]*\x01(?P<items>[^\x02]*)\x02[\s,;=]*do(?=[\s(@,;=]|\Z)\s*", re.I | re.S)
_ELSE = re.compile(r"else(?=[\s(@,;=]|\Z)\s*", re.I)
_CALL = re.compile(r"call(?=[\s:,;=]|\Z)\s*", re.I)
_START = re.compile(r"start(?=[\s/\",;=]|\Z)[\s,;=]*(?:\"[^\"]*\"\s*)?(?:/(?:d|affinity|node|machine)\s+(?:\"[^\"]*\"|\S+)\s*|/[a-z]+\s*)*", re.I)
_SET = re.compile(r"set\s+(?:\"(?P<a>[^\"=/][^\"=]*)=(?P<b>.*)\"[^\"]*|(?P<c>[^\s\"=/][^=]*)=(?P<d>.*))\Z", re.I | re.S)
_SETS = re.compile(r"(?:^|(?<=[\s(&|@;,=]))set\s+\"?([^\s\"=/&|%][^\"=&|%]{0,100})=([^&|<>]*)", re.I)
_PARTS = re.compile(r"[&|<>^()!%\n]")                    # signs that may take a line apart
_SIGN = re.compile("[\U000F0000-\U000FFFFD]")
_GLUED = re.compile(r"(?:(?P<say>echo)[.:,;(\[+=/\\]|(?P<name>[a-z][\w-]*(?:\.exe)?)(?=/)|(?P<path>\"[^\"]*[^\"/\\]\"|[^\s\"/<>|]*\\[\w-]+\.exe)(?=/)|(?P<dir>cd|chdir|md|mkdir|rd|rmdir|pushd|del|dir|type)(?=[.\\]))", re.I)
_CD = re.compile(r"(cd|chdir)\s+(?:/d\s+)?(?P<to>[^\"\s|<>][^\"|<>]*|\"[^\"]*\")", re.I)
_NOWHERE = re.compile(r"\d?>>?\s*nul(?![\w.\\])", re.I)
_FIRST_TO = re.compile(r"(?:\d?(?:>>?|<)\s*(?:\"[^\"]*\"|[^\s\"<>]+)\s*)+", re.I)
# A shell that is given the rest of the line as a command: an operator escaped here is one there.
_SHELL = re.compile(r"(?:\"[^\"]*[\\/]|[^\s\"]*[\\/]|\")?(?:cmd(?:\.exe)?\"?(?=[\s/,;=]).*?/[ckr]|(?:powershell|pwsh)(?:\.exe)?\"?(?=\s))", re.I | re.S)
_HEADS = ("if", "for", "else")
_ESCAPED = str.maketrans("&|<>()\"'#`", "\x0e\x0f\x10\x11\x12\x13    ")       # after a caret: a letter here, but itself again in a variable
_LIVE = str.maketrans("\x0e\x0f\x10\x11\x12\x13", "&|<>()")
_LETTERS = str.maketrans("\x0e\x0f\x10\x11\x12\x13", "_" * 6)
_QUOTES_AWAY = str.maketrans("&|<>()'`#", "_" * 6 + "  _")
_AS_IS = {"path", "pathext", "psmodulepath"}             # long, and no rule needs what they hold


def plain(text: str, path) -> str:
    """The commands of the batch file `path`, whose text is `text`, one on each line."""
    first = _Reader(text, path, {})
    first.read()
    return "\n".join(_Reader(text, path, first.values).read())      # `goto` can put a line's `set` below it


class _Reader:
    def __init__(self, text: str, path, before: dict):
        self.lines = text.replace("\0", "").lstrip("\ufeff").replace("\r", "").split("\n")      # cmd passes over a carriage return
        self.folder, self.path = str(path.parent), str(path)
        self.values, self.before, self.loops = {}, before, {}      # before: what the first reading ended with
        self.kept: dict[str, str] = {}              # sign in a line: the old value of the variable that a `set` adds to
        self.late = "enabledelayedexpansion" in text.lower()
        self.room, self.out = ADDED_CHARS, []

    # ---- variables

    def value(self, name: str, cut: str | None, own: bool = False) -> str | None:
        """What `%name:cut%` stands for; None: the text stays as it is (a PATH, and what it is made of).
        `own`: in a `set` of that same name. Then it starts from what this reading knows, or the list would double, and costs little."""
        name = name.lower().lstrip()                # `set A =x` is the variable `A `, not `A`
        if name in _AS_IS:
            return None
        held = self.values.get(name, None if own else self.before.get(name))
        if held is None:
            held = {"cd": ".", "errorlevel": "0", "random": "0"}.get(name)
        if held is None:
            held = os.environ.get(name, "")           # nobody set it: nothing, as `sch%x%tasks` counts on
        self.room -= len(held) if cut else len(held) // 100 if own else 0          # the work on it, whatever is left of it
        if cut and (m := _SLICE.match(cut)):
            start, size = int(m.group(1) or 0), m.group(2)
            held = held[start:] if start < 0 else held[min(start, len(held)):]
            held = held if size is None else held[:int(size)]
        elif cut and "=" in cut:
            old, _, new = cut.partition("=")
            if old.startswith("*") and len(old) > 1:
                at = held.lower().find(old[1:].lower())
                held = held if at < 0 else new + held[at + len(old) - 1:]
            elif old:
                held = re.sub(re.escape(old), lambda _: new, held, flags=re.I)
        self.add("" if own else held)
        return held

    def add(self, text: str) -> None:
        """`text` comes into what is read; past the bounds the file is not read at all."""
        self.room -= len(text)
        if self.room < 0 or len(text) > VALUE_CHARS:
            raise TooTangled(_LONG)

    def keep(self, held: str) -> str:
        """A sign that stands for `held` in a line whose `set` adds to it, so that a long list is not read again at each line; the
        text itself where it may change how the line is taken apart."""
        if len(held) < 2 or _PARTS.search(held.replace("(x86)", "")) or held.count('"') % 2:
            self.add(held)
            return held
        sign = chr(0xF0000 + len(self.kept))
        self.kept[sign] = held
        return sign

    def back(self, text: str) -> str:
        """`text` with those signs as what they stand for."""
        return _SIGN.sub(lambda m: self.kept.get(m.group(0), m.group(0)), text)

    def expand(self, text: str) -> str:
        sets = [(m.start(2), m.end(2), m.group(1).lstrip().lower()) for m in _SETS.finditer(text)] if "%" in text else []
        seen = set()

        def one(m):
            if m.group(0) == "%%":
                return "%"
            if m.group("own") or m.group("arg"):
                if (m.group("own") or m.group("arg")) == "0":
                    how = m.group(0).lower()
                    return self.folder + "\\" if "p" in how and "n" not in how else self.path
                inside = text[m.start() - 1:m.start()].isalnum() and text[m.end():m.end() + 1].isalnum()
                return "" if inside else m.group(0)
            while sets and sets[0][1] <= m.start():
                sets.pop(0)
            name = m.group("name").lstrip().lower()
            own = bool(sets) and sets[0][0] <= m.start() and sets[0][2] == name
            held = self.value(name, m.group("cut"), own)
            if own and held is not None:
                if (name, sets[0][0]) in seen:      # `set A=%A%%A%` does add it
                    self.add(held)
                seen.add((name, sets[0][0]))
                return self.keep(held)
            return m.group(0) if held is None else held
        return _REF.sub(one, text) if "%" in text else text

    # ---- one simple command

    def command(self, text: str) -> list[str]:
        """The simple commands that `text`, a command with what may stand before it, comes down to."""
        for _ in range(50):
            text = text.lstrip(" \t@,;=\n\v\f")
            word = text[:5].lower()
            if word.startswith("if") and (m := _IF.match(text)):
                pass
            elif word.startswith("for") and (m := _FOR.match(text)):
                self.loop(m)
            elif word.startswith("else") and (m := _ELSE.match(text)):
                pass
            elif word.startswith("call") and (m := _CALL.match(text)):
                if text[m.end():m.end() + 1] == ":":
                    return []                       # a label of this file: its lines are judged anyway
                text = text[:m.end()] + self.expand(text[m.end():])            # call reads its line a second time
            elif word.startswith("start") and (m := _START.match(text)):
                pass
            else:
                break
            text = text[m.end():]
        else:
            raise TooTangled()
        if not text.strip():
            return []
        if _REM.match(text):                        # after `if x` or `else`; at a line's start `line` has seen it
            if self.joined:
                raise TooTangled(_OPEN_REM)                  # is the next line part of the comment?
            return []
        if m := _SET.match(text):
            name, value = (m.group("a") or m.group("c")).lstrip().lower(), m.group("b") if m.group("a") else m.group("d").strip()
            if self.shut and m.group("c"):
                value = value[:-1]                  # the quote that `line` put there
            value = self.back(value).translate(_LIVE)
            text = _SIGN.sub("", text)              # what it adds is enough here; where the variable is used, all of it stands
            m = _SET.match(text) or m
            if self.late and "!" in value:
                value, text = self.late_value(name, value), re.sub(rf"!{re.escape(name)}!", "", text, flags=re.I)
                m = _SET.match(text) or m
            if len(value) > VALUE_CHARS:
                raise TooTangled(_LONG)
            self.values[name] = value
            if m.group("c") and not re.search(r'["<>]', text):
                text = f'set "{m.group("c")}={m.group("d")}"'                  # a text that is kept, not a command after `a=b `
        if self.late and "!" in text:
            text = _LATE.sub(lambda m: m.group(0) if (v := self.value(m.group("name"), m.group("cut"))) is None else v, text)
        if (m := _FIRST_TO.match(text)) and m.end() < len(text):               # `> file command`: the name of the command first
            text = text[m.end():] + " " + m.group(0).strip()
        if m := _GLUED.match(text):
            text = m.group(0).rstrip(".:,;([+=/\\") + " " + text[m.end():]
        if m := _CD.match(text):                    # cd takes a name with spaces as it is
            to = m.group("to").strip().strip('"')
            text = f'{m.group(1)} "{to}"' + text[m.end():]
        text = _NOWHERE.sub(" ", text).replace("\x01", " ").replace("\x02", " ").translate(_LIVE if _SHELL.match(text) else _LETTERS).strip()
        return self.each(text) if text else []

    def late_value(self, name: str, value: str) -> str:
        """The value a `set name=` gives, with its `!VAR!` resolved."""
        seen = []

        def one(m):
            own = m.group("name").lstrip().lower() == name and not seen
            seen.extend([1] if own else [])
            held = self.value(m.group("name"), m.group("cut"), own)
            return m.group(0) if held is None else held
        return _LATE.sub(one, value)

    def loop(self, m) -> None:
        """Notes what the loop's variable stands for; the command that a `for /f` reads is judged as well."""
        how, given = m.group("how").lower(), m.group("items").strip()
        if not re.search(r"/f(?!\w)", how):
            plain_items = given.translate(_QUOTES_AWAY)
            self.loops[m.group("var")] = [] if re.search(r"/l(?!\w)", how) else re.findall(r'"[^"]*"|[^\s,;="]+', plain_items)
            return
        back, first = "usebackq" in how, given[:1]
        self.loops[m.group("var")] = []
        if first == ("`" if back else "'"):
            self.said += self.inner(given[1:].rstrip()[:-1] if given[1:].endswith(first) else given[1:])
        elif first == ("'" if back else '"'):
            text = given.strip(first)               # a text, taken apart into its words
            self.loops[m.group("var")] = [text, *text.split()[:1]]

    def inner(self, text: str) -> list[str]:
        """The commands of a line that stands inside another."""
        sub = copy.copy(self)                       # with the same variables and loops
        sub.lines, sub.at, sub.depth, sub.pipe, sub.joined, sub.shut, sub.out = [], 0, 0, False, False, False, []
        sub.line(text[1:] if text.startswith('""') else text)
        self.room = sub.room
        return sub.out

    def each(self, text: str) -> list[str]:
        """The command for every item of the `for` list whose variable it names."""
        m = re.search(r"%(?:~[a-z]*)?([a-z])(?!\w*%)", text, re.I) if self.loops and "%" in text else None
        items = self.loops.get(m.group(1)) if m else None
        if not items:
            return [text]
        said = []
        for item in items:
            one = re.sub(rf"%(?:~[a-z]*)?{m.group(1)}", lambda _: item.strip('"') if "~" in _.group(0) else item, text)
            self.add(one)
            said.append(one)
        return said

    # ---- the file

    def read(self) -> list[str]:
        self.at, self.depth, self.pipe, self.joined, self.shut = 0, 0, False, False, False
        while self.at < len(self.lines):
            line = self.lines[self.at]
            self.at += 1
            self.kept.clear()
            if (m := _REM.match(line)) and (ref := _REF.match(line, m.end())) and self.expand(ref.group(0)).strip(" \t;,=")[:1] in ("", "&", "|"):
                m = None                            # `rem %A% x`, where the variable ends the comment
            if not _LABEL.match(line) and not m:
                self.line(self.expand(line))
        return self.out

    def end(self, buf: list[str], pipe: bool = False) -> None:
        """A command is whole: written down, on the line of the one that is piped into it."""
        self.said: list[str] = []
        text = "".join(buf)
        buf.clear()
        done = self.command(text) if text.strip() else []
        self.joined = self.shut = False
        if self.kept:                               # `echo set A=%A%`: no `set` after all
            for said in (done, self.said):
                for n, one in enumerate(said):
                    if _SIGN.search(one):
                        said[n] = self.back(one)
                        self.add(said[n])
        self.out += self.said
        if self.pipe and done and self.out:
            self.out[-1] += " | " + done[0]
            done = done[1:]
        self.out += done
        self.pipe = pipe and (bool(done) or self.pipe)

    def line(self, text: str) -> None:
        buf: list[str] = []
        quote, i, items, head = False, 0, False, True             # items: inside a `for` list; head: the command may still be `rem`
        while True:
            if i >= len(text):
                if items and self.at < len(self.lines):           # a list may go on over lines
                    text, i, quote = self.expand(self.lines[self.at]), 0, False
                    self.at += 1
                    buf.append(" ")
                    continue
                break
            ch = text[i]
            i += 1
            if ch == '"':
                quote = not quote
                buf.append(ch)
            elif quote:
                buf.append("< " if ch == "<" and text[i:i + 1] == "<" else ch)
            elif ch == "^":
                if i >= len(text):                                # the line goes on in the next one
                    if self.at >= len(self.lines):
                        break
                    text, i, self.joined = self.expand(self.lines[self.at]), 0, True
                    self.at += 1
                    if not text:
                        break
                buf.append(text[i] if items else text[i].translate(_ESCAPED))      # in a list: `for /f` runs it, see `loop`
                i += 1
            elif items:
                buf.append("\x02" if ch == ")" else ch)
                items = ch != ")"
            elif ch == "&":
                if buf and buf[-1] in "<>":                       # 2>&1
                    buf.pop()
                    if buf and buf[-1].isdigit():
                        buf.pop()
                    i += 1
                    continue
                self.end(buf)
                head = True
            elif ch == "|":
                double = text[i:i + 1] == "|"
                i += double
                self.end(buf, not double)
                head = True
            elif ch == "(" and self.opens(buf):
                if _FOR_IN.match("".join(buf).lstrip(" \t@,;=")):
                    items = True
                    buf.append("\x01")
                else:
                    self.depth += 1
                    self.end(buf)
                    head = True
            elif ch == ")" and self.depth:
                self.depth -= 1
                self.end(buf)
                head = True
            elif ch in "()":
                buf.append(ch if text[i - 1:i + 4].lower() == "(x86)" or text[max(0, i - 5):i].lower() == "(x86)" else " ")
            elif head and ch in " \t,;=" and "".join(buf).strip(" \t@,;=").lower() == "rem":
                rest = text[i:].lstrip(" \t,;=")
                if rest[:1] not in ("&", "|"):                    # `rem & x` runs x; after a word all of it is a comment
                    buf.clear()
                    break
                buf.clear()
            else:
                head = head and len(buf) < 40
                buf.append(" " if ch in "'`" else "_" if ch == "#" else ch)
        if quote:
            buf.append('"')                                       # a quote ends with its line
            self.shut = True
        if "".join(buf).strip(" \t@,;=").lower() == "rem":
            buf.clear()
        self.end(buf)

    @staticmethod
    def opens(buf: list[str]) -> bool:
        """Does a `(` here open a block or a `for` list? Not in the words of a command, where it is a letter."""
        text = "".join(buf[:4096]).lstrip(" \t@,;=")
        if not text:
            return True
        if not text[:4].lower().startswith(_HEADS):
            return False
        for _ in range(20):                          # `if a==b for %%i in (`, `else if exist x (`
            m = _IF.match(text) or _FOR.match(text) or _ELSE.match(text)
            if not m:
                return bool(_FOR_IN.match(text))
            text = text[m.end():].lstrip(" \t@")
            if not text:
                return True
        return False
