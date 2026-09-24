"""Keys and shortcuts the agent may press (agent/keys.py)."""
from agent import keys


def test_the_keys_a_goal_names_in_its_words():
    assert keys.named("press Ctrl+Shift+N, then save with ctrl + s") == ["ctrl+shift+n", "ctrl+s"]
    assert keys.named("Alt-F4 closes it; press F5, then press the Down arrow key") == \
        ["alt+f4", "f5", "down"]
    assert keys.named("hit tab twice, then press Page Down") == ["tab", "pagedown"]
    assert keys.shown("ctrl+shift+n") == "Ctrl+Shift+N" and keys.shown("pagedown") == "Page Down"


def test_words_that_are_not_keys_are_not_read_as_keys():
    assert keys.named("Shift-click the row") == []
    assert keys.named("use the end of the list") == []
    assert keys.named("press the Save button") == []


def test_keys_that_go_to_windows_itself_are_never_pressed():
    assert keys.named("press ctrl+alt+delete, then ctrl+shift+esc, then alt+tab") == []


def test_what_is_offered_where():
    web = keys.offered("find a hotel", in_app=False, after_fill=False)
    assert web == {}
    assert set(keys.offered("find a hotel", in_app=False, after_fill=True)) == {"down", "up", "tab"}
    app = keys.offered("press ctrl+s", in_app=True, after_fill=False)
    assert app["ctrl+s"] == "Named in the goal" and "ctrl+f" in app and "shift+tab" in app
