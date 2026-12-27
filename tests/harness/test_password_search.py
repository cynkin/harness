"""The password search (sight.password_boxes) and the choice between censored and uncensored pictures
([screen] passwords). UI Automation and control are faked; nothing here looks at a real window."""
import sys
import time
from types import SimpleNamespace

import pytest
from PIL import Image

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

from _ctypes import COMError  # noqa: E402

from agent import primitives  # noqa: E402
from agent.native import sight  # noqa: E402
from cuse import config as config_module, schema  # noqa: E402
from cuse.app import store  # noqa: E402
from cuse.config import Config  # noqa: E402
from cuse.tools import screen  # noqa: E402
from cuse.types import Context  # noqa: E402

E_FAIL, GONE = -2147467259, -2147220991


def com_error(code=E_FAIL):
    return COMError(code, "error", (None, None, None, 0, None))


class Listed(list):
    Length = property(len)
    GetElement = list.__getitem__


class El:
    """One element: `whole` and `level` are what listing its children raises, in the read of everything and level by level."""

    def __init__(self, *kids, password=False, box=(0, 0, 10, 10), whole=None, level=None):
        self.kids, self.password, self.whole, self.level = kids, password, whole, level
        self.CachedBoundingRectangle = SimpleNamespace(**dict(zip(("left", "top", "right", "bottom"), box)))

    def GetCachedPropertyValue(self, _):
        if isinstance(self.password, Exception):
            raise self.password
        return self.password

    def GetCachedChildren(self):
        if self.whole:
            raise self.whole
        return Listed(self.kids) if self.kids else None

    def FindAllBuildCache(self, *_):
        if self.level:
            raise self.level
        return Listed(self.kids)


def client(top, whole=None, asked=None):
    """`whole`: what the one request for the whole window raises. `asked`: a list that gets the scope of each request."""
    def element(_, request):
        if asked is not None:
            asked.append(request.TreeScope)
        if whole and request.TreeScope == sight.TREE_SUBTREE:
            raise whole
        return top
    return SimpleNamespace(CreateCacheRequest=lambda: SimpleNamespace(AddProperty=lambda p: None), RawViewCondition="raw",
                           CreateTrueCondition=lambda: None, ElementFromHandleBuildCache=element)


def search(top, whole=None, until=None):
    return sight._password_fields(client(top, whole), 1, time.monotonic() + 5 if until is None else until)


PIN = (5, 6, 50, 20)
WHOLE, LEVELS = sight.TREE_SUBTREE, sight.TREE_ELEMENT


@pytest.fixture(autouse=True)
def nothing_remembered(monkeypatch):
    monkeypatch.setattr(sight, "_no_whole", set(), raising=False)


def test_fields_at_any_depth_are_found():
    assert search(El(El(El(password=True, box=PIN)), El())) == [PIN]
    assert search(El(El())) == []


def test_a_window_too_big_for_one_request_is_searched_level_by_level():
    """Word: the request for everything fails, and there the system's own search finds nothing and says no error."""
    assert search(El(El(El(password=True, box=PIN))), whole=com_error()) == [PIN]
    assert search(El(El(password=True, box=PIN), whole=com_error())) == [PIN]


def test_a_part_that_cannot_be_listed_is_no_answer():
    assert search(El(El(level=com_error())), whole=com_error()) is None


def test_a_part_that_went_away_holds_no_field():
    assert search(El(El(level=com_error(GONE)), El(password=True, box=PIN)), whole=com_error()) == [PIN]


def test_a_search_out_of_time_is_no_answer():
    assert search(El(El()), until=time.monotonic() - 1) is None


def test_an_element_that_does_not_tell_is_not_taken_for_safe():
    assert search(El(El(password=com_error(), box=PIN))) == [PIN]


def test_a_field_without_a_size_has_nothing_to_paint():
    assert search(El(El(password=True, box=(5, 5, 5, 5)))) == []


@pytest.fixture
def look(monkeypatch):
    """look(top, whole, hwnd, pid) -> (the boxes, the scopes asked for)."""
    def look(top, whole=None, hwnd=1, pid=70, until=None):
        asked = []
        monkeypatch.setattr(sight, "_pid", lambda h: pid)
        return sight._password_fields(client(top, whole, asked), hwnd, time.monotonic() + 5 if until is None else until), asked
    return look


def test_a_window_that_refused_the_whole_is_not_asked_for_it_again(look):
    word = El(El(El(password=True, box=PIN)))
    assert look(word, com_error()) == ([PIN], [WHOLE, LEVELS])
    assert look(word, com_error()) == ([PIN], [LEVELS])
    assert look(El(), hwnd=2) == ([], [WHOLE])                      # another window


def test_a_whole_that_fails_while_it_is_walked_is_remembered_too(look):
    broken = El(El(password=True, box=PIN), whole=com_error())
    assert look(broken) == ([PIN], [WHOLE, LEVELS])
    assert look(broken) == ([PIN], [LEVELS])


def test_a_reused_handle_misses_no_field(look):
    look(El(), com_error())
    other = El(El(password=True, box=PIN))
    assert look(other) == ([PIN], [LEVELS])                         # same program: slower, never blind
    assert look(other, pid=71) == ([PIN], [WHOLE])                  # another program: asked afresh


def test_a_remembered_window_that_gives_no_answer_is_asked_afresh(look):
    look(El(), com_error())
    assert look(El(El()), until=time.monotonic() - 1) == (None, [LEVELS])
    assert look(El(El(password=True, box=PIN))) == ([PIN], [WHOLE])


# ------------------------------------------------------------------ censored or uncensored

def context(tmp_path, **screen_table):
    cfg = Config()
    cfg.screen = {"send": "window", **screen_table}
    ctx = Context(goal="", session=SimpleNamespace(dir=tmp_path), workdir=tmp_path, config=cfg)
    ctx.state["driver_sees"] = True
    return ctx


@pytest.fixture
def window(monkeypatch):
    asked = []
    monkeypatch.setattr(primitives, "_shown", lambda h: True)
    monkeypatch.setattr(primitives, "window_rect", lambda h: (0, 0, 100, 80))
    monkeypatch.setattr(primitives, "window_pixels", lambda h, steady=True: (Image.new("RGB", (100, 80), "white"), (0, 0, 100, 80)))
    monkeypatch.setattr(sight, "password_boxes", lambda h, wait=None: asked.append(h) or [PIN])
    return asked


def test_censored_is_the_default_and_paints(window, tmp_path):
    shot = screen._capture(context(tmp_path), 7)
    assert window == [7] and shot.checked and shot.censored and shot.image.getpixel((20, 10)) == (0, 0, 0)


def test_uncensored_neither_searches_nor_paints(window, tmp_path):
    ctx = context(tmp_path, passwords="uncensored")
    shot = screen._capture(ctx, 7)
    assert window == [] and shot.checked and not shot.censored and not shot.blacked
    assert shot.image.getpixel((20, 10)) == (255, 255, 255)
    assert screen.offer_image(ctx, shot, {})["uncensored"] is True


@pytest.mark.parametrize("value", ["", "no", None, True, "off"])
def test_only_the_word_itself_turns_it_off(window, tmp_path, value):
    assert screen._capture(context(tmp_path, passwords=value), 7).censored and window == [7]


def test_the_model_is_told_which_it_is(tmp_path):
    from cuse import driver_images
    path = tmp_path / "a.png"
    Image.new("RGB", (20, 20)).save(path)

    def said(**more):
        event = {"seq": 1, "type": "tool", "name": "look", "data": {"image_path": str(path), "surface": "window 7", **more}}
        out = driver_images.attach([(1, {"role": "tool", "content": "x"})], [event])
        return out[-1]["content"][0]["text"]
    assert "passwords are blacked out" in said()
    assert "blacked out" not in said(uncensored=True)


def test_the_choice_is_read_from_the_home_file_and_checked(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('[screen]\npasswords = "uncensored"\n', encoding="utf-8")
    assert config_module.load(path).screen == {"send": "window", "passwords": "uncensored"}
    assert schema.check('[screen]\npasswords = "uncensored"') == []
    assert schema.check('[screen]\npasswords = "maybe"')


def test_a_project_file_may_only_censor():
    cfg = Config()
    config_module.narrow(cfg, {"screen": {"passwords": "uncensored"}})
    assert cfg.screen.get("passwords") != "uncensored" and cfg.ignored
    cfg.screen["passwords"] = "uncensored"
    config_module.narrow(cfg, {"screen": {"passwords": "censored", "send": "never"}})
    assert (cfg.screen["passwords"], cfg.screen["send"]) == ("censored", "never")


def test_the_app_saves_the_choice(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "ask"\n', encoding="utf-8")
    assert store.settings(config_module.load(path))["screen"]["passwords"] == "censored"
    store.save_settings({"screen": {"passwords": "uncensored"}}, config_module.load(path), path)
    assert store.settings(config_module.load(path))["screen"]["passwords"] == "uncensored"
    for wrong in ({"passwords": "x"}, {"send": "window"}, "uncensored"):
        with pytest.raises(ValueError):
            store.save_settings({"screen": wrong}, config_module.load(path), path)
