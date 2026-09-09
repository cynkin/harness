"""Ask the VLM about a screenshot. Image in, answer out — nothing here touches the OS."""
import json, re
from . import config, ollama


def describe(img):
    return ollama.generate(config.VLM, image=img, num_predict=120, prompt=
        "Describe this screen in at most 3 short lines: which application or page is "
        "open, the main interactive elements, and any text typed into input fields. "
        "Be factual. Do not suggest actions.")


def ask(img, question):
    return ollama.generate(config.VLM, image=img, num_predict=120, prompt=
        f"Answer this question about the screenshot factually and briefly: {question}\n"
        f"Describe only what is actually visible in this image. If you cannot see the "
        f"thing being asked about, say so plainly rather than describing what a page "
        f"like this usually looks like.")


def is_true(img, claim):
    raw = ollama.generate(config.VLM, image=img, num_predict=8, prompt=
        f'Look at this screenshot. Is this true right now: "{claim}"? Answer ONLY yes or no.')
    return raw.strip().lower().startswith("yes")


def _extract_xy(raw):
    """Pull x,y out of the model's reply.

    Labelled keys win over bare numbers, and each key is matched on its own so
    that {"y":384,"x":512} is not read back-to-front.
    """
    def key(name):
        m = re.search(rf'\b{name}\b"?\s*[:=]\s*(-?\d+(?:\.\d+)?)', raw, re.I)
        return float(m.group(1)) if m else None

    x, y = key("x"), key("y")
    if x is not None and y is not None:
        return x, y
    nums = re.findall(r'-?\d+(?:\.\d+)?', raw)
    if len(nums) < 2:
        raise ValueError(f"no coordinates in: {raw!r}")
    return float(nums[0]), float(nums[1])


def locate(img, description):
    """Where is `description` in this image? Returns pixel coords within `img`."""
    raw = ollama.generate(config.VLM, image=img, num_predict=32, prompt=
        f'Return ONLY {{"x":<int>,"y":<int>}} for the pixel center of {description}.')
    x, y = _extract_xy(raw)
    if x <= 1000 and y <= 1000:          # MAI-UI answers on a 0-1000 normalized grid
        return x / 1000 * img.width, y / 1000 * img.height

    # Raw pixels, which are relative to whatever we actually sent — so undo any
    # shrinking to get back to coordinates in the caller's image.
    scale = ollama.scale_for(img)
    return x / scale, y / scale


# The reply is constrained to this, so "index" always comes back as a number.
MARK_SCHEMA = {
    "type": "object",
    "properties": {"index": {"type": "integer"}},
    "required": ["index"],
}


def pick_mark(marked_img, listing, description):
    """Which numbered mark is `description`? Returns an int index, or None.

    `marked_img` already has the numbered boxes drawn on it and `listing` is the
    matching numbered text. Picking from a fixed set is a much easier question
    than predicting a coordinate, which is the whole point of set-of-marks.
    """
    raw = ollama.generate(
        config.VLM, image=marked_img, num_predict=32, schema=MARK_SCHEMA,
        prompt=f"Each interactive element on this screen is outlined and numbered.\n"
               f"{listing}\n\n"
               f"Which number is: {description}?\n"
               f"Entries tagged (web page) belong to the website itself. Entries "
               f"tagged (browser chrome) are parts of the browser around it — the "
               f"address bar, tabs, back and reload buttons, window controls.\n"
               f"Anything described as being on the page, on the site, or by the "
               f"site's name is a (web page) entry. In particular a search box on a "
               f"website is NOT the browser's 'Address and search bar'.\n"
               f"Conversely the words browser, address bar, URL bar, tab, back, "
               f"forward, reload, bookmark or window name a (browser chrome) entry.\n"
               f"The list may also be incomplete. Answer 0 unless one entry is "
               f"clearly the thing described.\n"
               f'Reply with only {{"index": <number>}}, using 0 for no match.')
    try:
        index = int(json.loads(raw)["index"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        m = re.search(r'-?\d+', raw)
        if not m:
            return None
        index = int(m.group())
    return index or None                 # 0 means "none of these"
