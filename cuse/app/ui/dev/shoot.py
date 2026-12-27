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
    "done": OPEN % json.dumps("cheapest and the most"),
    "usage": OPEN % json.dumps("Summarise yesterda") + (
        "await new Promise((r) => setTimeout(r, 800));"
        "const ta = document.getElementById('composer-continue'); ta.value = '/usage';"
        "ta.dispatchEvent(new Event('input', {bubbles: true}));"
        "ta.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));"
        "await new Promise((r) => setTimeout(r, 900));"
        "document.querySelector('.cmd-card')?.scrollIntoView({block: 'start'});"),
    "long": OPEN % json.dumps("Go through every"),
    "failed": OPEN % json.dumps("Fix the failing"),
    "settings": SETTINGS,
    "settings-permissions": SETTINGS.replace("'Appearance'", "'Permissions'"),
    "settings-limits": SETTINGS.replace("'Appearance'", "'Limits'"),
    # Scheduled (docs/designs/scheduled-app.md): the open schedule, the form, and the empty place.
    "scheduled": SCHED % "0",
    "scheduled-new": SCHED % "0" + "await new Promise((r) => setTimeout(r, 400));"
                     "[...document.querySelectorAll('.sched .btn')].find((b) => b.textContent.trim() === 'New')?.click();",
    "scheduled-edit": SCHED % "0" + "await new Promise((r) => setTimeout(r, 400));"
                      "[...document.querySelectorAll('.sched .btn')].find((b) => b.textContent.trim() === 'Edit')?.click();",
    "scheduled-empty": SCHED % "1",
}
# The microphone while it records (multimodal.md 4): the look only, as a headless browser has none.
MIC_ON = ("await new Promise((r) => setTimeout(r, 400));"
          "document.querySelectorAll('.mic-btn').forEach((b) => { b.classList.add('on'); b.querySelector('.mic-time').hidden = false;"
          " b.querySelector('.mic-time').textContent = '12s';"
          " b.querySelector('svg').innerHTML = '<rect x=\"5\" y=\"5\" width=\"10\" height=\"10\" rx=\"2\"/>'; });")
STATES["empty-mic"] = STATES["empty"] + MIC_ON
# profiles-app.md: the task's own options open, and the two Settings pages it added.
STATES["empty-options"] = STATES["empty"] + ("await new Promise((r) => setTimeout(r, 400));"
                                             "document.querySelector('.ec-more')?.click();")
# A picker open (the workspace one under the composer, else the model chip).
STATES["empty-picker"] = STATES["empty"] + ("await new Promise((r) => setTimeout(r, 400));"
                                            "const m = document.querySelector('.mp'); if (m) { m.effort = 'medium'; m.click(); }")
# The same failed task with another reason, as the harness writes it: a key the service refused, and one of no known kind.
def failed_with(reason):
    answer = json.dumps('"answer": ' + json.dumps(reason))
    return ("const real = window.fetch; window.fetch = async (...a) => { const r = await real(...a);"
            "return new Response((await r.text()).replace(/\"answer\":\\s*\"ProviderError(?:\\\\.|[^\"\\\\])*\"/g, () => " + answer + "),"
            " { status: r.status, headers: r.headers }); };") + STATES["failed"]


STATES["failed-key"] = failed_with('No model could be reached: no model of driver answered: deepseek:deepseek-flash: HTTP 401 '
                                   '{"error":{"message":"Authentication Fails, Your api key: ****0000 is invalid"}}')
STATES["failed-unknown"] = failed_with("The policy file has a mistake in line 3, so nothing is run.")
# A model the cost limit cannot count (no known price).
STATES["empty-unpriced"] = STATES["empty"] + ("await new Promise((r) => setTimeout(r, 400));"
    "const m = document.querySelector('.mp'); m.model = 'openai:gpt-next'; m.dispatchEvent(new Event('change'));")
# prompt-diffs-screens.md: the menu (option A) with a command typed, the box in an @file's colour,
# the commands' sheet, and an edit's diff in an opened group.
_TYPE = ("await new Promise((r) => setTimeout(r, 800));"
         "const ta = document.getElementById('composer-continue'); ta.focus(); ta.value = %s;"
         "ta.setSelectionRange(ta.value.length, ta.value.length);"
         "ta.dispatchEvent(new Event('input', {bubbles: true}));"
         "await new Promise((r) => setTimeout(r, 600));")
STATES["menu"] = OPEN % json.dumps("travel book") + _TYPE % json.dumps("/c")
STATES["lead-file"] = OPEN % json.dumps("travel book") + _TYPE % json.dumps("/context now")
STATES["menu-home"] = STATES["empty"] + ("await new Promise((r) => setTimeout(r, 600));"
                                         "const t = document.querySelector('.ec-input'); t.focus(); t.value = '/';"
                                         "t.dispatchEvent(new Event('input', {bubbles: true}));"
                                         "await new Promise((r) => setTimeout(r, 600));")
STATES["diff"] = OPEN % json.dumps("most expensive travel") + (
    "await new Promise((r) => setTimeout(r, 800));"
    "document.querySelectorAll('details.grp').forEach((d) => { d.open = true; d.dispatchEvent(new Event('toggle')); });"
    "await new Promise((r) => setTimeout(r, 500));"
    "document.querySelector('.sdiff')?.scrollIntoView({block: 'center'});")
STATES["settings-profiles"] = SETTINGS.replace("'Appearance'", "'Profiles'")
STATES["settings-connections"] = SETTINGS.replace("'Appearance'", "'Hooks and MCP'")
_WAIT = "await new Promise((r) => setTimeout(r, 600));"
_CLICK = "[...document.querySelectorAll('%s')].find((b) => b.textContent.trim() === %s)?.click();"
STATES["settings-profile-research"] = STATES["settings-profiles"] + _WAIT + _CLICK % (".pf-tab", "'research'")
STATES["settings-mcp-add"] = STATES["settings-connections"] + _WAIT + _CLICK % (".btn", "'Add server'")
# A save through the page itself: the mock writes its temp home, so a script error shows here.
STATES["settings-profile-saved"] = STATES["settings-profile-research"] + _WAIT + (
    "const d = document.querySelector('input[aria-label=\"Description\"]'); d.value = 'Saved from the page';"
    "d.dispatchEvent(new Event('input', {bubbles: true}));") + _CLICK % (".btn", "'Save profile'") + _WAIT
STATES["settings-hook-edit"] =STATES["settings-connections"] + _WAIT + (
    "[...document.querySelectorAll('.cx-row')].find((r) => r.textContent.includes('check-shell'))"
    "?.querySelector('.btn')?.click();" + _WAIT + "document.querySelector('.cx-edit')?.scrollIntoView({block: 'start'});")
# automations.md, "In the app": the list, and the form for each trigger.
STATES["settings-automations"] = SETTINGS.replace("'Appearance'", "'Automations'")
STATES["settings-automation-add"] = STATES["settings-automations"] + _WAIT + _CLICK % (".btn", "'Add automation'")
for _kind in ("Webhook", "Mail"):
    STATES[f"settings-automation-{_kind.lower()}"] = STATES["settings-automation-add"] + _CLICK % (".seg", f"'{_kind}'")
# The programs installed apart (internal notes, internal notes): off and not there, on and open, on and not open, and a person's own entry.
for _name, _at, _use in (("off", "none", "off"), ("on", "open", "on"), ("closed", "closed", "on"), ("own", "own", "on")):
    STATES[f"settings-programs-{_name}"] = (
        f"await fetch('/dev/programs?state={_at}&token=dev');"
        "await fetch('/api/settings', {method: 'PUT', headers: {'Content-Type': 'application/json', 'X-Cuse-Token': 'dev'},"
        f" body: JSON.stringify({{control: {{use: '{_use}'}}, monitor: {{use: '{_use}'}}}})}});"
        "await (await import('/app.js')).refreshInfo();" + SETTINGS.replace("'Appearance'", "'Workspace'") + _WAIT
        + "[...document.querySelectorAll('.set-section h2')].find((h) => h.textContent.includes('watch-mon'))?.scrollIntoView({block: 'center'});")
STATES["done-mic"] = STATES["done"] + MIC_ON
# The notices about control (internal notes): closed, stopped, and stopped beside another toast.
STATES["control-closed"] = STATES["running"] + "await fetch('/dev/programs?state=closed&token=dev');"
STATES["control-stopped"] = STATES["running"] + "await fetch('/dev/programs?stopped=1&token=dev');"
STATES["control-stopped-both"] = STATES["control-stopped"] + (
    "await fetch('/dev/programs?state=closed&token=dev'); (await import(document.querySelector('script[type=module]').src)).toast('Faster input saved.');")
STATES["control-stopped-focus"] = STATES["control-stopped"] + _WAIT + "document.querySelector('.toast-act')?.focus({focusVisible: true});"
# The price calendar (price-calendar.md), scrolled to its cards.
STATES["settings-prices"] = SETTINGS.replace("'Appearance'", "'Models and keys'") + (
    "await new Promise((r) => setTimeout(r, 900));"
    "document.querySelector('.price-cards')?.scrollIntoView({block: 'start'});")

# doc-viewer.md: the Document module with each kind of file (dev/mock_docs.py), docked and large.
_DOC = OPEN % json.dumps("Read the sensor") + _WAIT + (
    "const D = 'C:\\\\Users\\\\you\\\\AppData\\\\Roaming\\\\cuse\\\\work\\\\';"
    "const sheets = await import('/views/sheets.js');"
    "const show = async (n) => { sheets.openPreview('20261114-133000-aa1d', D + n); await new Promise((r) => setTimeout(r, 900)); };"
    "const key = (k, o = {}) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: k, bubbles: true, cancelable: true, ...o}));"
    "const big = () => document.querySelector('.dv-top > .dv-ic:last-child')?.click();")
_DOCS = {"md": "notes.md", "c": "sensor.c", "cpp": "src\\\\filter.cpp", "txt": "log.txt", "csv": "readings.csv", "xlsx": "summary.xlsx",
         "docx": "letter.docx", "pdf": "field-notes.pdf", "png": "plot.png", "bin": "firmware.bin", "long": "data\\\\readings.py",
         "gone": "gone.txt", "blank": "empty.txt", "broken": "broken.pdf"}
for _k, _f in _DOCS.items():
    STATES[f"doc-{_k}"] = _DOC + f"await show('{_f}');"
    STATES[f"doc-{_k}-large"] = STATES[f"doc-{_k}"] + "big();"
STATES["doc-list"] = STATES["doc-md"] + "document.querySelector('.dv-files').click();"
STATES["doc-list-large"] = STATES["doc-list"] + "big();"
STATES["doc-tabs"] = _DOC + "for (const n of ['notes.md', 'src\\\\notes.md', 'summary.xlsx', 'letter.docx', 'sensor.c']) await show(n);"
STATES["doc-source"] = STATES["doc-md"] + "[...document.querySelectorAll('.dv-bar .seg')].find((b) => b.textContent.trim() === 'Source').click();"
STATES["doc-find"] = STATES["doc-c"] + (
    "key('f', {ctrlKey: true}); const q = document.querySelector('.dv-find-in'); q.value = 'calib';"
    "q.dispatchEvent(new Event('input', {bubbles: true}));")
STATES["doc-ask"] = STATES["doc-c"] + "for (let i = 0; i < 5; i++) key('ArrowDown', {shiftKey: true});"
STATES["doc-quoted"] = STATES["doc-ask"] + "await new Promise((r) => setTimeout(r, 200)); key('Enter');"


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
