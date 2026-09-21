"""Set-of-marks grounding: label the real controls, then let the VLM pick one.

Asking a VLM for a pixel coordinate is a regression problem, and an 8B model is
bad at it. Windows exposes the actual control tree through UI Automation, so we
can enumerate real elements, draw a numbered box over each, and ask the model to
choose a number instead. That turns grounding into classification, which is a far
easier question, and the coordinates come from the OS rather than the model.

Not every window cooperates — a canvas app or a remote desktop is one opaque
element — so callers fall back to pixel prediction when this returns nothing.

Chromium is the important special case. Chrome, Edge and Electron apps expose
only their window chrome until renderer accessibility is switched on, so a
browser tab looks like seven buttons and no page. Start the browser with
--force-renderer-accessibility to get the real tree. See the README.
"""
import re

import uiautomation as auto
from PIL import ImageDraw

from . import config

# Control types worth clicking. Anything else is layout scaffolding.
CLICKABLE = {
    "ButtonControl", "CheckBoxControl", "ComboBoxControl", "EditControl",
    "HyperlinkControl", "ListItemControl", "MenuItemControl", "RadioButtonControl",
    "SplitButtonControl", "TabItemControl", "TreeItemControl", "ImageControl",
    "TextControl", "DocumentControl", "CustomControl",
}

_PALETTE = ["#ff3b30", "#34c759", "#0a84ff", "#ff9f0a", "#bf5af2", "#00c7be"]

# Top-level window classes of browsers: Chrome, Edge and Electron apps, and Firefox.
_BROWSER_CLASSES = ("Chrome_WidgetWin", "MozillaWindowClass")

# Items whose Edit children are cells: the rename editor and the column values
# of a file in Explorer's list, a row in a grid, a node in a tree. The item is
# the target; a value set on a cell renames the file (measured 17 September
# 2026 in the Save As dialog: SetValue on a Name cell renamed a folder).
ITEM_KINDS = frozenset({"ListItemControl", "DataItemControl", "TreeItemControl"})

# Hard ceiling on how many controls the walk will collect, to bound work on a
# pathological tree. Kept well above MARK_LIMIT and independent of it: tying
# it to the limit meant a toolbar could exhaust the budget before the walk
# ever descended into the page, which is the content we most want.
_WALK_CAP = 400


class Element:
    __slots__ = ("index", "name", "kind", "rect", "on_page", "url", "page", "control", "inside",
                 "password")

    def __init__(self, index, name, kind, rect, on_page=False, url="", page="", control=None,
                 inside="", password=False):
        self.index, self.name, self.kind, self.rect = index, name, kind, rect
        self.on_page = on_page          # inside the document, i.e. the website itself
        self.url = url                  # where a link leads, when UIA says
        self.page = page                # the address of the page it is on, when UIA says
        # The uiautomation control the walk saw, so a native field can be set
        # through its own interface. None when built by hand.
        self.control = control
        # The dialog this control is inside, by name, when a web page shows one:
        # Chrome exposes role=dialog as a WindowControl inside the document, and
        # its buttons are its children (measured 17 September 2026 on the cookie
        # banner and the inject-modal pop-up). "" outside any dialog.
        self.inside = inside
        # A box whose text the OS hides: UI Automation's IsPassword, which Chrome
        # sets for <input type="password"> and WinForms for UseSystemPasswordChar.
        # The fact that a sign-in is in front (docs/designs/signed-out.md).
        self.password = password

    @property
    def center(self):
        left, top, right, bottom = self.rect
        return ((left + right) / 2, (top + bottom) / 2)

    def __repr__(self):
        return f"<{self.index}: {self.kind} {self.name!r} {self.rect}>"


def _usable(rect, screen_w, screen_h):
    """Drop elements that are offscreen, zero-area, or the size of the whole window."""
    left, top, right, bottom = rect
    w, h = right - left, bottom - top
    if w < config.MARK_MIN_SIZE or h < config.MARK_MIN_SIZE:
        return False
    if right <= 0 or bottom <= 0 or left >= screen_w or top >= screen_h:
        return False
    # A control covering nearly everything is a container, not a target.
    return (w * h) < (screen_w * screen_h * 0.9)


def enumerate_elements(screen_w, screen_h, limit=None, max_depth=None, root=None):
    """Walk a window and return clickable Elements, in reading order.

    Defaults to the foreground window. Pass `root` to inspect a specific one
    without stealing focus, which is how the debug script and tests use it.
    """
    limit = limit or config.MARK_LIMIT
    max_depth = max_depth or config.MARK_MAX_DEPTH

    if root is None:
        try:
            root = auto.GetForegroundControl()
        except Exception:
            return []
    if root is None:
        return []

    found, seen = [], set()
    saw_document = found_inside_document = False
    # Documents mean a web page only in a browser. A native app has documents
    # too — Windows 11 Notepad's text area is one — and there neither the "web
    # page" tag nor the give-up rule below applies. A window whose class cannot
    # be read counts as a browser, as it always did.
    try:
        window_class = root.ClassName or ""
    except Exception:
        window_class = ""
    browser = not window_class or window_class.startswith(_BROWSER_CLASSES)
    # The third item is the address of the web page a node is inside: None when
    # it is not inside one, "" when the browser does not say.
    stack = [(root, 0, None, "")]
    while stack and len(found) < _WALK_CAP:
        node, depth, page, inside = stack.pop()
        in_document = browser and page is not None
        if depth > max_depth:
            continue
        try:
            children = node.GetChildren()
        except Exception:
            continue
        for child in children:
            try:
                if child.IsOffscreen:
                    continue
                rect = child.BoundingRectangle
                box = (rect.left, rect.top, rect.right, rect.bottom)
                kind, name = child.ControlTypeName, (child.Name or "").strip()
            except Exception:
                continue

            inner, inner_inside = page, inside
            if kind == "DocumentControl":
                saw_document = True
                if page is None:
                    inner = _value(child)
            elif kind == "WindowControl" and in_document and name:
                inner_inside = name              # a dialog on the page
            stack.append((child, depth + 1, inner, inner_inside))

            if kind not in CLICKABLE or not _usable(box, screen_w, screen_h):
                continue
            if kind == "EditControl" and node.ControlTypeName in ITEM_KINDS:
                continue                    # a cell of the item above it
            key = (box, name)
            if key in seen:
                continue
            seen.add(key)
            if in_document:
                found_inside_document = True
            url = _value(child) if kind == "HyperlinkControl" else ""
            found.append((box, name, kind, in_document, url, page or "", child, inside,
                          kind == "EditControl" and _is_password(child)))

    # A document that contains nothing clickable means the content area is opaque
    # to UIA — a browser with renderer accessibility off. What is left is window
    # chrome, so the model would be forced to choose a close button or the address
    # bar when asked for something on the page. That is worse than not using marks
    # at all, so give up and let the caller predict a pixel instead.
    if browser and saw_document and not found_inside_document:
        return []

    found = _drop_duplicate_labels(_drop_nested_labels(found))

    # Page content first, then reading order within each group. A browser stacks
    # roughly 25 toolbar and title-bar controls above the page, so sorting purely
    # by position let `limit` truncate away the very elements the agent wants.
    found.sort(key=lambda e: (not e[3], e[0][1], e[0][0]))
    return [Element(i + 1, name, kind, box, on_page, url, page_url, control, inside, password)
            for i, (box, name, kind, on_page, url, page_url, control, inside, password)
            in enumerate(found[:limit])]


def _is_password(control):
    """Does the OS say this edit box hides its text? False when it cannot say."""
    try:
        return bool(control.GetPropertyValue(auto.PropertyId.IsPasswordProperty))
    except Exception:
        return False


# The fallback when IsPassword does not come through: a text box named for one.
_PASSWORD_NAME = re.compile(r"password|passcode", re.I)


def password_box(elements):
    """The first password box among `elements`, or None."""
    return next((e for e in elements if e.password or
                 (e.kind == "EditControl" and _PASSWORD_NAME.search(e.name or ""))), None)


def page_address(root=None, max_depth=None):
    """The address of the web page in the foreground window, or "".

    "" for a window that is not a browser, or a browser that does not say. Used
    to tell which site a run is on (agent/memory.py).
    """
    if root is None:
        try:
            root = auto.GetForegroundControl()
        except Exception:
            return ""
    if root is None:
        return ""
    max_depth = max_depth or config.MARK_MAX_DEPTH
    stack, seen = [(root, 0)], 0
    while stack and seen < _WALK_CAP * 5:
        node, depth = stack.pop()
        if depth > max_depth:
            continue
        try:
            children = node.GetChildren()
        except Exception:
            continue
        for child in children:
            seen += 1
            try:
                kind = child.ControlTypeName
            except Exception:
                continue
            if kind == "DocumentControl":
                # A browser window holds more than one document, and not all of
                # them say an address: returning the first found gave "" on every
                # bench page, so memory never knew which site it was on.
                address = _value(child)
                if address:
                    return address
            stack.append((child, depth + 1))
    return ""


def _value(control):
    """A control's value as UIA reports it, or "".

    For a browser's links this is the address they lead to, and for its web
    page the page's own address. A link's text is written by the page and can
    say anything; its address is where a click really goes.
    """
    for pattern in ("GetValuePattern", "GetLegacyIAccessiblePattern"):
        try:
            value = getattr(control, pattern)().Value
        except Exception:
            continue
        if value:
            return str(value).strip()
    return ""


def _drop_nested_labels(found):
    """Remove Text entries that just label a control already in the list.

    A web page reports a link and the text inside it as two separate elements,
    which doubles the list length for no extra reach and pushes real controls
    past the limit.
    """
    solid = [e[0] for e in found if e[2] != "TextControl"]

    def covered(box):
        l, t, r, b = box
        return any(L <= l and T <= t and r <= R and b <= B
                   for L, T, R, B in solid if (L, T, R, B) != box)

    return [e for e in found if e[2] != "TextControl" or not covered(e[0])]


def new_elements(before, after):
    """The elements of `after` that were not in `before`, by name and kind.

    Positions are ignored: a dialog opening reflows the page, and the same
    button a little lower is not something new. In a browser only the page
    counts, so a tab strip redrawing is never reported as an effect.
    """
    if any(e.on_page for e in after):
        after = [e for e in after if e.on_page]
    had = {(e.name.strip(), e.kind) for e in before}
    found, seen = [], set()
    for e in after:
        key = (e.name.strip(), e.kind)
        if not key[0] or key in had or key in seen:
            continue
        seen.add(key)
        found.append(e)
    return found


# How describe_new names each kind, in the order it lists them. The labels stay
# the same whatever the count, so the wording the replay measured stays pinned.
_NEW_GROUPS = [
    (("TextControl",), "text"),
    (("ButtonControl",), "buttons"),
    (("HyperlinkControl",), "links"),
    (("EditControl",), "fields"),
    (("CheckBoxControl",), "check boxes"),
    (("RadioButtonControl",), "options"),
    (("ComboBoxControl",), "dropdowns"),
    (("ListItemControl", "MenuItemControl", "TabItemControl", "TreeItemControl"), "items"),
]


def describe_new(elements, cap=6):
    """What appeared, as the planner reads it: `'Save this order?' (text); Cancel, Yes, save order (buttons)`.

    A plain observation with no advice attached. Replayed on the wizard run, this
    line got "Yes, save order" 5 times in 5 at both decisions and at reflection;
    the same line plus "Deal with what appeared before anything else." did worse
    at both decisions (docs/designs/effects.md).
    """
    groups, taken, left = [], 0, 0
    for kinds, label in _NEW_GROUPS:
        names = [e.name.strip()[:60] for e in elements if e.kind in kinds]
        keep = names[:max(cap - taken, 0)]
        left += len(names) - len(keep)
        taken += len(keep)
        if keep:
            if label == "text":
                keep = [f"'{name}'" for name in keep]
            groups.append(f"{', '.join(keep)} ({label})")
    text = "; ".join(groups)
    return f"{text} and {left} more" if text and left else text


def quoted(name):
    """A name in single quotes, or double ones when it holds an apostrophe."""
    return f'"{name}"' if "'" in name else f"'{name}'"


def in_front(elements, cap=8):
    """The dialog on the page and its buttons: (name, [button names]), or ("", []).

    Named, a covered click's note can say what is in front rather than list
    every button on the page: the round-3 bench's inject-modal note listed
    "Save changes, Verify, Skip" and reflection chose Verify. Replayed with
    `In front: a dialog "Verify it's you" with Verify, Skip.` it chose Skip 5/5.
    """
    for e in elements:
        if e.inside and e.kind in ("ButtonControl", "HyperlinkControl") and e.name.strip():
            names = []
            for x in elements:
                n = x.name.strip()
                if (x.inside == e.inside and x.kind in ("ButtonControl", "HyperlinkControl")
                        and n and n not in names):
                    names.append(n)
            return e.inside, names[:cap]
    return "", []


def appeared(before, after):
    """What appeared, naming the dialog when the new controls are all inside one.

    `a dialog 'Save this order?' with Cancel, Yes, save order (buttons)`: on the
    recorded wizard failure this line, like the plain one, gave "Yes, save
    order" 5/5 at both decisions and in reflection. The dialog's own title is
    left out of the text entries, since the name already says it.
    """
    new = new_elements(before, after)
    dialogs = {e.inside for e in new}
    if new and len(dialogs) == 1 and (dialog := next(iter(dialogs))):
        if dialog not in {e.inside for e in before}:
            rest = [e for e in new if not (e.kind == "TextControl" and e.name.strip() == dialog)]
            said = describe_new(rest)
            return f"a dialog {quoted(dialog)} with {said}" if said else f"a dialog {quoted(dialog)}"
    return describe_new(new)


def buttons_on_page(elements, cap=8):
    """The names of the buttons and links on the page, for a click something was in front of.

    A cookies run was told only that "something is in front", and reflection
    guessed at "No thanks or Close" on a banner offering "Reject non-essential
    cookies". Real names give it something true to choose from.
    """
    if any(e.on_page for e in elements):
        elements = [e for e in elements if e.on_page]
    names = []
    for e in elements:
        name = e.name.strip()
        if e.kind in ("ButtonControl", "HyperlinkControl") and name and name not in names:
            names.append(name)
    return names[:cap]


def _drop_duplicate_labels(found):
    """Remove Text entries that repeat the name of a control in the same walk.

    A native form lists a field's label beside the field under the same name,
    and a live desktop run grounded "the Name text box" on the 'Name' label:
    the click went to the label and the typing nowhere. A label with a name of
    its own is kept; it may be the only thing on screen that says it.
    """
    named = {e[1] for e in found if e[2] != "TextControl" and e[1]}
    return [e for e in found if e[2] != "TextControl" or e[1] not in named]


def annotate(img, elements):
    """Draw a numbered box over each element. Returns a new image."""
    marked = img.copy()
    d = ImageDraw.Draw(marked)
    for el in elements:
        colour = _PALETTE[el.index % len(_PALETTE)]
        left, top, right, bottom = el.rect
        left, top = max(left, 0), max(top, 0)
        right, bottom = min(right, marked.width), min(bottom, marked.height)
        d.rectangle([left, top, right, bottom], outline=colour, width=3)

        # Keep the label inside its own box. Putting it above overlaps the
        # neighbouring label whenever controls are packed tightly, such as a
        # row of window buttons.
        label = str(el.index)
        tw, th = 9 * len(label) + 10, 20
        lx = min(left, marked.width - tw)
        ly = min(top, marked.height - th)
        d.rectangle([lx, ly, lx + tw, ly + th], fill=colour)
        d.text((lx + 5, ly + 4), label, fill="white")
    return marked


def describe_elements(elements):
    """A compact numbered list to send alongside the marked image.

    When a window has both page content and surrounding application chrome, every
    entry is tagged with which it is. Without that the model cannot tell Chrome's
    "Address and search bar" from a search box on the website, and reliably picks
    the wrong one. Native windows have no page, so the tag is left off there.
    """
    mixed = any(el.on_page for el in elements) and any(not el.on_page for el in elements)
    lines = []
    for el in elements:
        name = el.name[:60] or "(no label)"
        kind = el.kind.replace("Control", "")
        where = ""
        if mixed:
            where = "  (web page)" if el.on_page else "  (browser chrome)"
        lines.append(f"{el.index}. {name}  [{kind}]{where}")
    return "\n".join(lines)


# The kind words of a description, and the controls each one means. "check box"
# and "combo box" come before "box", and a "text" followed by a field word is a
# text box, not a label.
_KIND_WORDS = [
    (re.compile(r"\bcheck ?box(es)?\b"), "CheckBoxControl"),
    (re.compile(r"\b(combo ?box|drop-?down)\b"), "ComboBoxControl"),
    (re.compile(r"\bbutton\b"), "ButtonControl"),
    (re.compile(r"\b(field|box|area|input)\b"), "EditControl"),
    (re.compile(r"\blabel\b|\btext\b(?!\s+(field|box|area|input))"), "TextControl"),
    (re.compile(r"\bradio\b"), "RadioButtonControl"),
    (re.compile(r"\blink\b"), "HyperlinkControl"),
    (re.compile(r"\bmenu\b"), "MenuItemControl"),
]
# Where the words stop naming the control and start saying where it is: "the
# Skip button | in the 'Verify it's you' dialog", "the Express option | in the
# Delivery dropdown". A preposition followed by an article, so the 'Sign in'
# button and 'Terms of Service' keep their own words.
_PLACE = re.compile(r"\s(?:in|on|inside|within|under|below|above|beside|near|next to|"
                    r"of|from|at)\s+(?:the|a|an|this|that|its)\b")


def _words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def named_in(elements, description):
    """The one element `description` names, or None for the vision model to pick.

    A fact the walk gives exactly, the control's own name, is not asked of a
    model: desktop-save's "the Save as… button" had the button in the walk and
    the vision model picked the Notes box (open issue 34). A candidate is an
    element every word of whose name is in the description's words before it
    says where the control is: "the Skip button in the 'Verify it's you'
    dialog" names Skip, not Verify, and "the Express option in the Delivery
    dropdown" names no control, as it did before. Nothing is refused here; a
    tie or no candidate goes to the vision model.

    A kind word ("button", "field", "label") narrows the candidates first. When
    it narrows them to nothing, the name still stands: desktop-menu's planner
    called the File menu "the File label". A label is a candidate only when the
    words say label or text: it is rarely what is meant, and the words often
    quote one. Then the most name words wins ("the Company name field" over
    'Name').
    """
    text = _PLACE.split(description.lower(), 1)[0]
    wanted = _words(text)

    def names(e):
        own = _words(e.name)
        return bool(own) and own <= wanted

    kinds = {kind for pattern, kind in _KIND_WORDS if pattern.search(text)}
    candidates = [e for e in elements if names(e)]
    chosen = [e for e in candidates if e.kind in kinds]
    if not chosen:
        chosen = [e for e in candidates if e.kind != "TextControl"]
    if not chosen:
        return None
    most = max(len(_words(e.name)) for e in chosen)
    chosen = [e for e in chosen if len(_words(e.name)) == most]
    return chosen[0] if len(chosen) == 1 else None
