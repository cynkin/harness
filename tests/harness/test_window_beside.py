"""The second window (docs/designs/app-looks.md), with pywebview stood in for: no window opens."""
import sys
from types import SimpleNamespace

import pytest

from cuse.app import window as w


class Event(list):
    def __iadd__(self, f):
        self.append(f)
        return self


class Window:
    def __init__(self, title, url, js_api=None, **kw):
        self.url, self.api, self.gone = url, js_api, False
        self.events = SimpleNamespace(shown=Event(), closing=Event())

    def load_url(self, url):
        self.url = url

    def destroy(self):
        self.gone = True
        for f in self.events.closing:
            f()


@pytest.fixture
def made(monkeypatch):
    windows, placed = [], []

    def create_window(*a, **kw):
        windows.append(Window(*a, **kw))
        return windows[-1]
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(
        settings={}, create_window=create_window, start=lambda **kw: None))
    monkeypatch.setattr(w, "_side_by_side", lambda *a: placed.append(a))
    return windows, placed


def test_the_second_window_is_the_other_look_on_the_same_server(made, tmp_path):
    windows, placed = made
    ended = []
    w.open_window("http://127.0.0.1:5000/?token=t", lambda: ended.append(1), tmp_path / "s")
    first = windows[0]
    first.api.open_beside("classic")
    assert [x.url for x in windows] == ["http://127.0.0.1:5000/?token=t",
                                        "http://127.0.0.1:5000/classic/?token=t&beside=1"]
    first.api.open_beside("classic")
    windows[1].api.open_beside("new")               # asked from the second: still two windows
    assert len(windows) == 2 and windows[1].url == "http://127.0.0.1:5000/?token=t&beside=1" and len(placed) == 3
    first.api.open_beside("http://example.com/")    # only the two looks
    assert len(windows) == 2 and len(placed) == 3

    windows[1].destroy()
    assert not ended and not first.gone             # closing it stops no run
    first.api.open_beside("classic")
    assert len(windows) == 3
    first.destroy()
    assert ended == [1] and windows[2].gone         # the app ends with its first window
