"""agent/native/window.py: an input never lands on a control that is not what it was read as."""
from types import SimpleNamespace

from agent.native.window import Window


def window_that_read(cid, ct, name):
    w = Window.__new__(Window)
    w._read_as = {cid: (ct, name)}
    return w


def test_a_button_renamed_since_the_read_is_stale():
    w = window_that_read("3", "ButtonControl", "Save")
    control = {"id": "3", "kind": "click"}
    assert w._stale(control, SimpleNamespace(ControlTypeName="ButtonControl", Name="Save")) is None
    assert w._stale(control, SimpleNamespace(ControlTypeName="ButtonControl", Name="Delete")) == \
        {"why": "stale", "now": "'Delete' now"}
    assert w._stale(control, SimpleNamespace(ControlTypeName="EditControl", Name="Save"))["why"] == "stale"


def test_a_fields_name_may_follow_what_it_holds():
    w = window_that_read("4", "EditControl", "Search")
    assert w._stale({"id": "4", "kind": "fill"},
                    SimpleNamespace(ControlTypeName="EditControl", Name="hello")) is None


def test_two_items_the_vision_model_would_find_by_the_same_words_are_ambiguous():
    w = Window.__new__(Window)
    box = (0, 0, 100, 100)
    w.elements = {"1": {"box": box, "label": "Report", "role": "listitem", "point": None, "image": None},
                  "2": {"box": box, "label": "Report", "role": "listitem", "point": None, "image": None}}
    assert w._click_seen(w.elements["1"]) == (False, {"why": "ambiguous", "count": 2})
