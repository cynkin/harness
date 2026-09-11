"""Everything that touches the actual machine: grabbing the screen, moving the mouse."""
import time
import pyautogui
from PIL import ImageGrab
from . import config, marks, vision

pyautogui.FAILSAFE = True                 # slam the pointer into a corner to abort
SCREEN_W, SCREEN_H = pyautogui.size()

# The emergency stop: pyautogui raises this whenever the pointer sits in a
# screen corner. Re-exported so loop.py and graph.py can let it through
# without importing pyautogui themselves.
FailSafeException = pyautogui.FailSafeException


def screenshot(attempts=3):
    """Grab the screen, retrying briefly.

    Windows refuses the grab while the desktop is switching — during a lock, a
    UAC prompt, or an app taking the foreground — and it usually succeeds a
    moment later. One failed grab should not end a run.
    """
    for remaining in range(attempts - 1, -1, -1):
        try:
            return ImageGrab.grab().convert("RGB")
        except OSError:
            if not remaining:
                raise
            time.sleep(0.5)


def to_click_space(x, y, img):
    """Screenshot pixels -> pyautogui coords, clamped on screen.

    The two are identical at 100% scaling on a single monitor, but diverge under
    Windows display scaling, so never assume it.
    """
    # One pixel in from every edge. pyautogui treats the exact corner pixels
    # as the emergency stop, so a wild prediction clamped into a corner would
    # trip it, and then refuse every later click.
    return (min(max(x * SCREEN_W / img.width, 1), SCREEN_W - 2),
            min(max(y * SCREEN_H / img.height, 1), SCREEN_H - 2))


def locate_by_marks(img, description):
    """Set-of-marks grounding. Returns click coords, or None if it cannot be used.

    Returns None rather than raising whenever the window exposes no usable
    controls or the model rejects all of them, so the caller can fall back to
    predicting a pixel.
    """
    try:
        elements = marks.enumerate_elements(SCREEN_W, SCREEN_H)
    except Exception:                    # a window that refuses UIA is not an error
        return None
    if not elements:
        return None

    index = vision.pick_mark(marks.annotate(img, elements),
                             marks.describe_elements(elements), description)
    chosen = next((e for e in elements if e.index == index), None)
    if chosen is None:
        return None
    return to_click_space(*chosen.center, img)


def click(description, img=None):
    """Find `description` on screen and click it.

    Pass `img` to ground against a frame you already grabbed — one less round trip,
    and it clicks what the planner actually saw rather than a newer frame.
    """
    img = img or screenshot()

    point = locate_by_marks(img, description) if config.GROUNDING == "marks" else None
    if point is None:                    # no marks available, or none matched
        point = to_click_space(*vision.locate(img, description), img)

    x, y = point
    pyautogui.click(x, y)
    time.sleep(config.SETTLE)
    return x, y


def wait_until(claim, timeout=None, poll=0.8, confirm=2):
    """Block until the VLM agrees `claim` holds, `confirm` polls in a row."""
    timeout = timeout or config.WAIT_TIMEOUT
    start, streak, img = time.time(), 0, None
    while time.time() - start < timeout:
        img = screenshot()
        streak = streak + 1 if vision.is_true(img, claim) else 0
        if streak >= confirm:
            return True
        time.sleep(poll)
    if img:
        img.save(config.RUNS_DIR / "timeout_frame.png")
    raise TimeoutError(f'wait_until("{claim}") timed out after {timeout}s — see {config.RUNS_DIR / "timeout_frame.png"}')


def act(verb, arg, img=None):
    """Perform one action. Returns the click point for a click, otherwise None.

    Raises if `verb` has no executor.
    """
    if verb == "click":
        return click(arg, img)
    elif verb == "type":
        pyautogui.write(arg, interval=0.02)
    elif verb == "key":
        pyautogui.hotkey(*[k.strip() for k in arg.lower().split("+") if k.strip()])
    elif verb == "clear":
        pyautogui.hotkey("ctrl", "a"); pyautogui.press("delete")
    elif verb == "scroll":
        a = arg.lower()
        if   a.startswith("bottom"): pyautogui.press("end")
        elif a.startswith("top"):    pyautogui.press("home")
        elif a.startswith("up"):     pyautogui.scroll(600)
        else:                        pyautogui.scroll(-600)
    elif verb == "launch":
        pyautogui.press("win");              time.sleep(0.6)
        pyautogui.write(arg, interval=0.03); time.sleep(1.2)
        pyautogui.press("enter");            time.sleep(2.5)
    elif verb == "wait":
        wait_until(arg)
    else:
        raise ValueError(f"no executor for verb {verb!r}")
