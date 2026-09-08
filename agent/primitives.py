"""Everything that touches the actual machine: grabbing the screen, moving the mouse."""
import time
import pyautogui
from PIL import ImageGrab
from . import config, vision

pyautogui.FAILSAFE = True                 # slam the pointer into a corner to abort
SCREEN_W, SCREEN_H = pyautogui.size()


def screenshot():
    return ImageGrab.grab().convert("RGB")


def to_click_space(x, y, img):
    """Screenshot pixels -> pyautogui coords, clamped on screen.

    The two are identical at 100% scaling on a single monitor, but diverge under
    Windows display scaling, so never assume it.
    """
    return (min(max(x * SCREEN_W / img.width, 0), SCREEN_W - 1),
            min(max(y * SCREEN_H / img.height, 0), SCREEN_H - 1))


def click(description, img=None):
    """Find `description` on screen and click it.

    Pass `img` to ground against a frame you already grabbed — one less round trip,
    and it clicks what the planner actually saw rather than a newer frame.
    """
    img = img or screenshot()
    x, y = to_click_space(*vision.locate(img, description), img)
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
    """Perform one action. Raises if `verb` has no executor."""
    if verb == "click":
        click(arg, img)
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
