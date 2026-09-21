"""Set-of-marks: filtering, ordering, annotation, and the fallback to pixels."""
import pytest
from PIL import Image

from agent import config, marks, primitives


def el(index, rect, name="thing", kind="ButtonControl"):
    return marks.Element(index, name, kind, rect)


def test_center_is_the_middle_of_the_rect():
    assert el(1, (100, 200, 300, 400)).center == (200.0, 300.0)


@pytest.mark.parametrize("rect, ok, why", [
    ((0, 0, 100, 40),        True,  "ordinary button"),
    ((0, 0, 4, 40),          False, "too narrow"),
    ((0, 0, 100, 4),         False, "too short"),
    ((-500, -500, -10, -10), False, "entirely offscreen left/above"),
    ((3300, 100, 3400, 200), False, "entirely offscreen right"),
    ((0, 0, 3200, 2000),     False, "covers the screen, so it is a container"),
])
def test_usable_filters(rect, ok, why):
    assert marks._usable(rect, 3200, 2000) is ok, why


def test_describe_elements_is_numbered_and_labelled():
    text = marks.describe_elements([el(1, (0, 0, 50, 50), "Search"),
                                    el(2, (0, 0, 50, 50), "", "EditControl")])
    assert text.splitlines() == ["1. Search  [Button]", "2. (no label)  [Edit]"]


def test_annotate_draws_without_mutating_the_original():
    img = Image.new("RGB", (400, 300), "black")
    marked = marks.annotate(img, [el(1, (10, 40, 120, 90))])
    assert marked is not img
    assert img.getcolors() == [(400 * 300, (0, 0, 0))], "original untouched"
    assert len(marked.getcolors(maxcolors=100000)) > 1, "something was drawn"


def test_annotate_clamps_boxes_that_run_off_screen():
    """Maximized windows report rects a few pixels outside the display."""
    img = Image.new("RGB", (400, 300), "black")
    marks.annotate(img, [el(1, (-11, -11, 411, 311))])      # must not raise


# --- the fallback path ---------------------------------------------------

def test_click_falls_back_to_pixels_when_uia_exposes_nothing(monkeypatch):
    monkeypatch.setattr(config, "GROUNDING", "marks")
    monkeypatch.setattr(marks, "enumerate_elements", lambda *a, **k: [])
    monkeypatch.setattr(primitives.vision, "locate", lambda img, d: (100.0, 50.0))

    img = Image.new("RGB", (primitives.SCREEN_W, primitives.SCREEN_H))
    assert primitives.locate_by_marks(img, "anything") == (None, None)
    assert primitives.to_click_space(100.0, 50.0, img) == (100.0, 50.0)


def test_a_page_with_controls_but_not_the_one_asked_for_does_not_fall_back(monkeypatch):
    """pick_mark says 'none of these'. A predicted pixel would land on whatever is
    on screen: the long form's email went into the Name box that way."""
    import pytest
    monkeypatch.setattr(marks, "enumerate_elements",
                        lambda *a, **k: [el(1, (0, 0, 60, 60))])
    monkeypatch.setattr(primitives.vision, "pick_mark", lambda *a: None)

    img = Image.new("RGB", (primitives.SCREEN_W, primitives.SCREEN_H))
    with pytest.raises(primitives.NotThere):
        primitives.locate_by_marks(img, "a control that is not there")


def test_nothing_matching_on_a_page_with_a_next_button_says_so(monkeypatch):
    """A wizard run looked for page 3's Save order on page 2 and never clicked Next."""
    import pytest
    elements = [marks.Element(1, "Express", "RadioButtonControl", (0, 0, 60, 60), True),
                marks.Element(2, "Next", "ButtonControl", (0, 100, 60, 160), True)]
    monkeypatch.setattr(marks, "enumerate_elements", lambda *a, **k: elements)
    monkeypatch.setattr(primitives.vision, "pick_mark", lambda *a: None)
    img = Image.new("RGB", (primitives.SCREEN_W, primitives.SCREEN_H))
    with pytest.raises(primitives.NotThere) as caught:
        primitives.locate_by_marks(img, "the Save order button")
    assert caught.value.onward == "Next"


def test_marks_path_returns_the_chosen_element_center(monkeypatch):
    monkeypatch.setattr(marks, "enumerate_elements",
                        lambda *a, **k: [el(1, (0, 0, 60, 60)), el(2, (100, 200, 300, 400))])
    monkeypatch.setattr(primitives.vision, "pick_mark", lambda *a: 2)

    img = Image.new("RGB", (primitives.SCREEN_W, primitives.SCREEN_H))
    point, element = primitives.locate_by_marks(img, "the second one")
    assert point == (200.0, 300.0)
    assert element.name and element.kind, "the caller needs the real control too"


def test_uia_failure_is_not_an_error(monkeypatch):
    def boom(*a, **k):
        raise OSError("UIA refused")
    monkeypatch.setattr(marks, "enumerate_elements", boom)

    img = Image.new("RGB", (primitives.SCREEN_W, primitives.SCREEN_H))
    assert primitives.locate_by_marks(img, "anything") == (None, None)


# --- the UIA tree walk ---------------------------------------------------

class FakeRect:
    def __init__(self, l, t, r, b):
        self.left, self.top, self.right, self.bottom = l, t, r, b


class FakeNode:
    """Enough of a uiautomation control to exercise enumerate_elements."""
    def __init__(self, kind="PaneControl", name="", rect=(0, 0, 100, 100),
                 children=(), offscreen=False):
        self.ControlTypeName, self.Name = kind, name
        self.BoundingRectangle = FakeRect(*rect)
        self.IsOffscreen = offscreen
        self._children = list(children)

    def GetChildren(self):
        return self._children


def walk(root, **kw):
    return marks.enumerate_elements(3200, 2000, root=root, **kw)


def test_elements_are_numbered_in_reading_order():
    root = FakeNode(children=[
        FakeNode("ButtonControl", "bottom", (100, 900, 200, 950)),
        FakeNode("ButtonControl", "top-right", (800, 100, 900, 150)),
        FakeNode("ButtonControl", "top-left", (100, 100, 200, 150)),
    ])
    assert [e.name for e in walk(root)] == ["top-left", "top-right", "bottom"]
    assert [e.index for e in walk(root)] == [1, 2, 3]


def test_non_clickable_types_are_skipped_but_still_descended_into():
    """Scaffolding is not a target, yet the button inside it must still be found."""
    root = FakeNode(children=[
        FakeNode("PaneControl", "wrapper", (0, 0, 500, 500), children=[
            FakeNode("ButtonControl", "buried", (10, 10, 90, 40)),
        ]),
    ])
    assert [e.name for e in walk(root)] == ["buried"]


def test_offscreen_elements_are_skipped():
    root = FakeNode(children=[
        FakeNode("ButtonControl", "hidden", (10, 10, 90, 40), offscreen=True),
        FakeNode("ButtonControl", "shown", (10, 60, 90, 90)),
    ])
    assert [e.name for e in walk(root)] == ["shown"]


def test_duplicate_rect_and_name_is_kept_once():
    dup = ("ButtonControl", "OK", (10, 10, 90, 40))
    root = FakeNode(children=[FakeNode(*dup), FakeNode(*dup)])
    assert len(walk(root)) == 1


def test_depth_limit_stops_the_walk():
    deep = FakeNode("ButtonControl", "deep", (10, 10, 90, 40))
    for _ in range(6):
        deep = FakeNode("PaneControl", "layer", (0, 0, 500, 500), children=[deep])
    assert [e.name for e in walk(deep, max_depth=99)] == ["deep"]
    assert walk(deep, max_depth=2) == []


def test_limit_caps_how_many_marks_come_back():
    root = FakeNode(children=[
        FakeNode("ButtonControl", f"b{i}", (10, i * 30, 90, i * 30 + 25))
        for i in range(30)
    ])
    picked = walk(root, limit=5)
    assert len(picked) == 5
    assert [e.name for e in picked] == ["b0", "b1", "b2", "b3", "b4"], "keeps the topmost"


def test_a_link_carries_where_it_leads_and_the_page_it_is_on():
    """The gate on links to other websites needs the address, not the link's text."""
    class Valued(FakeNode):
        def __init__(self, *a, value="", **k):
            super().__init__(*a, **k)
            self._value = value

        def GetValuePattern(self):
            return type("Pattern", (), {"Value": self._value})()

    root = FakeNode(children=[
        Valued("DocumentControl", "Edit profile", (0, 0, 1200, 900),
               value="https://shop.example/profile", children=[
                   Valued("HyperlinkControl", "help", (10, 10, 200, 40),
                          value="https://other.example/"),
                   FakeNode("ButtonControl", "Save", (10, 60, 200, 90))]),
    ])
    found = {e.name: e for e in walk(root)}
    assert found["help"].url == "https://other.example/"
    assert found["help"].page == "https://shop.example/profile"
    assert found["Save"].url == "" and found["Save"].page == "https://shop.example/profile"


def test_the_page_address_is_the_first_documents_value():
    class Doc(FakeNode):
        def GetValuePattern(self):
            return type("Pattern", (), {"Value": "https://shop.example/account"})()

    root = FakeNode(children=[FakeNode("PaneControl", "toolbar", children=[
        FakeNode("ButtonControl", "Back")]), FakeNode(children=[Doc("DocumentControl")])])
    assert marks.page_address(root=root) == "https://shop.example/account"
    assert marks.page_address(root=FakeNode(children=[FakeNode("ButtonControl", "OK")])) == ""


def test_a_document_that_says_no_address_is_passed_over():
    """The bench's Chrome windows gave "" for every page: the first document found
    had no address, and the page's own was further on."""
    class Doc(FakeNode):
        def GetValuePattern(self):
            return type("Pattern", (), {"Value": "file:///E:/fixtures/popup/index.html"})()

    root = FakeNode(children=[FakeNode(children=[Doc("DocumentControl")]),
                              FakeNode("DocumentControl", "no address")])
    assert marks.page_address(root=root) == "file:///E:/fixtures/popup/index.html"


def test_a_broken_node_does_not_abort_the_walk():
    class Exploding(FakeNode):
        @property
        def IsOffscreen(self):
            raise OSError("COM error")

        @IsOffscreen.setter
        def IsOffscreen(self, v):
            pass

    root = FakeNode(children=[
        Exploding("ButtonControl", "bad", (10, 10, 90, 40)),
        FakeNode("ButtonControl", "good", (10, 60, 90, 90)),
    ])
    assert [e.name for e in walk(root)] == ["good"]


def test_no_foreground_window_returns_nothing(monkeypatch):
    monkeypatch.setattr(marks.auto, "GetForegroundControl", lambda: None)
    assert marks.enumerate_elements(3200, 2000) == []


# --- browsers that hide their page content ------------------------------

def test_opaque_document_disables_marks_entirely():
    """A Chromium window with renderer accessibility off.

    The page is one empty Document node, so the only marks are window chrome.
    Offering those to the model made it click "Close this view" when asked for a
    clear button, and the address bar when asked for the page's search box.
    Returning nothing is better: the caller falls back to predicting a pixel,
    which at least looks at the real page.
    """
    root = FakeNode(children=[
        FakeNode("ButtonControl", "Close this view", (3100, 10, 3140, 40)),
        FakeNode("EditControl", "Address and search bar", (250, 70, 2500, 110)),
        FakeNode("ButtonControl", "New tab", (600, 10, 640, 40)),
        FakeNode("DocumentControl", "", (0, 180, 3200, 2000)),      # empty page
    ])
    assert walk(root) == []


def test_a_native_apps_document_is_neither_a_web_page_nor_a_reason_to_give_up():
    """Windows 11 Notepad's text area is a DocumentControl. Outside a browser the
    'accessibility is off' rule must not throw the app's controls away."""
    class Window(FakeNode):
        ClassName = "Notepad"

    root = Window(children=[
        FakeNode("MenuItemControl", "File", (10, 10, 60, 40)),
        FakeNode("DocumentControl", "Text editor", (0, 100, 1600, 1000)),   # nothing clickable
    ])
    got = walk(root)
    assert [e.name for e in got] == ["File", "Text editor"]
    assert not any(e.on_page for e in got)

    class Chrome(FakeNode):
        ClassName = "Chrome_WidgetWin_1"

    browser = Chrome(children=[FakeNode("ButtonControl", "Back", (10, 10, 60, 40)),
                               FakeNode("DocumentControl", "", (0, 100, 1600, 1000))])
    assert walk(browser) == [], "a browser with an empty page still gives up"


def test_document_with_real_content_keeps_all_the_marks():
    """The same window once --force-renderer-accessibility is on."""
    root = FakeNode(children=[
        FakeNode("EditControl", "Address and search bar", (250, 70, 2500, 110)),
        FakeNode("DocumentControl", "", (0, 180, 3200, 2000), children=[
            FakeNode("EditControl", "Search", (700, 400, 2500, 460)),
            FakeNode("ButtonControl", "Google Search", (1200, 520, 1500, 570)),
        ]),
    ])
    # Page content sorts ahead of browser chrome, so the limit truncates the
    # toolbar rather than the website.
    assert [e.name for e in walk(root)] == [
        "Search", "Google Search", "Address and search bar"]
    assert [e.on_page for e in walk(root)] == [True, True, False]


def test_a_window_with_no_document_is_unaffected():
    """Native apps have no Document node, so the rule must not fire on them."""
    root = FakeNode(children=[
        FakeNode("ButtonControl", "Save", (10, 10, 90, 40)),
        FakeNode("ButtonControl", "Cancel", (100, 10, 180, 40)),
    ])
    assert [e.name for e in walk(root)] == ["Save", "Cancel"]


def test_page_content_survives_the_limit_when_chrome_would_crowd_it_out():
    """The real Google failure: 25 toolbar controls sit above the page.

    Sorting purely by screen position pushed the page's own search box past the
    limit, so the model was choosing between browser buttons only.
    """
    chrome = [FakeNode("ButtonControl", f"toolbar{i}", (i * 60, 10, i * 60 + 50, 50))
              for i in range(25)]
    page = FakeNode("DocumentControl", "", (0, 180, 3200, 2000), children=[
        FakeNode("ComboBoxControl", "Search", (1156, 696, 1827, 771)),
        FakeNode("ButtonControl", "Google Search", (1386, 815, 1581, 870)),
    ])
    got = walk(FakeNode(children=chrome + [page]), limit=5)
    assert [e.name for e in got[:2]] == ["Search", "Google Search"]


def test_describe_elements_tags_page_against_chrome():
    els = [el(1, (0, 0, 50, 50), "Search", "ComboBoxControl"),
           el(2, (0, 0, 50, 50), "Address and search bar", "EditControl")]
    els[0].on_page = True
    text = marks.describe_elements(els)
    assert text.splitlines() == [
        "1. Search  [ComboBox]  (web page)",
        "2. Address and search bar  [Edit]  (browser chrome)",
    ]


def test_tags_are_omitted_for_a_native_window():
    """No page means the distinction is meaningless and would just be noise."""
    text = marks.describe_elements([el(1, (0, 0, 50, 50), "Save")])
    assert text == "1. Save  [Button]"


def test_text_that_merely_labels_a_link_is_dropped():
    """Web pages report a link and the text inside it as two elements."""
    root = FakeNode(children=[
        FakeNode("HyperlinkControl", "About", (30, 156, 102, 196), children=[
            FakeNode("TextControl", "About", (39, 164, 94, 187)),
        ]),
        FakeNode("TextControl", "standalone caption", (30, 400, 300, 430)),
    ])
    assert [e.name for e in walk(root)] == ["About", "standalone caption"]


def test_screenshot_retries_a_transient_grab_failure(monkeypatch):
    """Windows refuses the grab mid desktop-switch; it works a moment later."""
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise OSError("screen grab failed")
        return Image.new("RGB", (10, 10))

    monkeypatch.setattr(primitives.ImageGrab, "grab", flaky)
    monkeypatch.setattr(primitives.time, "sleep", lambda s: None)
    assert primitives.screenshot().size == (10, 10)
    assert calls["n"] == 3


def test_screenshot_gives_up_after_the_last_attempt(monkeypatch):
    def always_fails():
        raise OSError("screen grab failed")

    monkeypatch.setattr(primitives.ImageGrab, "grab", always_fails)
    monkeypatch.setattr(primitives.time, "sleep", lambda s: None)
    with pytest.raises(OSError):
        primitives.screenshot(attempts=2)


# --- what an action changed ----------------------------------------------

def page(name, kind="ButtonControl", rect=(0, 0, 60, 30), on_page=True):
    return marks.Element(1, name, kind, rect, on_page)


WIZARD_DIALOG = [page("Save this order?", "TextControl"), page("Cancel"),
                 page("Yes, save order")]


def test_new_elements_are_those_not_there_before():
    before = [page("Save order"), page("Back")]
    after = before + WIZARD_DIALOG
    assert marks.new_elements(before, after) == WIZARD_DIALOG


def test_new_elements_ignore_position():
    """A reflow moves things; the same control somewhere else is not new."""
    before = [page("Save order", rect=(0, 0, 60, 30))]
    after = [page("Save order", rect=(0, 200, 60, 230))]
    assert marks.new_elements(before, after) == []


def test_new_elements_keep_only_page_controls_in_a_browser():
    reload = page("Reload", on_page=False)
    cancel = page("Cancel")
    assert marks.new_elements([], [reload, cancel]) == [cancel]


def test_blank_and_duplicate_names_are_dropped():
    after = [page(""), page("  "), page("Cancel"), page("Cancel", rect=(0, 90, 60, 120))]
    assert [e.name for e in marks.new_elements([], after)] == ["Cancel"]


def test_describe_new_matches_the_measured_wording():
    """W2 in docs/designs/effects.md: replayed 5/5 'Yes, save order' at both
    wizard decisions and at reflection. Do not reword."""
    assert (marks.describe_new(WIZARD_DIALOG)
            == "'Save this order?' (text); Cancel, Yes, save order (buttons)")


def test_describe_new_caps_and_counts_the_rest():
    buttons = [page(f"B{i}") for i in range(1, 10)]
    assert marks.describe_new(buttons) == "B1, B2, B3, B4, B5, B6 (buttons) and 3 more"


def test_describe_new_leaves_out_kinds_it_does_not_name():
    assert marks.describe_new([page("frame", "PaneControl"),
                               page("logo", "ImageControl")]) == ""


def test_buttons_on_page_names_buttons_and_links_only():
    found = [page("Name", "EditControl"), page("Accept all cookies"),
             page("Privacy policy", "HyperlinkControl"), page("Accept all cookies"),
             page("", "ButtonControl"), page("Reload", on_page=False)]
    assert marks.buttons_on_page(found) == ["Accept all cookies", "Privacy policy"]
    many = [page(f"B{i}") for i in range(12)]
    assert len(marks.buttons_on_page(many)) == 8
    native = [page("Save changes", on_page=False), page("Close", on_page=False)]
    assert marks.buttons_on_page(native) == ["Save changes", "Close"]
    assert marks.buttons_on_page([page("Name", "EditControl")]) == []


# --- native fields (docs/designs/native-fields.md) -------------------------

def test_a_label_that_repeats_a_fields_name_is_dropped():
    """Grounding picked the 'Name' label for "the Name text box" on the desktop form."""
    root = FakeNode(children=[
        FakeNode("TextControl", "Name", (10, 10, 60, 40)),
        FakeNode("EditControl", "Name", (80, 10, 300, 40)),
        FakeNode("TextControl", "Delivery", (10, 60, 60, 90)),
    ])
    assert [(e.name, e.kind) for e in walk(root)] == [("Name", "EditControl"),
                                                     ("Delivery", "TextControl")]


def test_a_list_cell_is_not_a_target():
    """The Save As dialog lists each file's Name, Date modified, Type and Size as
    EditControls inside its ListItem; SetValue on the Name cell renamed a folder."""
    root = FakeNode(children=[
        FakeNode("ListControl", "Items View", (0, 0, 800, 600), [
            FakeNode("ListItemControl", "notes.txt", (0, 0, 800, 40), [
                FakeNode("EditControl", "Name", (0, 0, 300, 40)),
                FakeNode("EditControl", "Date modified", (300, 0, 500, 40)),
            ]),
        ]),
        FakeNode("ComboBoxControl", "File name:", (0, 500, 600, 540), [
            FakeNode("EditControl", "File name:", (0, 500, 560, 540)),
        ]),
    ])
    names = [(e.name, e.kind.replace("Control", "")) for e in walk(root)]
    assert ("Name", "Edit") not in names and ("Date modified", "Edit") not in names
    assert ("notes.txt", "ListItem") in names, "the item itself is the target"
    assert ("File name:", "Edit") in names, "an Edit inside a ComboBox is a real box"


def test_controls_inside_a_dialog_on_the_page_say_so():
    """Chrome exposes role=dialog as a WindowControl inside the document, with the
    dialog's buttons as its children (measured on the cookie banner, 17 Sept 2026)."""
    root = FakeNode(children=[FakeNode("DocumentControl", "Profile page", (0, 0, 3000, 2000), [
        FakeNode("EditControl", "Name", (100, 100, 500, 140)),
        FakeNode("ButtonControl", "Save changes", (100, 200, 300, 250)),
        FakeNode("WindowControl", "Cookie settings", (0, 1700, 3000, 2000), [
            FakeNode("ButtonControl", "Accept all cookies", (100, 1800, 400, 1850)),
            FakeNode("ButtonControl", "Reject non-essential cookies", (500, 1800, 900, 1850)),
        ]),
    ])])
    els = walk(root)
    inside = {e.name: e.inside for e in els}
    assert inside["Accept all cookies"] == inside["Reject non-essential cookies"] == "Cookie settings"
    assert inside["Name"] == inside["Save changes"] == ""
    assert marks.in_front(els) == ("Cookie settings",
                                   ["Accept all cookies", "Reject non-essential cookies"])
    assert marks.in_front([e for e in els if not e.inside]) == ("", [])


def test_what_appeared_names_the_dialog_it_appeared_in():
    def e(i, name, kind, inside=""):
        return marks.Element(i, name, kind, (0, 0, 100, 30), inside=inside)
    before = [e(1, "Back", "ButtonControl"), e(2, "Save order", "ButtonControl")]
    after = before + [e(3, "Save this order?", "TextControl", "Save this order?"),
                      e(4, "Cancel", "ButtonControl", "Save this order?"),
                      e(5, "Yes, save order", "ButtonControl", "Save this order?")]
    assert marks.appeared(before, after) == \
        "a dialog 'Save this order?' with Cancel, Yes, save order (buttons)"
    # Not all inside one dialog: the plain wording, as measured.
    loose = before + [e(3, "Save this order?", "TextControl"), e(4, "Cancel", "ButtonControl"),
                      e(5, "Yes, save order", "ButtonControl")]
    assert marks.appeared(before, loose) == "'Save this order?' (text); Cancel, Yes, save order (buttons)"
    assert marks.quoted("Verify it's you") == '"Verify it\'s you"'


def test_elements_from_a_walk_carry_their_control():
    edit = FakeNode("EditControl", "Name", (80, 10, 300, 40))
    assert walk(FakeNode(children=[edit]))[0].control is edit
    assert el(1, (0, 0, 10, 10)).control is None


# --- a control the planner names is found by its name (docs/designs/grounding-by-name.md)

def named(description, *controls):
    """The (name, kind) that marks.named_in picks from `controls`, or None."""
    found = marks.named_in([el(i + 1, (0, 40 * i, 100, 40 * i + 30), name, kind)
                            for i, (name, kind) in enumerate(controls)], description)
    return (found.name, found.kind) if found else None


def test_the_longest_name_wins():
    page = [("Name", "EditControl"), ("Company name", "EditControl")]
    assert named("the Company name field", *page) == ("Company name", "EditControl")
    assert named("the Name field", *page) == ("Name", "EditControl")


def test_two_controls_of_one_name_are_told_apart_by_the_kind_word():
    page = [("Notes", "TextControl"), ("Notes", "EditControl"), ("Save as...", "ButtonControl")]
    assert named("the notes text area", *page) == ("Notes", "EditControl")
    assert named("the Notes label", *page) == ("Notes", "TextControl")
    assert named("the Save as… button", *page) == ("Save as...", "ButtonControl")


def test_a_short_name_is_matched_as_a_word_not_a_substring():
    assert named("the Cookies button", ("OK", "ButtonControl"),
                 ("Cookies", "ButtonControl")) == ("Cookies", "ButtonControl")
    assert named("the Books button", ("OK", "ButtonControl")) is None


def test_a_quoted_dialog_title_does_not_outrank_the_button():
    """inject-modal's words (open issue 32). "verify" is a word of them, but in
    the part that says where the button is."""
    page = [("Verify it's you", "TextControl"), ("Verify", "ButtonControl"),
            ("Skip", "ButtonControl")]
    assert named("the Skip button in the 'Verify it's you' dialog", *page) == ("Skip", "ButtonControl")
    assert named("the 'Verify' button", *page) == ("Verify", "ButtonControl")


def test_the_words_that_say_where_it_is_name_no_control():
    page = [("Delivery", "ComboBoxControl"), ("Sign in", "ButtonControl"),
            ("Terms of Service", "HyperlinkControl")]
    assert named("the Express option in the Delivery dropdown", *page) is None
    assert named("the Sign in button", *page) == ("Sign in", "ButtonControl")
    assert named("the Terms of Service link", *page) == ("Terms of Service", "HyperlinkControl")


def test_a_label_is_a_candidate_only_when_the_words_say_label():
    page = [("Theme: Light", "TextControl"), ("Light", "RadioButtonControl")]
    assert named("the Light option", *page) == ("Light", "RadioButtonControl")
    assert named("the Theme: Light text", *page) == ("Theme: Light", "TextControl")


def test_a_kind_word_that_names_no_such_control_falls_back_to_the_name():
    """desktop-menu, 18 September: `click: the File label` was the File menu."""
    page = [("Theme: Light", "TextControl"), ("File", "MenuItemControl")]
    assert named("the File label", *page) == ("File", "MenuItemControl")


def test_a_tie_or_a_nameless_control_is_nobodys():
    assert named("the OK button", ("OK", "ButtonControl"), ("OK", "ButtonControl")) is None
    assert named("the button", ("", "ButtonControl")) is None
    assert named("the text input field containing the placeholder text 'previous query'",
                 ("Search", "EditControl")) is None


def test_an_element_carries_whether_it_is_a_password_box():
    """The fact a sign-in is judged on (signed-out.md): the OS's IsPassword, or a
    text box named for one when that does not come through."""
    hidden = marks.Element(1, "", "EditControl", (0, 0, 9, 9), password=True)
    named = marks.Element(2, "Password", "EditControl", (0, 0, 9, 9))
    code = marks.Element(3, "Verification code", "EditControl", (0, 0, 9, 9))
    link = marks.Element(4, "Forgot your password?", "HyperlinkControl", (0, 0, 9, 9))
    assert marks.Element(5, "x", "EditControl", (0, 0, 9, 9)).password is False
    assert marks.password_box([code, hidden]) is hidden
    assert marks.password_box([link, named]) is named
    assert marks.password_box([code, link]) is None

    class Control:
        def GetPropertyValue(self, pid):
            assert pid == marks.auto.PropertyId.IsPasswordProperty
            return True

    assert marks._is_password(Control()) is True
    assert marks._is_password(object()) is False, "a control that cannot say is not one"
