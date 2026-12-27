"""primitives.type_text: keys of the layout in front, four at a time, and Unicode input one by one for the rest
(issue 102). user32 is stood in: a small layout, and nothing is sent."""
import ctypes
import os
from types import SimpleNamespace

import pytest

if os.name != "nt":
    pytest.skip("Windows input", allow_module_level=True)

from agent import primitives
from agent.native import own, stop

MULTILINE, PASSWORD, READONLY = 0x4, 0x20, 0x800
SHIFT, CTRL, ALT, ALTGR, CAPS = 0x10, 0x11, 0x12, 0xA5, 0x14
UP, UNICODE, EXTENDED = 2, 4, 1

# vk: (plain, with Shift, with AltGr); a list is a dead key
KEYS = {ord(c): (c.lower(), c, None) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
KEYS |= {0x20: (" ", " ", None), 0x31: ("1", "!", None), 0x45: ("e", "E", "\u20ac"), 0xDB: (["^"], "{", None), 0x6B: ("+", "+", None)}
NO_CAPS = (0x20, 0xDB)


class Keyboard:
    """The user32 calls type_text makes. `batches`: what each SendInput got, as (vk, scan, flags)."""

    def __init__(self):
        self.batches, self.log, self.caps, self.held, self.layout = [], [], False, (), 0x04090409
        self.answers, self.takes, self.now = (lambda: 1), None, 0.0
        self.cls, self.style, self.whole = "Chrome_WidgetWin_1", MULTILINE, []
        self.takes_whole = lambda: 1        # the answer to a text sent whole
        self.focus_at = 0.0                 # when a window gets the keyboard

    def SendInput(self, n, events, size):
        assert size == ctypes.sizeof(primitives._Input)
        array = ctypes.cast(events, ctypes.POINTER(primitives._Input * n)).contents
        self.batches.append([(e.ki.wVk, e.ki.wScan, e.ki.dwFlags) for e in array])
        self.log.append("send")
        return n if self.takes is None else min(n, self.takes)

    def GetGUIThreadInfo(self, thread, info):
        info._obj.hwndFocus = 77 if self.now >= self.focus_at else None
        return 1

    def GetWindowThreadProcessId(self, hwnd, pid):
        return 5

    def GetKeyboardLayout(self, thread):
        assert thread == 5
        return self.layout

    def VkKeyScanExW(self, c, layout):
        for vk, chars in KEYS.items():
            for n, typed in enumerate(chars):
                if c.value in (typed or ()):
                    return vk | (0, 1, 6)[n] << 8
        return -1

    def MapVirtualKeyExW(self, vk, kind, layout):
        return vk & 0x7F

    def ToUnicodeEx(self, vk, scan, state, out, size, flags, layout):
        assert flags == 4, "the question must not change what the person types next"
        shift, altgr = bool(state[SHIFT]), bool(state[CTRL] and state[ALT])
        plain, shifted, third = KEYS[vk]
        if isinstance(plain, list) and not shift and not altgr:
            return -1
        if state[CAPS] and vk not in NO_CAPS:       # a layout whose Caps Lock shifts the digits too
            shift = not shift
        typed = third if altgr else shifted if shift else plain
        if not typed:
            return 0
        out.value = typed
        return 1

    def GetKeyState(self, vk):
        return int(vk == CAPS and self.caps)

    def GetAsyncKeyState(self, vk):
        return -32768 if vk in self.held else 0

    def GetClassNameW(self, hwnd, out, size):
        out.value = self.cls
        return len(self.cls)

    def GetWindowLongW(self, hwnd, which):
        assert which == -16
        return self.style

    def SendMessageTimeoutW(self, *a):
        if a[1] == 0xC2:                    # EM_REPLACESEL
            assert a[0].value == 77 and a[2] == 1, "to the field with the keyboard, and it can be undone"
            self.whole.append(a[3].value)
            self.log.append("whole")
            return self.takes_whole()
        self.log.append("ask")
        return self.answers()

    def sleep(self, s):
        self.log.append("sleep")
        self.now += s

    def text(self):
        """What the app gets."""
        out, down = [], set()
        for vk, scan, flags in (e for b in self.batches for e in b):
            if flags & UNICODE:
                assert vk == 0
                if not flags & UP:
                    out.append(scan)
                continue
            (down.discard if flags & UP else down.add)(vk)
            if vk in (SHIFT, CTRL, ALTGR) or flags & UP:
                continue
            assert scan
            level = 2 if ALTGR in down else int((SHIFT in down) != (self.caps and vk not in NO_CAPS))
            out.append(ord(KEYS[vk][level]))
        assert not down, "a key stayed down"
        return b"".join(u.to_bytes(2, "little") for u in out).decode("utf-16-le")

    def unicode(self):
        return [b for b in self.batches if any(f & UNICODE for _, _, f in b)]


@pytest.fixture
def kb(monkeypatch):
    k = Keyboard()
    for name in ("SendInput", "GetGUIThreadInfo", "GetWindowThreadProcessId", "GetKeyboardLayout", "VkKeyScanExW", "MapVirtualKeyExW",
                 "ToUnicodeEx", "GetKeyState", "GetAsyncKeyState", "SendMessageTimeoutW",
                 "GetClassNameW", "GetWindowLongW"):
        monkeypatch.setattr(ctypes.windll.user32, name, lambda *a, _f=getattr(k, name): _f(*a), raising=False)
    monkeypatch.setattr(own, "refuse_keys", lambda: None)
    monkeypatch.setattr(stop, "now", lambda: False)
    monkeypatch.setattr(primitives, "time", SimpleNamespace(sleep=k.sleep, monotonic=lambda: k.now))
    return k


def type_text(text):
    primitives.type_text.__wrapped__(text)          # past conftest's guard: user32 is stood in


def test_letters_go_as_keys_four_at_a_time_and_each_batch_is_read_before_the_next(kb):
    type_text("hello World{1!")
    assert kb.text() == "hello World{1!"
    assert kb.unicode() == []
    assert [sum(1 for vk, _, f in b if not f & UP and vk != SHIFT) for b in kb.batches] == [4, 4, 4, 2]
    assert kb.log == ["send", "sleep", "ask"] * 4


def test_caps_lock_does_not_change_the_text(kb):
    kb.caps = True
    type_text("aB 1!")
    assert kb.text() == "aB 1!" and kb.unicode() == []


def test_altgr_characters_go_as_their_key(kb):
    type_text("a\u20acb")
    assert kb.text() == "a\u20acb" and kb.unicode() == []
    assert (ALTGR, 0x38, EXTENDED) in kb.batches[0]       # the right Alt key


@pytest.mark.parametrize("c", ["^", "\u00e9", "\u4e2d", "\n", "\t", "+"])
def test_what_no_key_types_goes_as_unicode_alone_and_in_order(kb, c):
    """A dead key, letters the layout lacks, a line break and a tab as before, and the keypad, which hangs on Num Lock."""
    type_text(f"ab{c}{c}cd")
    assert kb.text() == f"ab{c}{c}cd"
    assert [len(b) for b in kb.unicode()] == [2, 2]
    assert kb.log == ["send", "sleep", "ask"] * 4


def test_the_two_halves_of_an_emoji_are_read_one_by_one(kb):
    type_text("\U0001F600\r\nx")
    assert kb.text() == "\U0001F600\nx"
    assert len(kb.unicode()) == 3


@pytest.mark.parametrize("layout", [0, 0x04110411, 0x042A042A])
def test_a_layout_that_combines_letters_or_none_gets_unicode(kb, layout):
    kb.layout = layout
    type_text("abc")
    assert kb.text() == "abc" and len(kb.unicode()) == 3


def test_a_held_modifier_is_waited_for_and_never_makes_a_shortcut(kb):
    kb.held = (CTRL,)
    type_text("abcdef")
    assert kb.text() == "abcdef" and len(kb.unicode()) == 6     # as before: the character itself
    assert kb.now < 1                                           # waited for once, not at each character
    kb.batches.clear()
    kb.held = ()
    type_text("ab")
    assert kb.unicode() == []


def test_a_late_answer_is_waited_for_twice(kb):
    def late():
        kb.now += 0.05
        return 1
    kb.answers = late
    type_text("ab")
    assert kb.log == ["send", "sleep", "ask", "sleep", "ask"]


def test_an_app_that_never_reads_is_said_and_not_typed_into_further(kb):
    def none():
        kb.now += 0.1
        return 0
    kb.answers = none
    with pytest.raises(TimeoutError, match="4 of 12"):
        type_text("abcdefghabcd")
    assert len(kb.batches) == 1 and 4 < kb.now < 7


def test_a_question_that_is_refused_at_once_is_no_reason_to_wait(kb):
    kb.answers = lambda: 0
    type_text("ab")
    assert kb.log == ["send", "sleep", "ask"]


def test_shift_is_let_go_when_windows_takes_part_of_a_batch(kb):
    kb.takes = 1
    type_text("A")
    assert len(kb.batches) == 2
    assert SHIFT in [vk for vk, _, _ in kb.batches[1]] and all(f & UP for _, _, f in kb.batches[1])


def test_the_checks_run_before_every_batch(kb, monkeypatch):
    checked = []
    monkeypatch.setattr(primitives, "check_unlocked", lambda: checked.append("lock"))

    def front():
        checked.append("own")
        if len(kb.batches) == 1:
            raise own.OwnWindow()
    monkeypatch.setattr(own, "refuse_keys", front)
    with pytest.raises(own.OwnWindow):
        type_text("abcdefgh")
    assert kb.text() == "abcd" and checked == ["lock", "own"] * 2


# ---------------------------------------------------------------- a rich text page takes the text whole

def test_a_rich_text_page_gets_the_text_whole_and_no_key(kb):
    """Notepad's page loses keys that come right after a space, however they are parted (issue 102)."""
    kb.cls = "RichEditD2DPT"
    type_text("cuse live check, \u00e9 \U0001F600")
    assert kb.whole == ["cuse live check, \u00e9 \U0001F600"] and kb.batches == []


@pytest.mark.parametrize("cls,style,text", [
    ("RichEdit50W", 0, "abc"), ("RichEdit50W", MULTILINE | PASSWORD, "abc"), ("RichEdit50W", MULTILINE | READONLY, "abc"),
    ("Edit", MULTILINE, "abc"), ("_WwG", MULTILINE, "abc"), ("RichEditD2DPT", MULTILINE, "a\nb"), ("RichEditD2DPT", MULTILINE, "a\tb")])
def test_everything_else_still_gets_keys(kb, cls, style, text):
    """One line, a password, read only, other classes; and a line break or a Tab, which the app may act on."""
    kb.cls, kb.style = cls, style
    type_text(text)
    assert kb.whole == [] and kb.text() == text


def test_a_page_that_refuses_the_whole_text_at_once_gets_keys(kb):
    kb.cls, kb.takes_whole = "RichEditD2DPT", lambda: 0
    type_text("abc")
    assert kb.text() == "abc"


def test_a_page_that_does_not_answer_is_not_typed_into_again(kb):
    """It may still take the text in: keys as well would write it twice."""
    def none():
        kb.now += 5
        return 0
    kb.cls, kb.takes_whole = "RichEditD2DPT", none
    with pytest.raises(TimeoutError, match="may not have arrived"):
        type_text("abc")
    assert len(kb.whole) == 1 and kb.batches == []


@pytest.mark.parametrize("where,name", [(primitives, "check_unlocked"), (own, "refuse_keys")])
def test_the_checks_run_before_the_whole_text(kb, monkeypatch, where, name):
    def refuse():
        raise own.OwnWindow()
    monkeypatch.setattr(where, name, refuse)
    kb.cls = "RichEditD2DPT"
    with pytest.raises(own.OwnWindow):
        type_text("abc")
    assert kb.whole == []


def test_the_keyboard_is_waited_for_right_after_the_app_came_in_front(kb):
    """Seen on Notepad: for 5 to 20 ms no window has the keyboard, then its page does."""
    kb.cls, kb.focus_at = "RichEditD2DPT", 0.02
    type_text("cuse live")
    assert kb.whole == ["cuse live"] and kb.batches == [] and kb.now < 0.05


def test_an_app_that_gives_no_window_the_keyboard_is_waited_for_once_and_briefly(kb, monkeypatch):
    kb.focus_at = 99
    monkeypatch.setattr(own, "foreground", lambda: 55)
    type_text("abcdefgh")
    assert kb.text() == "abcdefgh" and kb.now < 0.2


def test_keys_sent_just_before_are_read_before_the_whole_text(kb):
    """Windows hands an app a message before the keys that wait: a Ctrl+A and Delete would take the new text away."""
    kb.cls = "RichEditD2DPT"
    type_text("abc")
    assert kb.log == ["sleep", "ask", "whole"] and kb.now < 0.02


def test_a_page_that_reads_nothing_gets_no_whole_text(kb):
    def none():
        kb.now += 0.1
        return 0
    kb.cls, kb.answers = "RichEditD2DPT", none
    with pytest.raises(TimeoutError, match="nothing was sent"):
        type_text("abc")
    assert kb.whole == [] and kb.batches == []
