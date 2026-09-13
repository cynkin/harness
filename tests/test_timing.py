"""The run-time breakdown."""
from agent import config, primitives, timing


def test_each_kind_is_totalled_and_the_rest_is_reported():
    timing.reset()
    with timing.timed("vision calls"):
        pass
    timing.sleep(0.01, "pause after a click")
    totals = timing.totals()
    assert totals["vision calls"][1] == 1
    assert totals["pause after a click"][0] >= 0.01
    text = timing.report(total=1.0)
    assert "everything else" in text and "the whole run" in text


def test_a_zero_sleep_is_not_counted():
    timing.reset()
    timing.sleep(0)
    assert timing.totals() == {}


def test_pyautogui_pauses_for_what_the_config_says():
    """Its own default is 0.1s after every call, on top of the engine's pauses."""
    assert primitives.pyautogui.PAUSE == config.INPUT_PAUSE
