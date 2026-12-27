"""app_file_dialog through control (unified-control phase 4, part 4): Windows' own file dialog read once, filled and pressed.
Over the stand-in desktop of test_app_tools: no window, no input."""
import pytest

from cuse.tools import app

from .test_app_tools import Model, ctx, desk, new_ctx  # noqa: F401  (fixtures)

PATH = "C:\\w\\budget.xlsx"


@pytest.fixture
def dialog(desk, monkeypatch):
    """dialog(**how) -> (ctx, win, did): a Save dialog (77) over the app's window (10), worked through control."""
    def make(cls="#32770", acts="control", pressed="closes", keeps=True, button="Save"):
        rows = [{"kind": "fill", "role": "textbox", "label": "File name:", "value": "", "rid": 1},
                {"kind": "click", "role": "button", "label": "Cancel", "rid": 2}]
        if button:
            rows.append({"kind": "click", "role": "button", "label": button, "rid": 3})
        model = Model("Save As")
        model.rows, model.text = rows, []
        desk.add(77, "Save As", pid=100, owner=10, model=model)
        c, did = new_ctx(), []
        app._claim(c, 77, parent=10)
        app._touch(c, 77)
        win = app._surface(c, 77)
        monkeypatch.setattr(app, "_surface", lambda ctx, h: win if h == 77 else desk.window(h))
        monkeypatch.setattr(app, "_window_class", lambda h: cls)
        monkeypatch.setattr(app, "UNCHANGED_WAIT", 0.0)
        win.acts, win._by_control = acts, lambda el: acts == "control"

        def fill(w, control, text):
            did.append(("fill", text))
            rows[0]["value"] = text if keeps else "Untitled"
            return True, {"value": text, "rung": "pattern"}
        monkeypatch.setattr(app, "_fill_field", fill)
        monkeypatch.setattr(app, "_read_field", lambda el: rows[0]["value"])

        def act(control, text=None, option=None):
            did.append(("press", control["label"]))
            if pressed == "closes":
                del desk.windows[77]
            elif pressed == "asks":
                desk.add(78, "Confirm Save As", pid=100, owner=77)
            return True, {"rung": "pattern"}
        win.act = act
        read = win.observe

        def observe():
            did.append("read")
            state = read()
            state["fingerprint"] = app.native.fingerprint(state)       # the real one, which the press is compared by
            return state
        win.observe = observe
        return c, did
    return make


def test_the_dialog_is_read_once_filled_and_pressed(dialog):
    c, did = dialog()
    r = app.app_file_dialog({"path": PATH}, c)
    assert did == ["read", ("fill", PATH), ("press", "Save")]
    assert r.ok and r.changed and "pressed Save" in r.text and "window closed" in r.text
    assert "budget.xlsx" in r.text.split("window closed")[1]        # what is at the path now, as after app_fill


def test_a_question_it_asks_is_the_window_worked_in(dialog):
    c, did = dialog(pressed="asks")
    r = app.app_file_dialog({"path": PATH}, c)
    assert "Confirm Save As" in r.text and app._current(c) == 78 and did.count(("press", "Save")) == 1


def test_a_press_that_did_nothing_is_not_called_a_success(dialog):
    c, did = dialog(pressed="nothing")
    r = app.app_file_dialog({"path": PATH}, c)
    assert not r.changed and "nothing in the window changed" in r.text and "still open" in r.text
    assert did.count(("press", "Save")) == 1


def test_a_name_the_dialog_changed_back_is_not_pressed_on(dialog, monkeypatch):
    """A Save As puts its own default over the name a moment after it opens: Save would write the wrong file."""
    c, did = dialog(keeps=False)
    tries = []
    monkeypatch.setattr(app, "app_fill", lambda a, x: tries.append(a["text"]) or app._refuse("today's way"))
    app.app_file_dialog({"path": PATH}, c)
    assert tries == [PATH] and not [d for d in did if d[0] == "press"]


@pytest.mark.parametrize("how", [{"acts": "python"}, {"cls": "NUIDialog"}, {"button": ""}])
def test_everything_else_goes_step_by_step_as_before(dialog, monkeypatch, how):
    c, _ = dialog(**how)
    steps = []
    monkeypatch.setattr(app, "app_fill", lambda a, x: steps.append("fill") or app._refuse("enough"))
    app.app_file_dialog({"path": PATH}, c)
    assert steps == ["fill"]


def test_a_locked_screen_is_noticed_before_the_press(dialog, desk, monkeypatch):
    c, did = dialog()
    fill = app._fill_field
    monkeypatch.setattr(app, "_fill_field", lambda *a: (fill(*a), setattr(desk, "is_locked", True))[0])
    r = app.app_file_dialog({"path": PATH}, c)
    assert not r.ok and not [d for d in did if d[0] == "press"]
