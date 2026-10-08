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


def _read(w, elements, read_as):
    """One read's maps, numbered as Window._read numbers them."""
    w.elements, w._read_as = elements, read_as
    controls = [{"id": cid, "kind": "click", "role": "button", "label": name}
                for cid, (_, name) in read_as.items()]
    w._stamp(controls)
    return controls


def test_a_control_from_an_earlier_read_finds_the_element_that_read_saw():
    # agent-desktop's snapshot-stamped refs: ids are numbers in a read, so the
    # read after a click that did nothing numbered another control "2".
    w = Window.__new__(Window)
    save = SimpleNamespace(ControlTypeName="ButtonControl", Name="Save")
    delete = SimpleNamespace(ControlTypeName="ButtonControl", Name="Delete")
    first = _read(w, {"1": "undo", "2": save}, {"1": ("ButtonControl", "Undo"), "2": ("ButtonControl", "Save")})
    _read(w, {"2": delete}, {"2": ("ButtonControl", "Delete")})
    element, read_as = w._element(first[1])
    assert element is save and read_as["2"] == ("ButtonControl", "Save")
    assert w._stale(first[1], element, read_as) is None
    assert w._element({"id": "2"})[0] is delete                 # no stamp: the latest read


def test_a_control_from_a_read_no_longer_kept_is_refused():
    from agent.native import window as native
    w = Window.__new__(Window)
    w.background, w.opened = False, ()
    old = _read(w, {"1": "x"}, {"1": ("ButtonControl", "Go")})
    for _ in range(native.SNAPSHOTS_KEPT):
        _read(w, {"1": "y"}, {"1": ("ButtonControl", "Go")})
    assert w._element(old[0]) == (None, None)
    assert w.act(old[0]) == (False, {"why": "stale", "now": "from a read too long ago"})
    assert len(w._snapshots) == native.SNAPSHOTS_KEPT


def test_the_next_rung_of_a_click_is_not_made_on_a_control_that_changed():
    w = Window.__new__(Window)
    w._rung, w.background = "posted", False
    item = SimpleNamespace(ControlTypeName="ListItemControl", Name="Order 42")
    row = _read(w, {"3": item}, {"3": ("ListItemControl", "Order 42")})[0]
    item.Name = "Order 43"                    # a virtual list reused the row
    assert w.escalate(row) == (False, {"why": "no higher rung: it changed since it was read"})
