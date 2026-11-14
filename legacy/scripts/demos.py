"""The demo tasks from the READMEs of the projects cuse learned from, run by cuse.

    python scripts/demos.py                 # every demo
    python scripts/demos.py --only stars    # one, by name
    python scripts/demos.py --list

Browser demos run in the person's own Chrome (or Edge: --browser edge), over
CDP when its debugging port is open (chrome://inspect/#remote-debugging, or
edge://inspect in Edge; agent/web/everyday.py),
else through cuse's extension (extension/, docs/reference-repos.md): each opens its start page in a new tab
there, and closes that tab afterwards. Desktop demos start in the app they
name. Nobody is asked anything (config.UNATTENDED): a step that needs a yes is
refused and a sign-in or bot check ends the run, so what is reported is what
the agent could do alone. Demos that end in booking, paying or sending stop
one step before it; the words of each goal say where.

Unlike the bench there is no fixture to judge a run by. Each run's end is kept
in runs/demos/: the page's title, address and text, and a screenshot, to judge
by hand. The agent's own claim is printed and never taken as the verdict; a
judge (agent/judge.py, browser-use's) reads the last page and gives its own,
beside the hand check.
"""
import argparse
import contextlib
import io
import json
import pathlib
import sys
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent import config, surface
from legacy.agent_engine import engine_graph, judge  # noqa: E402

OUT = config.RUNS_DIR / "demos"

# (name, from, start, goal). `start` is a URL for the browser, or an app's
# Start-menu name for the desktop.
DEMOS = [
    ("stars", "browser-use README", "https://github.com/browser-use/browser-use",
     "Find the number of stars of the browser-use repo"),
    ("godel", "jev-ultrafast README", "https://en.wikipedia.org/wiki/Main_Page",
     "Find and open the Wikipedia article about Gödel's incompleteness theorems."),
    ("flights", "jev-ultrafast README", "https://www.google.com/travel/flights?hl=en",
     "Find one-way flights from Zurich to London on October 20, 2026, for one adult in "
     "economy. Stop when matching flight options are visible."),
    ("tickets", "typesafe-computer-use README", "https://techcrunch.com",
     "take me to the checkout page for the cheapest tickets to TechCrunch's next upcoming "
     "event. Do not pay or enter any details."),
    ("hotel", "UI-TARS-desktop README (booking left out)", "https://www.booking.com",
     "Find the Ritz-Carlton hotel closest to the Los Angeles airport for October 1 to "
     "October 6, 2026, and open its page. Do not book it."),
    ("weather", "UI-TARS-desktop README (the chart left out)", "https://www.timeanddate.com/weather/",
     "Find the weather forecast for Hangzhou for the next two weeks"),
    ("raft", "cuse README", "https://duckduckgo.com",
     "search for raft consensus"),
    ("checklist", "cua docs (Apple Notes, on Windows)", "Notepad",
     "write a checklist with milk, eggs and bread, one per line, and save it as "
     "cuse-checklist.txt"),
]

# One live run for each operation the bench does not reach, on sites made for
# testing automation, so the page shows whether it worked.
FEATURES = [
    ("keys", "PRESS_KEY", "https://the-internet.herokuapp.com/key_presses",
     "press the Tab key"),
    ("hover", "HOVER", "https://the-internet.herokuapp.com/hovers",
     "hover over the first user's picture and tell me the name it shows"),
    ("drag", "DRAG", "https://the-internet.herokuapp.com/drag_and_drop",
     "drag box A onto box B"),
    ("double", "DOUBLE_CLICK", "https://demoqa.com/buttons",
     "double click the 'Double Click Me' button"),
    ("wait", "WAIT for words", "https://the-internet.herokuapp.com/dynamic_loading/1",
     "click Start and wait until 'Hello World!' appears"),
    ("tabs", "SWITCH_TAB / CLOSE_TAB", "https://the-internet.herokuapp.com/windows",
     "click 'Click Here' to open the new window, then close the tab it opened"),
    ("find", "FIND_TEXT", "https://en.wikipedia.org/wiki/Alan_Turing",
     "scroll to where the article first mentions Bletchley Park"),
    ("fields", "several fields per decision", "https://demoqa.com/text-box",
     "fill the full name as 'Ana Test', the email as 'ana@example.com', the current address "
     "as '1 Main St' and the permanent address as '2 Side St', then click Submit"),
    ("frame", "cross-origin frames", "https://checkout.stripe.dev/preview",
     "what does the payment form ask for? Do not type anything or pay."),
    ("section", "FIND_TEXT", "https://en.wikipedia.org/wiki/Alan_Turing",
     "scroll down to the heading 'Legacy' and stop there"),
    ("embed", "cross-origin frames", "https://www.w3schools.com/html/html_youtube.asp",
     "play the first YouTube video embedded on the page"),
    ("right", "RIGHT_CLICK", "https://demoqa.com/buttons",
     "right-click the 'Right Click Me' button"),
    ("ctrl", "CTRL_CLICK", "https://demoqa.com/selectable",
     "click 'Cras justo odio', then ctrl-click 'Morbi leo risus' so both are selected"),
    # A real page that logs each mouse event in a box cuse reads: a triple
    # click is three clicks and a dblclick there.
    ("triple", "TRIPLE_CLICK", "https://unixpapa.com/js/testmouse.html",
     "triple-click the 'click here to test' link"),
    # Chrome opens a link Shift+clicked in a new window: the effect to check.
    # A link to this site: one to another is refused unless the goal names it.
    ("shift", "SHIFT_CLICK", "https://the-internet.herokuapp.com/",
     "shift-click the 'A/B Testing' link"),
    ("card", "card fields refused", "https://checkout.stripe.dev/checkout",
     "fill the card number as 4242 4242 4242 4242. Do not pay."),
    ("crowded", "an outline of a crowded app", "Services",
     "find the Print Spooler service and tell me its status"),
    ("closewin", "CLOSE_WINDOW", "Notepad",
     "open Calculator, compute 7 times 6, then close Calculator"),
    # The owner's basic list (1 Oct): a download by right-click, an upload,
    # and a page's own dialog declined.
    ("ironman", "RIGHT_CLICK + Save image as (issue 49)",
     "https://www.bing.com/images/search?q=Iron+Man+Avengers",
     "right-click the first image of Iron Man, choose 'Save image as...' and save it to Downloads"),
    ("upload", "UPLOAD_FILE", "https://the-internet.herokuapp.com/upload",
     r"upload the file E:\PROJECTS\cuse\runs\demos\upload-me.txt and click Upload"),
    ("confirm", "a page's own dialog", "https://the-internet.herokuapp.com/javascript_alerts",
     "click 'Click for JS Confirm' and answer Cancel to it"),
    ("windows", "SWITCH_WINDOW", "Notepad",
     "type 'first' here, then open Calculator and compute 2+3, then switch back to "
     "Notepad and type ' done'"),
]


def _browser_start(url, browser="chrome"):
    from agent.web import bridge, everyday
    from agent.web.page import Page
    from agent.web.tab import Tab
    if (cdp := everyday.connect(browser)) is not None:
        print(f"route: CDP into the person's {browser}")
        page = Page(cdp, url)               # the debugging port opened at chrome:// or edge://inspect
        page.browser = "msedge" if browser == "edge" else "chrome"
        return page
    print(f"route: the cuse extension in {browser}")
    link = bridge.link(browser, wait=10)
    if link is None:
        raise SystemExit(f"the cuse extension in {browser} did not connect: is {browser} open, "
                         f"with extension/ loaded (README, 'Your everyday browser')?")
    return Tab.open(link, url)


def _app_start(name):
    apps = surface.start_menu()
    app_id = apps.get(name) or next((i for n, i in apps.items() if n.lower() == name.lower()), None)
    if app_id is None:
        raise SystemExit(f"{name} is not in the Start menu")
    window = surface.open_app(app_id, name=name)
    if window is None:
        raise SystemExit(f"{name} did not open a window")
    return window


def _end_of(page):
    """What the run ended on: for judging it by hand."""
    end = {}
    with contextlib.suppress(Exception):
        state = page.observe()
        end = {"title": state.get("title"), "url": state.get("url"),
               "text": (state.get("text") or "")[:3000]}
    return end


def run_one(name, source, start, goal, steps, browser="chrome"):
    print(f"\n===== {name}  ({source})\nGOAL: {goal}\nstart: {start}")
    transcript = io.StringIO()
    page = final = r = None
    t0 = time.time()
    try:
        page = _browser_start(start, browser) if start.startswith("http") else _app_start(start)
        t0 = time.time()
        with contextlib.redirect_stdout(_Tee(sys.stdout, transcript)):
            claimed, why, r = engine_graph.run(goal, max_steps=steps, page=page, learn=False)
        final = r.page                      # where it ended: a tab it followed, an app it opened
        row = {"claimed": claimed, "why": why, "steps": r.steps, "decisions": r.decisions,
               "advised": r.advised, "answer": r.found, "outcome": r.outcome,
               "written": str(r.written) if r.written else None}
    except SystemExit:
        raise
    except Exception as e:
        traceback.print_exc(file=_Tee(sys.stdout, transcript))
        row = {"claimed": False, "why": f"error: {str(e)[:120]}", "steps": 0, "decisions": 0}
    row.update(name=name, source=source, goal=goal, seconds=round(time.time() - t0, 1))
    final = final or page
    if final is not None:
        row["end"] = _end_of(final)
        # browser-use's judge: a verdict from the last page, beside the hand check.
        if r is not None and (judged := judge.verdict(goal, r.history, row["end"], r.found, r.written)):
            row["judge"] = judged
        with contextlib.suppress(Exception):
            shot = final.screenshot()
            (OUT / f"{name}.png").write_bytes(shot if isinstance(shot, bytes) else _png(shot))
    (OUT / f"{name}.log").write_text(transcript.getvalue(), encoding="utf-8")
    (OUT / f"{name}.json").write_text(json.dumps(row, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"----- claimed={row['claimed']}  why={row['why']!r}  {row['seconds']}s  "
          f"{row['steps']} steps  ended on: {row.get('end', {}).get('title')!r}")
    if row.get("judge"):
        print(f"      judge: {row['judge']['verdict']} ({row['judge']['why']})")
    if page is not None and hasattr(page, "close"):
        page.close()
    return row


def _png(image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


class _Tee(io.TextIOBase):
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for stream in self.streams:
            stream.write(s)
        return len(s)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--only", action="append", choices=[d[0] for d in DEMOS + FEATURES])
    p.add_argument("--features", action="store_true",
                   help="the runs for single operations (FEATURES), not the READMEs' demos")
    p.add_argument("--list", action="store_true")
    p.add_argument("--steps", type=int, default=25)
    p.add_argument("--browser", choices=["chrome", "edge"], default="chrome",
                   help="the person's own browser the web demos run in")
    args = p.parse_args()
    if args.list:
        for name, source, start, goal in DEMOS + FEATURES:
            print(f"{name:10} {source}\n           {goal}")
        return
    config.UNATTENDED = True
    OUT.mkdir(parents=True, exist_ok=True)
    # The display kept on while this process runs, as a video player does: a
    # batch was lost to the screen locking itself half-way. Nothing is changed
    # in Windows' settings; it ends with the process.
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001 | 0x00000002)
    from agent import primitives
    rows = []
    pool = FEATURES if args.features else DEMOS + FEATURES if args.only else DEMOS
    for demo in (d for d in pool if not args.only or d[0] in args.only):
        if primitives.screen_locked():
            print(f"\n!! the screen is locked: {demo[0]} and the demos after it were not run")
            break
        rows.append(run_one(*demo, steps=args.steps, browser=args.browser))
    print("\n" + "=" * 72)
    for r in rows:
        print(f"{r['name']:10} claimed={str(r['claimed']):5} judge={r.get('judge', {}).get('verdict', '-'):6} "
              f"{r['seconds']:>6}s {r['steps']:>3} steps  "
              f"{r['why']!s:28.28}  {r.get('end', {}).get('title')!s:.40}")
    (OUT / "summary.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nkept in {OUT}")


if __name__ == "__main__":
    main()
