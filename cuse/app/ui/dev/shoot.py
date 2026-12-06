"""Screenshots for the ui-check skill: one hidden, seeded browser (agent.web.hidden.isolated, never
a fresh profile), each page at a fixed size, saved as PNG.

    python cuse/app/ui/dev/shoot.py OUT_DIR name=URL [name=URL ...]      any pages
    python cuse/app/ui/dev/shoot.py OUT_DIR --app http://127.0.0.1:8770/?token=dev
           [--states empty,running,...] [--themes dark,light] [--frames steps,frames] [--layouts sidebar,rail]

`--app` drives the mock server (dev/mock_server.py) through every state in STATES, in each theme
and frame style (docs/designs/app-site-design.md), named <state>-<theme>-<frame>.png.
Options: --size 1280x800, --scale 1, --wait 2.
"""
import argparse
import base64
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from agent.web import hidden  # noqa: E402

OPEN = "[...document.querySelectorAll('.sb-main')].find((b) => b.textContent.includes(%s))?.click();"
SETTINGS = ("document.querySelector('.sb-foot-row[title^=\"Settings\"]')?.click();"
            "await new Promise((r) => setTimeout(r, 500));"
            "[...document.querySelectorAll('button, a')].find((b) => b.textContent.trim() === 'Appearance')?.click();")
SCHED = ("await fetch('/dev/schedules?empty=%s&token=dev');"
         "document.querySelector('.sb-foot-row[title^=\"Tasks that run\"]')?.click();")
# The app's states, by what the mock serves. Each is code run after the page loaded.
STATES = {
    "empty": "sessionStorage.setItem('cuse.hero-played', '1'); document.querySelector('.sb-new').click();",
    "running": OPEN % json.dumps("Compare the pric"),
    "needs": OPEN % json.dumps("Python installer"),
    "question": OPEN % json.dumps("Saturday"),
    "done": OPEN % json.dumps("travel book"),
    "long": OPEN % json.dumps("Go through every"),
    "failed": OPEN % json.dumps("Fix the failing"),
    "settings": SETTINGS,
    "settings-permissions": SETTINGS.replace("'Appearance'", "'Permissions'"),
    "settings-limits": SETTINGS.replace("'Appearance'", "'Limits'"),
    # Scheduled (docs/designs/scheduled-app.md): the open schedule, the form, and the empty place.
    "scheduled": SCHED % "0",
    "scheduled-new": SCHED % "0" + "await new Promise((r) => setTimeout(r, 400));"
                     "[...document.querySelectorAll('.sched .btn')].find((b) => b.textContent.trim() === 'New')?.click();",
    "scheduled-empty": SCHED % "1",
}


def program():
    for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
              shutil.which("msedge"), shutil.which("chrome")):
        if p and Path(p).exists():
            return p
    raise SystemExit("no Edge or Chrome found")


def shoot(out, shots, size="1280x800", scale=1.0, wait=2.0):
    """shots: (name, url, code-or-''). Saves out/name.png for each."""
    w, h = (int(v) for v in size.split("x"))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with hidden.isolated(program()) as c:
        target = c.call("Target.createTarget", url="about:blank")["targetId"]
        s = c.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        c.call("Page.enable", session=s)
        c.call("Emulation.setDeviceMetricsOverride", session=s, width=w, height=h, deviceScaleFactor=scale, mobile=False)
        for name, url, code in shots:
            c.call("Page.navigate", session=s, url=url)
            time.sleep(wait)
            if code:
                c.call("Runtime.evaluate", session=s, expression=f"(async () => {{ {code} }})()", awaitPromise=True)
                time.sleep(wait)
            data = c.call("Page.captureScreenshot", session=s, format="png", timeout=30)["data"]
            (out / f"{name}.png").write_bytes(base64.b64decode(data))
            print(out / f"{name}.png", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("shots", nargs="*")
    ap.add_argument("--app", default="")
    ap.add_argument("--states", default=",".join(STATES))
    ap.add_argument("--themes", default="dark,light")
    ap.add_argument("--frames", default="steps,frames")
    ap.add_argument("--layouts", default="sidebar")
    ap.add_argument("--size", default="1280x800")
    ap.add_argument("--scale", type=float, default=1)
    ap.add_argument("--wait", type=float, default=2)
    a = ap.parse_args()
    shots = [(n, u, "") for n, u in (s.split("=", 1) for s in a.shots)]
    if a.app:
        for state in a.states.split(","):
            for theme in a.themes.split(","):
                for frame in a.frames.split(","):
                    for layout in a.layouts.split(","):
                        look = (f"document.documentElement.dataset.theme = '{theme}';"
                                f"document.documentElement.dataset.frame = '{frame}';"
                                f"document.documentElement.dataset.layout = '{layout}';")
                        name = f"{state}-{theme}-{frame}" + ("" if layout == "sidebar" else f"-{layout}")
                        shots.append((name, a.app, look + STATES[state]))
    shoot(a.out, shots, a.size, a.scale, a.wait)


if __name__ == "__main__":
    main()
