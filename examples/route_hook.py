"""A sample `route` hook (docs/designs/agents-next.md 4, docs/designs/hooks.md). Not enabled.

cuse asks it, before each driver call that offers tools, which model role takes the call. It
reads one JSON object on stdin (step, reason, previous, last, prompt, images, ...) and prints
{"model": "driver" | "helper" | "strong"}. A retry never reaches it: cuse keeps the model that
failed, so its cache stays.

This one: a long prompt or a picture goes to the strong model, two failed steps in a row go to
the strong model, and otherwise the driver. Edit the rules to taste.

To use it, add to cuse.toml (a role with no model in cuse.toml falls back to the driver):

    [[hooks]]
    on = "route"
    run = "python examples/route_hook.py"
    timeout = 5
"""
import json
import sys

LONG_PROMPT = 200_000           # tokens


def choose(data: dict) -> str:
    last = [str(x) for x in data.get("last") or []]
    if data.get("images"):
        return "strong"
    if int(data.get("prompt") or 0) >= LONG_PROMPT:
        return "strong"
    if len(last) >= 2 and all("-> failed" in x for x in last[-2:]):
        return "strong"
    return "driver"


def main() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        data = {}
    print(json.dumps({"model": choose(data)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
