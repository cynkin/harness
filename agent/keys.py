"""Keys and shortcuts as something the agent can choose: browser-use's
`send_keys`, agent-desktop's `press`, cua's `hotkey`.

cuse could press only Enter (after a fill) and Ctrl+S (to save). Desktop apps
are driven by keys, and a site's suggestion list wants Down and Enter. Jev
chooses a key the way it chooses a control: from a short list, each key with
what it does. It never writes a key of its own.

Which keys are on that list:
- any key or shortcut the goal names ("press Ctrl+Shift+N"): the goal's words
  are the person's yes, so even Ctrl+W may be pressed when it says so;
- after a fill, Down, Up and Tab: a suggestion list under the field, or the
  next field;
- in an app (not a web page), Tab, Shift+Tab, the arrows and Ctrl+F, which
  move around without changing anything.
Keys that reach Windows itself (the Windows key, Ctrl+Alt+Delete) are never
pressed, not even when the goal names them.

A key is written the way pyautogui names it, joined by "+": "ctrl+shift+n",
"down", "pagedown". `shown` turns it into "Ctrl+Shift+N" for Jev and the log.
"""
import re

MODIFIERS = ("ctrl", "alt", "shift")

# Words a goal may use for a key, and the name pyautogui gives it.
NAMES = {
    "control": "ctrl", "ctrl": "ctrl", "alt": "alt", "shift": "shift",
    "enter": "enter", "return": "enter", "escape": "esc", "esc": "esc",
    "tab": "tab", "space": "space", "spacebar": "space",
    "backspace": "backspace", "delete": "delete", "del": "delete",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "home": "home", "end": "end", "pageup": "pageup", "pagedown": "pagedown",
    "pgup": "pageup", "pgdn": "pagedown", "insert": "insert",
}
SHOWN = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "esc": "Escape", "pageup": "Page Up",
         "pagedown": "Page Down", "backspace": "Backspace", "delete": "Delete"}

# Never pressed: they go to Windows, not to the app.
SYSTEM = re.compile(r"\bwin\b|\bcmd\b|^ctrl\+alt\+delete$|^ctrl\+shift\+esc$|^alt\+tab$")

AFTER_FILL = {"down": "Move to the first suggestion listed under the field just filled, "
                      "or the next one",
              "up": "Move to the suggestion above in the list under the field",
              "tab": "Move to the next field, leaving this one as it is"}

# A goal that says to do it "without clicking" / "with the keyboard": the keys
# a person moves and presses with instead.
KEYBOARD = {"tab": "Move the keyboard focus to the next control",
            "shift+tab": "Move the keyboard focus to the control before",
            "enter": "Activate the control that has the keyboard focus",
            "space": "Press or tick the control that has the keyboard focus"}

IN_APP = {"tab": "Move the keyboard focus to the next control",
          "shift+tab": "Move the keyboard focus to the control before",
          "down": "Move down one item in a list, a menu or a tree",
          "up": "Move up one item in a list, a menu or a tree",
          "right": "Open the item or submenu that has the focus",
          "left": "Close the item or submenu that has the focus",
          "ctrl+f": "Open the app's Find box"}

# "Ctrl+Shift+N", "ctrl + s", "Alt-F4", "F5", "the Down arrow", "the Tab key".
_KEY = r"(?:f\d{1,2}|page\s?up|page\s?down|pg(?:up|dn)|[a-z]+|[0-9]|[-=\[\];',./])"
COMBO = re.compile(rf"\b((?:(?:ctrl|control|alt|shift)\s*[+-]\s*)+{_KEY})(?![a-z0-9])", re.I)
PRESS = re.compile(r"\b(?:press|hit)\s+(?:the\s+)?"
                   r"(f\d{1,2}|page\s?up|page\s?down|enter|return|escape|esc|tab|space|"
                   r"backspace|delete|home|end|up|down|left|right)"
                   r"(?:\s+arrow)?(?:\s+key)?\b", re.I)


def normal(words):
    """"Ctrl + Shift+N" -> "ctrl+shift+n"; None if it is not a key."""
    parts = [p.strip().lower().replace(" ", "") for p in re.split(r"\s*[+-]\s*(?=\S)", words.strip())]
    if not parts or not parts[-1]:
        return None
    *mods, key = parts
    mods = [NAMES.get(m) for m in mods]
    if any(m not in MODIFIERS for m in mods):
        return None
    key = NAMES.get(key, key)
    if not (key in NAMES.values() or re.fullmatch(r"f\d{1,2}|[a-z0-9]|[-=\[\];',./]", key)):
        return None
    if key in MODIFIERS:
        return None
    return "+".join([m for m in MODIFIERS if m in mods] + [key])


def shown(keys):
    """"ctrl+shift+n" -> "Ctrl+Shift+N"."""
    return "+".join(SHOWN.get(p, p.upper() if len(p) == 1 or re.fullmatch(r"f\d+", p)
                         else p.capitalize()) for p in keys.split("+"))


def named(goal):
    """The keys and shortcuts the goal names, in its order."""
    found = []
    for m in sorted([*COMBO.finditer(goal), *PRESS.finditer(goal)], key=lambda m: m.start()):
        keys = normal(m.group(1))
        if keys and keys not in found and not SYSTEM.search(keys):
            found.append(keys)
    return found


def offered(goal, in_app, after_fill):
    """{keys: what pressing them does}, for the keys this step may press."""
    keys = {k: "Named in the goal" for k in named(goal)}
    extra = IN_APP if in_app else AFTER_FILL if after_fill else {}
    for k, does in extra.items():
        keys.setdefault(k, does)
    return keys
