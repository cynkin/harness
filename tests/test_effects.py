"""agent/effects.py: what an action changed, and what to try when it changed nothing."""
from agent import effects


def page(**kw):
    base = {"url": "https://shop.example/signup", "title": "Sign up", "text": "Create your account",
            "controls": [], "dialogs": [], "popups": []}
    return {**base, **kw}


def test_the_three_words_for_an_input():
    assert effects.effect(False) == "suspected_noop"
    assert effects.effect(True) == "confirmed"
    assert effects.effect(True, unverified=True) == "unverifiable"


def test_nothing_differs_or_nothing_to_compare():
    assert effects.changes(page(), page()) == []
    assert effects.changes(None, page()) == []


def test_a_refusal_the_page_shows_comes_first():
    before = page(text="Create your account")
    after = page(text="Create your account\nWelcome back\nYou must accept the terms")
    found = effects.changes(before, after)
    assert found[0] == "the page now says 'You must accept the terms'"
    assert effects.next_to_try("CLICK", "confirmed", found, after).startswith(
        "'You must accept the terms' — do what it asks")


def test_address_title_dialogs_fields_ticks_and_controls():
    before = page(controls=[{"label": "Name", "kind": "fill", "value": ""},
                            {"label": "I accept", "kind": "click", "checked": False},
                            {"label": "Password", "kind": "fill", "value": "", "secret": "a password"},
                            {"label": "Old", "kind": "click"}])
    after = page(url="https://shop.example/welcome", title="Welcome", dialogs=["Cookies"],
                 controls=[{"label": "Name", "kind": "fill", "value": "Ana"},
                           {"label": "I accept", "kind": "click", "checked": True},
                           {"label": "Password", "kind": "fill", "value": "hunter2", "secret": "a password"},
                           {"label": "New", "kind": "click"}])
    found = effects.changes(before, after)
    assert "the address is now shop.example/welcome" in found
    assert "the title is now 'Welcome'" in found
    assert "'Cookies' opened" in found
    assert "'Name' now holds 'Ana'" in found
    assert "'I accept' is now ticked" in found
    assert "new: 'New'" in found and "gone: 'Old'" in found
    assert not any("hunter2" in f for f in found)


def test_many_new_controls_are_counted_not_listed():
    after = page(controls=[{"label": f"Item {n}", "kind": "click"} for n in range(7)])
    assert effects.changes(page(), after)[-1] == "new: 'Item 0', 'Item 1', 'Item 2' and 4 more"


def test_a_scroll_that_did_nothing_points_at_the_panel_that_scrolls():
    after = page(scrollables=[{"id": "p1", "label": "Terms and conditions", "below": True}])
    assert "SCROLL_IN" in effects.next_to_try("SCROLL_DOWN", "suspected_noop", [], after)
    assert effects.next_to_try("SCROLL_DOWN", "suspected_noop", [], page()) == \
        "the page shows all it has this way"
    assert "WAIT" in effects.next_to_try("CLICK", "suspected_noop", [], page(busy=True))


def test_an_action_that_worked_gets_no_hint():
    assert effects.next_to_try("CLICK", "confirmed", ["the title is now 'Done'"], page()) is None


def test_only_the_last_three_actions_carry_their_changes():
    from agent.engine import recent
    history = [{"action": "CLICK", "control": f"b{n}", "result": "done",
                "changes": [f"c{n}"], "next": f"n{n}"} for n in range(5)]
    rows = recent(history, 4)
    assert [r["control"] for r in rows] == ["b1", "b2", "b3", "b4"]
    assert "changes" not in rows[0] and rows[1]["changes"] == ["c2"] and rows[3]["next"] == "n4"


def test_a_field_keeps_text_the_page_only_formatted():
    assert effects.kept("5550100", "555-0100")
    assert effects.kept("ana", "ANA")
    assert effects.kept("1000", "1,000.00")
    assert effects.kept("x", None)                  # nothing to tell
    assert not effects.kept("AB-12345", "AB-12")     # cut by a length limit
    assert not effects.kept("Ana", "OldAna")         # typed after what was there
    assert "typing it again will not help" in effects.next_to_try(
        "TYPE_TEXT", "suspected_noop", [], {}, "not kept: the field held 'AB-12'")
