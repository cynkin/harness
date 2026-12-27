"""A window's rectangle and picture, and text sent as characters."""
from PIL import Image

from agent import primitives


def test_window_rect_falls_back_and_clamps(monkeypatch):
    """The visible frame when DWM gives it, the outer rectangle when not, on screen or None."""
    monkeypatch.setattr(primitives, "SCREEN_W", 3200)
    monkeypatch.setattr(primitives, "SCREEN_H", 2000)
    outer = {"rect": (924, 609, 2274, 1389)}
    frame = {"rect": (935, 609, 2263, 1378)}
    monkeypatch.setattr(primitives, "_frame_rect", lambda handle: frame["rect"])
    monkeypatch.setattr(primitives, "_outer_rect", lambda handle: outer["rect"])
    assert primitives.window_rect(5) == (935, 609, 2263, 1378)
    frame["rect"] = None                                  # DWM refused
    assert primitives.window_rect(5) == (924, 609, 2274, 1389)
    outer["rect"] = (-8, -8, 3208, 1928)                   # maximised, border off screen
    assert primitives.window_rect(5) == (0, 0, 3200, 1928)
    outer["rect"] = (-32000, -32000, -31840, -31972)       # minimised
    assert primitives.window_rect(5) is None
    outer["rect"] = (10, 10, 150, 90)                      # too small to be the task
    assert primitives.window_rect(5) is None
    outer["rect"] = None
    assert primitives.window_rect(5) is None
    assert primitives.window_rect(None) is None


def test_window_image_falls_back_to_the_crop(monkeypatch):
    """PrintWindow refused (0) or drew nothing: the screenshot's crop is what there is."""
    from PIL import Image
    monkeypatch.setattr(primitives, "SCREEN_W", 320)
    monkeypatch.setattr(primitives, "SCREEN_H", 200)
    monkeypatch.setattr(primitives, "window_rect", lambda handle: (100, 50, 300, 150))
    monkeypatch.setattr(primitives, "_shown", lambda handle: True)
    frame = Image.new("RGB", (320, 200), "white")
    frame.paste((255, 0, 0), (100, 50, 300, 150))
    printed = {"it": None}
    monkeypatch.setattr(primitives, "_printed", lambda handle: printed["it"])
    crop = primitives.window_image(5, frame)
    assert crop.size == (200, 100) and crop.getcolors() == [(200 * 100, (255, 0, 0))]
    printed["it"] = (Image.new("RGB", (220, 110), "black"), (90, 45))     # blank
    assert primitives.window_image(5, frame).getcolors() == [(200 * 100, (255, 0, 0))]
    monkeypatch.setattr(primitives, "_shown", lambda handle: False)       # minimised or hidden
    assert primitives.window_image(5, frame) is None


def test_window_image_takes_printwindows_pixels_at_the_windows_own_scale(monkeypatch):
    """A DPI-unaware window (WinForms under PowerShell 5.1: 96 against the screen's 144)
    is drawn by PrintWindow at two thirds of its size, the rest of the bitmap black."""
    from PIL import Image
    monkeypatch.setattr(primitives, "SCREEN_W", 320)
    monkeypatch.setattr(primitives, "SCREEN_H", 200)
    monkeypatch.setattr(primitives, "window_rect", lambda handle: (100, 50, 250, 140))
    monkeypatch.setattr(primitives, "_shown", lambda handle: True)
    monkeypatch.setattr(primitives, "_dpi_scale", lambda handle: 2 / 3)
    bitmap = Image.new("RGB", (162, 102), "black")             # outer rect at (94, 50)
    bitmap.paste((0, 0, 255), (4, 0, 104, 60))                 # the window, drawn at 2/3
    monkeypatch.setattr(primitives, "_printed", lambda handle: (bitmap, (94, 50)))
    frame = Image.new("RGB", (320, 200), "white")              # the screen shows another window
    image = primitives.window_image(5, frame)
    assert image.size == (150, 90)
    assert image.getpixel((5, 5)) == (0, 0, 255) and image.getpixel((145, 85)) == (0, 0, 255)


def test_typed_text_is_sent_as_the_characters_themselves():
    """Braces were typed wrong: SendKeys reads them as key names, and the escape
    cuse wrote for it had a control character where a backreference was meant."""
    from agent import primitives
    assert primitives.unicode_units("a{b}c") == [ord(c) for c in "a{b}c"]
    assert primitives.unicode_units("é") == [0xE9]
    assert primitives.unicode_units("\U0001F600") == [0xD83D, 0xDE00]       # two units, as Windows expects
    assert primitives.unicode_units("x\r\ny") == [ord("x"), 10, ord("y")]
