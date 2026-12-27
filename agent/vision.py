"""Ask the VLM about a screenshot. Image in, answer out — nothing here touches the OS."""
import json, re
from . import config, ollama


def describe(img):
    return ollama.generate(config.VLM, image=img, num_predict=120,
        label="vision: describing the screen", prompt=
        "Describe this screen in at most 3 short lines: which application or page is "
        "open, the main interactive elements, and any text typed into input fields. "
        "Be factual. Do not suggest actions.")


def ask(img, question):
    return ollama.generate(config.VLM, image=img, num_predict=120,
        label="vision: answering a look", prompt=
        f"Answer this question about the screenshot factually and briefly: {question}\n"
        f"Describe only what is actually visible in this image. If you cannot see the "
        f"thing being asked about, say so plainly rather than describing what a page "
        f"like this usually looks like.")


def next_move(img, goal, why):
    """One move toward `goal` on this screenshot, in the screen's words, or ""
    — the writer's focus in typesafe-computer-use, which sees the capture too.
    The text advisor reads a page as lines and cannot tell ten similar
    listings apart; this model looks at them."""
    return ollama.generate(config.VLM, image=img, num_predict=60,
        label="vision: the next move", prompt=
        # Asked plainly: with "answer NONE if no move helps" in the prompt it
        # answered NONE on every stuck booking.com screen; asked this way it
        # named the filter that led on.
        f"Goal: {goal}\n"
        f"What is the single next UI action on this screen? "
        f"Answer like: Click 'X'").strip().strip('"')


STILL_SCHEMA = {
    "type": "object",
    "properties": {"answers": {"type": "array",
                               "items": {"type": "string",
                                         "enum": ["yes", "no", "not shown"]}}},
    "required": ["answers"],
}


def still_true(img, claims):
    """For each claim, "yes", "no" or "not shown", in one call.

    Used just before a save, on steps already ticked off: a wrong click can
    undo one, and saving then records the wrong thing. "not shown" matters as
    much as the other two — on the last page of a form the fields from the first
    are not on screen, and that is not the same as being wrong. Anything that
    cannot be read comes back "not shown", so doubt never undoes a step.
    """
    listing = "\n".join(f"{n}. {claim}" for n, claim in enumerate(claims, 1))
    raw = ollama.generate(
        config.VLM, image=img, num_predict=12 * len(claims) + 24, schema=STILL_SCHEMA,
        label="vision: re-checking done steps",
        prompt=f'Look at this screenshot. For each numbered statement, answer "yes" if '
               f'the screen shows it is true, "no" if the screen shows it is not true, '
               f'or "not shown" if what it is about is not on this screen at all.\n\n'
               f"{listing}\n\nGive exactly {len(claims)} answers, in order.")
    unsure = ["not shown"] * len(claims)
    try:
        answers = json.loads(re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip())["answers"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return unsure
    if not isinstance(answers, list) or len(answers) != len(claims):
        return unsure
    return [a if a in ("yes", "no", "not shown") else "not shown" for a in answers]


ITEMS_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {"type": "string"}, "maxItems": 40}},
    "required": ["items"],
}


def list_items(img, what):
    """The text of each item a person could click in `img`, top to bottom.

    For a region UI Automation shows as empty although something is drawn in
    it (agent/native/window.py): `what` says what the region is, "a tree called
    'Folders'". Only text that is visibly there; [] when nothing is readable.
    """
    raw = ollama.generate(
        config.VLM, image=img, num_predict=200, schema=ITEMS_SCHEMA,
        label="vision: listing items UI Automation cannot see",
        prompt=f"This image is {what} in a Windows app. List the text of every item in it "
               f"a person could click, from top to bottom, exactly as it is written. "
               f"Only text you can see in this image. If there is none, give an empty list.")
    try:
        items = json.loads(re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip())["items"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return []
    seen, out = set(), []
    for item in items if isinstance(items, list) else []:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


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
    raw = ollama.generate(config.VLM, image=img, num_predict=32,
        label="vision: guessing a pixel", prompt=
        f'Return ONLY {{"x":<int>,"y":<int>}} for the pixel center of {description}.')
    x, y = _extract_xy(raw)
    if x <= 1000 and y <= 1000:          # MAI-UI answers on a 0-1000 normalized grid
        return x / 1000 * img.width, y / 1000 * img.height

    # Raw pixels, which are relative to whatever we actually sent — so undo any
    # shrinking to get back to coordinates in the caller's image.
    scale = ollama.scale_for(img)
    return x / scale, y / scale
