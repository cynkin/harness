"""A stand-alone mock of the desktop app's API and event stream, for developing the UI.

    .venv/Scripts/python.exe cuse/app/ui/dev/mock_server.py [--port 8770] [--first-run]

Serves the files in cuse/app/ui/ and answers the API in docs/designs/app.md with canned data:
a finished run, a long run (600 steps), a running one that replays a real session log (or a
made-up one), one waiting on an approval, one waiting on a question, a failed one and a few
more. Open http://127.0.0.1:8770/?token=dev. Standard library only; nothing is persisted.

Mock-only: POST /dev/first-run {"on": true|false} forgets or restores the keys, so the
first-run sheet can be seen without restarting.
"""
import argparse
import itertools
import json
import mimetypes
import queue
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

UI = Path(__file__).resolve().parents[1]
REPO = UI.parents[2]
if str(REPO) not in sys.path:        # the research pane's mock uses the real digest (cuse.app.research)
    sys.path.insert(0, str(REPO))
import mock_research  # noqa: E402  (beside this file)
import tempfile  # noqa: E402
from cuse import schedule as SCHED  # noqa: E402  (the real schedule file, never a system task)
SCHED_ROOT = Path(tempfile.mkdtemp(prefix="cuse-mock-schedules-"))
SCHED_EMPTY = [False]       # /dev/schedules?empty=1: the empty Scheduled place, for screenshots
MOD = sys.modules[__name__]
TOKEN = "dev"
WORKDIR = r"C:\Users\you\AppData\Roaming\cuse\work"
SIGN_INS = [{"id": "0000000a", "origin": "https://example.com", "user": "me@example.com", "has_code": True, "subdomains": False, "added": "2026-11-19"}]
MOCK_TASKS = [
    {"id": 1, "title": "Collect prices from the three shops", "agent": "researcher", "state": "running", "budget": 40, "spent": 12,
     "claims": ["prices.csv"], "result": "", "steps": 9, "session": "child-1"},
    {"id": 4, "title": "Download the rate sheet", "agent": "helper", "state": "waiting", "budget": 10, "spent": 2,
     "claims": [], "result": "", "steps": 2, "session": "child-4"},
    {"id": 2, "title": "Draft the summary table", "agent": "writer", "state": "done", "budget": 20, "spent": 8,
     "claims": ["summary.md"], "result": "Wrote summary.md\nThree rows, cheapest first.", "steps": 6, "session": "child-2"},
    {"id": 3, "title": "Check the currency rates", "agent": "helper", "state": "done", "budget": 10, "spent": 3,
     "claims": [], "result": "Rates from the bank's page, 20 Nov.", "steps": 3, "session": "child-3"},
]
HANDOVER = {"paused": False}
PROCS = [
    {"pid": 18244, "command": "python -m http.server 8000", "kind": "shell", "started": time.time() - 300, "state": "running", "session": "20261114-172000-aa00"},
    {"pid": 20112, "command": "npm run dev", "kind": "shell", "started": time.time() - 90, "state": "running", "session": "20261114-172000-aa00"},
    {"pid": 9020, "command": "notepad.exe report.txt", "kind": "app", "started": time.time() - 3600, "state": "ended", "session": "20261114-172000-aa00"}]
SHIPPED = [{"name": "page-tools", "version": "0.1.0", "description": "Turn a page into markdown; list its links.", "installed": False},
           {"name": "form-helpers", "version": "0.1.0", "description": "Find a form's fields and fill them.", "installed": False}]
WORKSPACES = [{"name": "Work", "folder": "C:\\Users\\you\\AppData\\Roaming\\cuse\\work"},
              {"name": "Website", "folder": "C:\\Users\\you\\Projects\\site"}]
LOCK = threading.RLock()
CLIENTS = []                # one queue per open event stream
REQ_IDS = itertools.count(1)

# ----------------------------------------------------------------------------- canned config

STATE = {
    "version": "0.9.0-dev",
    "home": r"C:\Users\you\AppData\Roaming\cuse",
    "workdir": WORKDIR,
    "config": {
        "mode": "ask",
        "toolsets": ["core", "browser", "app", "shell", "files", "web", "system", "agents", "memory"],
        "limits": {"steps": 60, "seconds": 900, "tokens": 2000000, "result_chars": 6000,
                   "context_tokens": 60000, "approval_seconds": 300, "cost": 0.5, "limit_by": "cost"},
        "browser": {"visible": False},
        "memory": True,
        "models": {"driver": ["deepseek:deepseek-flash"], "strong": ["deepseek:deepseek-v4-pro"],
                   "helper": ["deepseek:deepseek-flash", "ollama:qwen3:14b"],
                   "checker": ["deepseek:deepseek-flash"], "vision": []},
    },
    "providers": [
        {"name": "deepseek", "kind": "openai", "url": "https://api.deepseek.com", "has_key": True, "needs_key": True},
        {"name": "openai", "kind": "openai", "url": "https://api.openai.com/v1", "has_key": False, "needs_key": True},
        {"name": "anthropic", "kind": "anthropic", "url": "https://api.anthropic.com", "has_key": False, "needs_key": True},
        {"name": "ollama", "kind": "ollama", "url": "http://127.0.0.1:11434", "has_key": False, "needs_key": False},
    ],
}
SAVED_KEYS = {"deepseek"}
EFFORT = {"driver": "medium", "strong": None, "checker": None, "helper": None}
# The workspace layout (app-v4.md, section 6: the settings key ui.layout). Kept in a file under
# work/ as the real server keeps it in cuse.toml, so it survives a restart of the mock too.
UI_FILE = REPO / "work" / "mock-ui-layout.json"


def ui_settings() -> dict:
    try:
        return {"layout": json.loads(UI_FILE.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return {"layout": None}


def save_ui(ui) -> None:
    if not isinstance(ui, dict) or "layout" not in ui:
        return
    if ui["layout"] is None:
        UI_FILE.unlink(missing_ok=True)
    elif isinstance(ui["layout"], dict):
        UI_FILE.parent.mkdir(parents=True, exist_ok=True)
        UI_FILE.write_text(json.dumps(ui["layout"]), encoding="utf-8")


MEMORY = {"content": "# Memory\n\n- The person's name is Sam; he/him.\n- Reports go to Documents\\Reports as .txt.\n"
                     "- Prefer the hidden browser unless a site needs a login.\n"}
SKILLS = {
    "weekly-report": {"description": "Collect the week's files from Downloads into a dated folder and list them.",
                      "body": "1. List Downloads for files changed in the last 7 days.\n2. Make a folder named for the week.\n3. Move them in and write index.txt."},
    "price-check": {"description": "Compare a product's price on three shops and write the cheapest.",
                    "body": "Open each shop's search, read the first result's price, write a table."},
    "tidy-desktop": {"description": "Sort desktop files into folders by type.", "body": "Images, documents, archives, other."},
}
PROPOSED = {
    "semicolon-csv": {"description": "Sum a column of a CSV whose header is not on line 1 (<b>markup shown as text</b>).",
                      "from_session": "20261114-171005-aa01", "proposed": "2026-11-14",
                      "body": "## When to use\nA data file that does not parse at first.\n## Procedure\n1. Read the first 5 lines.\n"
                              "2. Find the header row and the separator.\n## Pitfalls\nA ; separator.\n## Verification\nRecount one row."},
}
POLICY = {"deny": ["shell: format *", "shell: Remove-Item -Recurse C:\\*", "site: *.bank.*"],
          "ask": ["shell: * -Force", "app: whatsapp", "app: settings", "download: *"],
          "allow": ["site: books.toscrape.com", "shell: Get-ChildItem *", "files: ~/Documents/**"]}

# ----------------------------------------------------------------------------- canned sessions

SESSIONS = {}               # id -> dict(meta..., events, pending, changes)


def _ev(s, type_, **kw):
    e = {"seq": len(s["events"]), "t": round(s["clock"], 3), "type": type_, **kw}
    s["events"].append(e)
    return e


def _assistant(s, text, model="deepseek:deepseek-flash", secs=1.4):
    s["clock"] += secs
    prompt = random.randint(3000, 9000)
    _ev(s, "assistant", message={"role": "assistant", "content": text}, model=model, seconds=secs,
        usage={"prompt": prompt, "cached": int(prompt * random.uniform(0.6, 0.95)),
               "completion": random.randint(60, 400), "reasoning": random.randint(0, 200)})


def _tool(s, name, args, content, ok=True, changed=None, secs=0.0, data=None):
    s["clock"] += secs + 0.05
    _ev(s, "tool", call_id=f"call_{len(s['events'])}", name=name, args=args, content=content, ok=ok,
        changed=changed, seconds=secs, data=data or {})


def _plan(s, steps):
    marks = {"done": "[x]", "in_progress": "[>]", "pending": "[ ]"}
    _tool(s, "update_plan", {"steps": [{"text": t, "status": st} for t, st in steps]},
          "Plan saved:\n" + "\n".join(f"{marks[st]} {t}" for t, st in steps))


def new_session(sid, goal, started, status="done", **meta):
    s = {"id": sid, "goal": goal, "status": status, "started": started, "ended": None, "steps": 0,
         "seconds": 0, "cost": 0.0, "verified": None, "events": [], "pending": [], "changes": [],
         "clock": started, "mode": meta.get("mode", "ask"), "workdir": meta.get("workdir", WORKDIR),
         "toolsets": meta.get("toolsets", STATE["config"]["toolsets"]), "model": "deepseek:deepseek-flash"}
    _ev(s, "start", goal=goal)
    _ev(s, "system", content="You are an agent that completes a person's goal on their Windows PC by calling tools. "
                             "You work on your own until the goal is done.\n\n(1,840 more characters)")
    _ev(s, "user", content=f"Goal: {goal}", turn=1)
    SESSIONS[sid] = s
    return s


def finish(s, status, answer, verified="yes", cost=0.0041):
    if status == "done":
        _ev(s, "verify", ok=verified == "yes", reason="the checker agrees the goal is met" if verified == "yes"
            else "the checker does not find the goal met by this answer and evidence")
        _tool(s, "finish", {"status": "done", "answer": answer}, "Finished.")
    s["clock"] += 0.2
    steps = sum(1 for e in s["events"] if e["type"] == "assistant")
    secs = round(s["clock"] - s["started"], 1)
    _ev(s, "end", status=status, answer=answer, steps=steps, seconds=secs, verified=verified,
        usage={"prompt": 48210, "cached": 40100, "completion": 2630, "reasoning": 610, "cache_hit": 0.83,
               "calls": steps, "cost": cost})
    s.update(status=status, ended=s["clock"], steps=steps, seconds=secs, cost=cost,
             verified=verified if status == "done" else None)


BOOK_PAGE = ('<data>\nURL https://books.toscrape.com/catalogue/category/books/travel_2/index.html | TITLE Travel | '
             'Books to Scrape - Sandbox | more below\n[1] link "Books to Scrape"\n[2] link "Home"\n[3] link "Books"\n'
             '[4] link "Travel"\n[5] link "It\'s Only the Himalayas" (row: £45.17 · In stock)\n'
             '[6] link "Full Moon over Noah’s Ark" (row: £49.43 · In stock)\n'
             '[7] link "See America: A Celebration of Our National Parks" (row: £48.87 · In stock)\n'
             '[8] link "<script>alert(1)</script> Vagabonding" (row: £36.94 · In stock)\n</data>')


def build_done(sid, started):
    s = new_session(sid, "Find the cheapest and the most expensive travel book on books.toscrape.com and "
                         "write both titles with prices to travel.txt in my working folder.", started)
    _assistant(s, "I'll plan first, then open the Travel category.")
    _plan(s, [("Open books.toscrape.com and go to Travel", "in_progress"),
              ("Collect every Travel title and price", "pending"),
              ("Find the cheapest and the most expensive", "pending"), ("Write travel.txt", "pending")])
    _tool(s, "browser_open", {"url": "https://books.toscrape.com/"},
          '<data>\nURL https://books.toscrape.com/ | TITLE All products | Books to Scrape - Sandbox\n[1] link "Home"\n[2] link "Travel"\n</data>', secs=1.82)
    _assistant(s, "The home page lists the categories. Opening Travel.")
    _tool(s, "browser_click", {"id": 2}, '<data>\nclicked [2] link "Travel": it took effect.\n\n' + BOOK_PAGE[7:], changed=True, secs=0.94)
    _ev(s, "reminder", kinds=["plan"], content="[harness] Your plan as it stands. Update it if it no longer fits:\n"
                                               "[>] Open books.toscrape.com and go to Travel\n[ ] Collect every Travel title and price")
    _plan(s, [("Open books.toscrape.com and go to Travel", "done"), ("Collect every Travel title and price", "in_progress"),
              ("Find the cheapest and the most expensive", "pending"), ("Write travel.txt", "pending")])
    _tool(s, "browser_read", {"mode": "text"}, "<data>\nTEXT\nTravel\n11 results.\nIt's Only the Himalayas £45.17\n"
                                              "Full Moon over Noah’s Ark £49.43\n…\n</data>", secs=0.31)
    _tool(s, "browser_scroll", {"direction": "down", "id": 0}, "<data>\nscrolled the page down: nothing on the page changed.\nThis is the bottom of the page.\n</data>", changed=False, secs=0.17)
    _assistant(s, "All 11 books are on one page. Fetching it as text to read the prices exactly.")
    _tool(s, "web_fetch", {"url": "https://books.toscrape.com/catalogue/category/books/travel_2/index.html", "offset": 0},
          "<data>\nPAGE: Travel | Books to Scrape\n" + "\n".join(f"Book {i} £{20 + i * 3.17:.2f}" for i in range(11)) + "\n</data>", secs=0.62)
    _tool(s, "note", {"text": "Travel: 11 books. Cheapest The Road to Little Dribbling £23.21; dearest A Year in Provence £56.88."}, "Noted (1 notes kept).")
    _tool(s, "browser_find", {"text": "A Year in Provence"}, "<data>\nfound \"A Year in Provence\" at [76]\n</data>", secs=0.12)
    _tool(s, "browser_click", {"id": 76}, '<data>\nclicked [76] link "A Year in Provence (Provence #1)": it took effect.\n</data>', changed=True, secs=1.1)
    _tool(s, "browser_key", {"keys": "End"}, "<data>\npressed end: nothing on the page changed.\n</data>", changed=False, secs=0.8)
    _plan(s, [("Open books.toscrape.com and go to Travel", "done"), ("Collect every Travel title and price", "done"),
              ("Find the cheapest and the most expensive", "done"), ("Write travel.txt", "in_progress")])
    _assistant(s, "Writing the two books to travel.txt.")
    _tool(s, "list_dir", {"path": WORKDIR}, "<data>\nnotes.md\nreports\\\n</data>")
    _tool(s, "write_file", {"path": WORKDIR + r"\travel.txt", "content": "Cheapest: The Road to Little Dribbling - £23.21\nMost expensive: A Year in Provence - £56.88\n"},
          "Wrote 96 characters to travel.txt.", changed=True, secs=0.01,
          data={"path": WORKDIR + r"\travel.txt", "replaced": False})     # a new file: no backup, so no change record
    _tool(s, "read_file", {"path": WORKDIR + r"\travel.txt"}, "Cheapest: The Road to Little Dribbling - £23.21\nMost expensive: A Year in Provence - £56.88")
    _tool(s, "shell_run", {"command": "Get-Content travel.txt | Measure-Object -Line", "shell": "powershell", "timeout": 60},
          "<data>\nexit 0\nLines\n-----\n    2\n</data>", secs=1.21)
    _tool(s, "find_files", {"path": WORKDIR, "pattern": "*.txt"}, "travel.txt")
    _tool(s, "search_text", {"path": WORKDIR, "pattern": "Provence"}, "travel.txt:2: Most expensive: A Year in Provence - £56.88")
    _ev(s, "change", n=1, tool="edit_file", paths=[WORKDIR + r"\travel.txt"])
    _tool(s, "edit_file", {"path": WORKDIR + r"\travel.txt", "old": "Cheapest: The Road to Little Dribbling - £23.21",
                           "new": "Cheapest: The Road to Little Dribbling: £23.21 (Bill Bryson)"}, "Edited travel.txt.", changed=True,
          data={"path": WORKDIR + r"\travel.txt"})
    _ev(s, "change", n=2, tool="edit_file", paths=[WORKDIR + r"\notes.md"])
    _tool(s, "edit_file", {"path": WORKDIR + r"\notes.md", "old": "## Books\n", "new": "## Books\n- Travel: cheapest and dearest in travel.txt\n"},
          "Edited notes.md.", changed=True, data={"path": WORKDIR + r"\notes.md"})
    _tool(s, "delegate", {"task": "Check the two prices on the product pages and report any difference.", "toolsets": ["browser"], "model": "helper"},
          "Both prices match the product pages.", secs=6.4)
    _tool(s, "skill_view", {"name": "price-check"}, "Open each shop's search, read the first result's price, write a table.")
    _ev(s, "compaction", stage=1, stubs={"7": "[browser_open result of 495 characters, shortened to save room]"})
    _plan(s, [("Open books.toscrape.com and go to Travel", "done"), ("Collect every Travel title and price", "done"),
              ("Find the cheapest and the most expensive", "done"), ("Write travel.txt", "done")])
    s["changes"] = [{"n": 1, "tool": "edit_file", "paths": [WORKDIR + r"\travel.txt"], "when": started + 41},
                    {"n": 2, "tool": "edit_file", "paths": [WORKDIR + r"\notes.md"], "when": started + 43}]
    finish(s, "done", "Travel has 11 books. The cheapest is \"The Road to Little Dribbling\" at £23.21 and the most expensive is "
                      "\"A Year in Provence (Provence #1)\" at £56.88. Both are in travel.txt in your working folder.")
    return s


def build_long(sid, started, n=600):
    s = new_session(sid, "Go through every page of quotes.toscrape.com and count the quotes per author; write the top ten to authors.csv.", started)
    _plan(s, [("Read each page of quotes", "in_progress"), ("Count per author", "pending"), ("Write authors.csv", "pending")])
    for i in range(n):
        if i % 6 == 0:
            _assistant(s, f"Page {i // 6 + 1} read; moving to the next one.")
        kind = i % 4
        if kind == 0:
            _tool(s, "web_fetch", {"url": f"https://quotes.toscrape.com/page/{i // 4 + 1}/", "offset": 0}, f"<data>\nPAGE {i // 4 + 1}\n“A quote” by Someone\n</data>", secs=0.4)
        elif kind == 1:
            _tool(s, "note", {"text": f"Page {i // 4 + 1}: Einstein 3, Rowling 2, Twain 1."}, "Noted.")
        elif kind == 2:
            _tool(s, "browser_click", {"id": 12}, '<data>\nclicked [12] link "Next →": it took effect.\n</data>', changed=True, secs=0.7)
        else:
            _tool(s, "browser_read", {"mode": "text"}, "<data>\nTEXT\n…\n</data>", ok=(i % 37 != 3), secs=0.2)
    # A Markdown answer: bold, a list, a table, code, a link and a path the task wrote (docs/designs/app-v3.md).
    _ev(s, "change", paths=["C:\\Users\\you\\AppData\\Roaming\\cuse\\work\\authors.csv"])
    finish(s, "done", "**`authors.csv`** holds the top ten authors. *Albert Einstein* leads with **10** quotes.\n\n"
           "## Top three\n\n| Author | Quotes |\n|---|---:|\n| Albert Einstein | 10 |\n| J.K. Rowling | 9 |\n| Marilyn Monroe | 7 |\n\n"
           "What I did:\n\n1. Read all **10 pages** from https://quotes.toscrape.com\n2. Counted quotes per author\n   - ties keep page order\n"
           "3. Wrote the file with `utf-8` encoding\n\n> Two pages loaded slowly; both were read in full.\n\n"
           "```powershell\nGet-Content authors.csv | Select-Object -First 3\n```", cost=0.0612)
    return s


def build_failed(sid, started):
    s = new_session(sid, "Fix the failing test in stats.py and run the tests until they pass.", started)
    _plan(s, [("Run the tests", "in_progress"), ("Fix median()", "pending")])
    _tool(s, "shell_run", {"command": "python test_stats.py", "shell": "powershell"},
          "<data>\nexit 1\nTraceback (most recent call last):\n  File \"test_stats.py\", line 5, in <module>\n    assert median([4, 1, 3, 2]) == 2.5\nAssertionError\n</data>", ok=False, secs=1.04)
    _assistant(s, "median() does not sort first. Reading it.")
    _tool(s, "read_file", {"path": "stats.py"}, "def median(xs):\n    m = len(xs) // 2\n    return xs[m]\n")
    s["clock"] += 30
    _ev(s, "retry", attempt=1, reason="the model provider answered 503 Service Unavailable", seconds=4)
    _ev(s, "retry", attempt=2, reason="the model provider answered 503 Service Unavailable", seconds=8)
    s["clock"] += 0.2
    _ev(s, "end", status="error", answer="", error=("ProviderError: 503 Service Unavailable from api.deepseek.com\n"
               "  after 3 tries (waited 4 s, then 8 s); last at 14:31:07\n"
               "Traceback (most recent call last):\n"
               "  File \"cuse/loop.py\", line 218, in step\n    reply = llm.complete(messages, tools)\n"
               "  File \"cuse/llm.py\", line 412, in complete\n    raise ProviderError(response.status_code, response.reason)\n"
               "  File \"cuse/llm.py\", line 377, in _retry\n    time.sleep(delay)\n"
               "cuse.llm.ProviderError: 503 Service Unavailable (request id req_9f2c1e)"),
        steps=2, seconds=round(s["clock"] - started, 1), verified=None, usage={"prompt": 9100, "completion": 320, "cost": 0.0009})
    s.update(status="error", ended=s["clock"], steps=2, seconds=round(s["clock"] - started, 1), cost=0.0009)
    return s


def build_waiting_approval(sid, started):
    s = new_session(sid, "Download the latest Python installer for Windows to my Downloads folder.", started, status="waiting")
    _plan(s, [("Find the latest version on python.org", "done"), ("Download the installer", "in_progress")])
    _tool(s, "web_fetch", {"url": "https://www.python.org/downloads/windows/"}, "<data>\nLatest Python 3 Release - Python 3.14.1\n</data>", secs=0.8)
    _assistant(s, "The latest release is 3.14.1. Downloading the 64-bit installer.")
    args = {"command": "Invoke-WebRequest https://www.python.org/ftp/python/3.14.1/python-3.14.1-amd64.exe -OutFile $HOME\\Downloads\\python-3.14.1-amd64.exe", "shell": "powershell"}
    _ev(s, "approval", tool="shell_run", kind="download", verdict="ask", reason="it downloads from the web", confidence=0.97)
    s["pending"] = [{"id": f"r{next(REQ_IDS)}", "kind": "approval", "decision": "download", "tool": "shell_run", "args": args,
                     "why": "It downloads a file from the web, and your mode asks before downloads.",
                     "what": "Download python-3.14.1-amd64.exe (27 MB) from python.org into Downloads"}]
    s["after_answer"] = ("shell_run", args, "<data>\nexit 0\n</data>")
    s.update(steps=3, seconds=round(s["clock"] - started, 1), cost=0.0011)
    return s


def build_waiting_question(sid, started):
    s = new_session(sid, "Book the Saturday rowing session on the Riverside club site.", started, status="waiting")
    _plan(s, [("Open the club's booking page", "done"), ("Sign in", "in_progress"), ("Book Saturday", "pending")])
    _tool(s, "browser_open", {"url": "https://riverside-rowing.example/members"}, "<data>\nURL https://riverside-rowing.example/members | TITLE Members sign in\n[1] fill \"Username\"\n[2] fill \"Password\"\n</data>", secs=2.1)
    _tool(s, "browser_fill", {"id": 1, "text": "sam.r", "submit": False}, "<data>\nfilled [1] fill \"Username\": it took effect.\n</data>", changed=True, secs=0.5)
    _ev(s, "approval", tool="browser_fill", kind="hard_deny", verdict="deny", reason="a password is never typed; ask the person to type it")
    _assistant(s, "I can't type passwords. Asking you to sign in.")
    s["pending"] = [{"id": f"r{next(REQ_IDS)}", "kind": "question",
                     "question": "The booking page needs your members sign-in. Please type your password into the Password box in the browser window and press Sign in, then tell me here when you're done."}]
    s["after_answer"] = ("browser_read", {"mode": "text"}, "<data>\nTEXT\nWelcome back, Sam\n</data>")
    s.update(steps=3, seconds=round(s["clock"] - started, 1), cost=0.0008)
    return s


def build_short(sid, started, goal, status, answer):
    s = new_session(sid, goal, started)
    _plan(s, [("Look", "in_progress")])
    _tool(s, "list_dir", {"path": WORKDIR}, "a.txt\nb.txt", secs=0.01)
    _assistant(s, "Looking at the folder.")
    _tool(s, "shell_run", {"command": "Get-ChildItem -Recurse | Measure-Object", "shell": "powershell"}, "<data>\nexit 0\nCount : 214\n</data>", secs=1.3)
    finish(s, status, answer, verified="no" if status == "gave_up" else "yes", cost=0.0021)
    return s


def build_conversation(sid, started):
    """One session of three turns: the goal, then two follow-ups (one with an effort), each with its own end."""
    s = new_session(sid, "Make a one-page summary of the notes in my working folder.", started)
    _assistant(s, "Reading the notes first.")
    _tool(s, "list_dir", {"path": WORKDIR}, "notes.md\nreports\\", secs=0.01)
    _tool(s, "read_file", {"path": WORKDIR + r"\notes.md"}, "# Notes\n- ship the report\n- call Sam", secs=0.02)
    _assistant(s, "Writing the summary.")
    _tool(s, "write_file", {"path": WORKDIR + r"\summary.md", "content": "Ship the report; call Sam."}, "Wrote 26 characters.", changed=True)
    finish(s, "done", "summary.md is in your working folder.", cost=0.0019)
    s["events"][-1]["usage"].update(prompt=14200, cached=9800, completion=900, reasoning=120, cache_hit=0.69)
    for turn, request, effort, answer in ((2, "Make it shorter: three bullet points.", None, "summary.md now has three bullets."),
                                          (3, "Now translate it to French.", "high", "summary-fr.md is written.")):
        s["clock"] += 600
        _ev(s, "user", content=f"[harness] The person has a further request for this task:\n\n{request}", request=request,
            from_person=True, follow_up=True, turn=turn, effort=effort)
        _assistant(s, "On it.")
        _tool(s, "write_file", {"path": WORKDIR + r"\summary.md", "content": request}, "Wrote it.", changed=True)
        finish(s, "done", answer, cost=0.0012 * turn)
        s["events"][-1]["usage"].update(prompt=9000 * turn, cached=int(9000 * turn * 0.92), cache_hit=0.92,
                                        reasoning=900 if effort == "high" else 60)
    s["cost"] = round(sum(e["usage"]["cost"] for e in s["events"] if e["type"] == "end"), 5)
    return s


def real_log():
    """The longest real session log in runs/sessions with browser steps, or None."""
    best = None
    for f in (REPO / "runs" / "sessions").glob("*/events.jsonl"):
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        if '"browser_' in text and (best is None or len(text) > best[0]):
            best = (len(text), text)
    if not best:
        return None
    events = []
    for line in best[1].splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events if events and events[0].get("type") == "start" else None


# The scripted command of synthetic runs, streamed a line a second. One line has colour; one carries an
# OSC 52 (set clipboard) sequence: the mock skips the server's stripping, so the page's own must hold.
SHELL_LINES = ["step 1: reading inputs", "\x1b[32mok\x1b[0m  step 2: parsing", "step 3: \x1b]52;c;aGk=\x07copied nothing",
               "step 4: building", "step 5: finished"]
RUNNING_CALLS = {}          # call id -> threading.Event, set when the person presses Stop command


def stream_shell(s, e):
    """Send the shell messages of one command, then return the tool event to log (changed if it was stopped)."""
    call = e["call_id"]
    stop = RUNNING_CALLS[call] = threading.Event()
    sid, t0 = s["id"], time.time()
    broadcast({"type": "shell", "session": sid, "call": call, "command": e["args"]["command"], "background": False, "text": "", "done": False})
    for line in SHELL_LINES:
        if stop.wait(1.0) or s.get("stopped"):
            break
        broadcast({"type": "shell", "session": sid, "call": call, "text": line + "\n", "done": False})
    stopped = stop.is_set()
    RUNNING_CALLS.pop(call, None)
    secs = round(time.time() - t0, 1)
    broadcast({"type": "shell", "session": sid, "call": call, "text": "", "done": True, "code": None if stopped else 0,
               "seconds": secs, "stopped": stopped})
    if stopped:
        return {**e, "content": f"stopped by the person after {secs} s", "ok": False, "data": {"seconds": secs}}
    return {**e, "data": {"exit": 0, "seconds": secs}}


def synthetic_script(goal):
    tmp = {"events": [], "clock": time.time()}
    tmp["events"].append({"seq": 0, "t": 0, "type": "start", "goal": goal})
    tmp["events"].append({"seq": 1, "t": 0, "type": "user", "content": f"Goal: {goal}", "turn": 1})
    _assistant(tmp, "Planning first.")
    _plan(tmp, [("Look at the working folder", "in_progress"), ("Do the work", "pending"), ("Check it", "pending")])
    _tool(tmp, "list_dir", {"path": WORKDIR}, "notes.md\nreports\\", secs=0.01)
    _assistant(tmp, "Reading the notes before acting.")
    _tool(tmp, "read_file", {"path": WORKDIR + r"\notes.md"}, "# Notes\n- nothing urgent")
    _plan(tmp, [("Look at the working folder", "done"), ("Do the work", "in_progress"), ("Check it", "pending")])
    _tool(tmp, "web_search", {"query": goal[:60]}, "1. Example result\n2. Another result", secs=1.2)
    _tool(tmp, "browser_open", {"url": "https://example.com/"}, "<data>\nURL https://example.com/ | TITLE Example Domain\n</data>", secs=1.5)
    _tool(tmp, "write_file", {"path": WORKDIR + r"\result.txt", "content": "Done."}, "Wrote 5 characters.", changed=True)
    _plan(tmp, [("Look at the working folder", "done"), ("Do the work", "done"), ("Check it", "in_progress")])
    _tool(tmp, "shell_run", {"command": "python build.py"}, "<data>\nexit 0\n" + "".join(l + "\n" for l in SHELL_LINES) + "</data>", secs=5.0)
    _ev(tmp, "verify", ok=True, reason="the checker agrees the goal is met")
    _tool(tmp, "finish", {"status": "done", "answer": "Done: result.txt is in your working folder."}, "Finished.")
    _ev(tmp, "end", status="done", answer="Done: result.txt is in your working folder.", steps=4, seconds=12.0,
        verified="yes", usage={"prompt": 12000, "cached": 9800, "completion": 800, "reasoning": 240,
                               "cache_hit": 0.82, "calls": 4, "cost": 0.0016})
    return tmp["events"]


# ----------------------------------------------------------------------------- live behaviour

def broadcast(msg):
    data = json.dumps(msg, ensure_ascii=False)
    with LOCK:
        for q in list(CLIENTS):
            q.put(data)


def append(s, event):
    with LOCK:
        event = {k: v for k, v in event.items() if k not in ("seq", "t")}
        e = {"seq": len(s["events"]), "t": round(time.time(), 3), **event}
        s["events"].append(e)
        if e["type"] == "assistant":
            s["steps"] += 1
        if e["type"] == "change":
            s["changes"].append({"n": e["n"], "tool": e["tool"], "paths": e["paths"], "when": e["t"]})
        s["seconds"] = round(time.time() - s["started"], 1)
        s["cost"] = round(s["cost"] + (0.0003 if e["type"] == "assistant" else 0), 5)
    broadcast({"type": "event", "session": s["id"], "event": e})
    return e


def set_status(s, status):
    s["status"] = status
    if status not in ("running", "waiting"):
        s["ended"] = time.time()
    broadcast({"type": "status", "session": s["id"], "status": status})


def replay(s, script, pace=1.0):
    """Feed `script`'s events (after start) into `s` over time, as a run would write them."""
    def go():
        for e in script:
            if e["type"] in ("start", "system"):
                continue
            while s.get("paused"):
                if s.get("stopped"):
                    return
                time.sleep(0.2)
            if s.get("stopped"):
                return
            time.sleep(min(2.5, max(0.35, (e.get("seconds") or 0.6))) * pace)
            if e["type"] == "approval" and e.get("verdict") == "ask" and "answer" not in e:
                continue
            if e["type"] == "end":
                append(s, e)
                s["verified"] = e.get("verified")
                set_status(s, e.get("status", "done"))
                return
            if e["type"] == "tool" and e.get("name") == "shell_run" and e.get("call_id"):
                e = stream_shell(s, e)
            append(s, e)
        set_status(s, "done")
    threading.Thread(target=go, daemon=True).start()


def answer_request(rid, body):
    for s in SESSIONS.values():
        for r in s["pending"]:
            if r["id"] == rid:
                s["pending"].remove(r)
                broadcast({"type": "settled", "session": s["id"], "id": rid})
                if r["kind"] == "approval":
                    ans = body.get("answer", "no")
                    append(s, {"type": "approval", "tool": r["tool"], "kind": "download", "verdict": "ask",
                               "reason": r["why"], "answer": ans, "saved": "always" if ans == "always" else "", "note": ""})
                else:
                    append(s, {"type": "user", "content": body.get("text", "")})
                set_status(s, "running")

                def after(s=s, r=r, body=body):
                    time.sleep(1.0)
                    name, args, content = s.get("after_answer", ("note", {"text": "ok"}, "Noted."))
                    if r["kind"] == "approval" and body.get("answer") == "no":
                        append(s, {"type": "tool", "name": name, "args": args, "content": "The person said no.", "ok": False,
                                   "changed": None, "seconds": 0.0})
                    else:
                        append(s, {"type": "tool", "name": name, "args": args, "content": content, "ok": True,
                                   "changed": True, "seconds": 2.4})
                    time.sleep(1.2)
                    append(s, {"type": "assistant", "message": {"role": "assistant", "content": "That worked. Wrapping up."},
                               "model": "deepseek:deepseek-flash", "seconds": 1.1})
                    time.sleep(1.0)
                    append(s, {"type": "end", "status": "done", "answer": "Done.", "steps": s["steps"],
                               "seconds": round(time.time() - s["started"], 1), "verified": "yes",
                               "usage": {"prompt": 15000, "completion": 900, "cost": s["cost"]}})
                    s["verified"] = "yes"
                    set_status(s, "done")
                threading.Thread(target=after, daemon=True).start()
                return True
    return False


def context_reply(s):
    """GET /api/sessions/<id>/context as cuse/app/server.py will serve it (docs/designs/conversation.md)."""
    dropped = s.get("dropped", set())
    results = [(e["seq"], e.get("name", ""), 0 if e["seq"] in dropped else max(40, len(str(e.get("content", ""))) // 3))
               for e in s["events"] if e["type"] == "tool" and e.get("name") != "finish"]
    n_asst = sum(1 for e in s["events"] if e["type"] == "assistant")
    by_kind = {"system": 1800, "tools": 2400, "person": 150 * max(1, sum(1 for e in s["events"] if e["type"] == "user")),
               "reminders": 60 * sum(1 for e in s["events"] if e["type"] == "reminder"), "assistant": 120 * n_asst,
               "tool_results": sum(t for _, _, t in results), "summaries": 400 * s.get("compactions", 0)}
    ends = [e["usage"] for e in s["events"] if e["type"] == "end" and e.get("usage")]
    last = next((e["usage"] for e in reversed(s["events"]) if e["type"] == "assistant" and e.get("usage")), None)
    p_all = sum(u.get("prompt", 0) for u in ends) or None
    comp = s.get("compactions", 0)
    return {"limit": 128000, "used": sum(by_kind.values()), "by_kind": by_kind,
            "prompt_last_call": last["prompt"] if last else None,
            "cached_last_call": round(last["cached"] / last["prompt"], 3) if last and last.get("prompt") else None,
            "cache_hit_turn": ends[-1].get("cache_hit") if ends else None,
            "cache_hit_session": round(sum(u.get("cached", 0) for u in ends) / p_all, 3) if p_all else None,
            "compactions": {"count": comp, "saved": s.get("saved", 0)},
            "largest": [{"seq": q, "step": i + 1, "tool": t, "tokens": k}
                        for i, (q, t, k) in sorted(enumerate(results), key=lambda x: -x[1][2])[:5] if k],
            "compact_cost": {"tokens": 5200, "usd": 0.0007},
            "running": s["status"] in ("running", "waiting", "paused"), "in_call": s["status"] == "waiting",
            "effort": s.get("effort"), "effort_style": "reasoning_effort",
            "parts": {"system prompt": 1800, "tool list": 2400, "goal and first message": 120,
                      "history": by_kind["assistant"], "tool results": by_kind["tool_results"]},
            "total": sum(by_kind.values())}


def meta(s):
    return {k: s[k] for k in ("id", "goal", "status", "started", "ended", "steps", "seconds", "cost", "verified",
                              "mode", "workdir", "toolsets", "model")} | {"paused_seconds": s.get("paused_seconds", 0),
                                                                          "scheduled": s.get("scheduled")}


def seed_schedules(now):
    """Three schedules (docs/designs/scheduled-app.md) and a few past runs of the first two."""
    day = 86400
    a = SCHED.add(SCHED_ROOT, "Summarise yesterday's downloads into downloads.md.", every="day", at="08:00",
                  mode="ask", workdir=WORKDIR, system=False)
    b = SCHED.add(SCHED_ROOT, "Check the website for broken links and list them in links.txt.", every="week",
                  day="mon", at="09:00", mode="plan", workdir=WORKSPACES[1]["folder"], system=False)
    SCHED.add(SCHED_ROOT, "Back up the Reports folder to the D: drive.", every="weekday", at="18:30", mode="edits",
              workdir=WORKDIR, skip_on_battery=True, active_from="09:00", active_to="20:00", system=False)
    for i, (status, answer) in enumerate((("done", "downloads.md lists 6 new files."),
                                          ("done", "downloads.md lists 2 new files."),
                                          ("done", "downloads.md lists 11 new files."))):
        r = build_short(f"2026111{4 - i}-080000-sa0{i}", now - (i + 1) * day + 600, "Summarise yesterday's downloads into downloads.md.", status, answer)
        r["scheduled"] = a
    r = build_short("20261110-090000-sb00", now - 4 * day, "Check the website for broken links and list them in links.txt.",
                    "done", "Plan only: a run would read 41 pages and write links.txt; nothing was changed.")
    r["scheduled"] = b
    r["refused"] = "Writing links.txt needs a yes; nobody was there, so it was refused."


def seed():
    now = time.time()
    day = 86400
    build_waiting_approval("20261114-171005-aa01", now - 300)
    build_waiting_question("20261114-165012-aa02", now - 1500)
    build_done("20261114-150210-aa03", now - 3 * 3600)
    build_conversation("20261114-140000-aa0a", now - 4 * 3600)
    build_failed("20261114-120000-aa04", now - 6 * 3600)
    build_long("20261113-201500-aa05", now - day - 3600)
    build_short("20261113-101500-aa06", now - day - 9 * 3600, "Count the files in my Documents folder, sub-folders included.", "done", "Documents holds 214 files.")
    build_short("20261111-093000-aa07", now - 3 * day, "Find a train from Leeds to York tomorrow before 9 and write the times to trains.txt.", "gave_up", "No site answered without a sign-in.")
    st = build_short("20261105-093000-aa08", now - 9 * day, "Tidy my desktop into folders by file type.", "stopped", "")
    st["events"] = [e for e in st["events"] if e["type"] not in ("verify", "end")]
    st.update(status="stopped", verified=None)
    ob = build_short("20261020-180000-aa09", now - 25 * day, "Summarise every PDF in Reports into one page.", "out_of_budget", "Stopped at the step limit after 60 steps.")
    ob["status"] = "out_of_budget"
    # The quieter ends the turn band must still say plainly: doubted, and done but not checked.
    db = build_short("20261114-110000-aa0b", now - 7 * 3600, "Add every invoice in Inbox to the totals sheet.", "doubted", "The totals sheet now lists 12 invoices.")
    db["events"][-1]["verified"] = "doubted: the sheet holds 11 rows, not 12\nthe March invoice is missing"
    db.update(status="doubted", verified=db["events"][-1]["verified"])
    nc = build_short("20261113-090000-aa0c", now - day - 10 * 3600, "Rename the holiday photos by date taken.", "done", "Renamed 48 photos.")
    nc["events"][-1]["verified"] = ""
    nc["verified"] = ""
    # The running one: a real log replayed, or a made-up one.
    script = real_log()
    goal = script[0]["goal"] if script else "Compare the price of the Kindle Paperwhite on three shops."
    run = new_session("20261114-172000-aa00", goal, now - 4, status="running")
    run["clock"] = now
    replay(run, script or synthetic_script(goal), pace=3.0)
    seed_schedules(now)
    mock_research.seed(MOD, now)        # a finished research run and a live crawl (docs/designs/research-pane.md)


# ----------------------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code, msg):
        self._send(code, {"error": msg})

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            return {}

    def _authed(self, qs):
        return self.headers.get("X-Cuse-Token") == TOKEN or qs.get("token", [""])[0] == TOKEN

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        u = urlparse(self.path)
        path, qs = unquote(u.path), parse_qs(u.query)
        if not path.startswith("/api/") and not path.startswith("/dev/"):
            return self.static(path) if method == "GET" else self._err(405, "not allowed")
        if not self._authed(qs):
            return self._err(401, "missing or wrong token")
        if random.random() < 0.0:          # raise to test error states
            return self._err(500, "mock failure")
        parts = path.strip("/").split("/")[1:]
        body = self._body() if method in ("POST", "PUT") else {}
        if parts == ["latency"] and path.startswith("/dev/"):
            # GET /dev/latency?s=1.5&token=dev: slow every API answer, to watch the first load.
            LATENCY[0] = max(0.0, min(10.0, float(qs.get("s", ["0"])[0] or 0)))
            return self._send(200, json.dumps({"latency": LATENCY[0]}).encode(), "application/json")
        if parts == ["schedules"] and path.startswith("/dev/"):
            SCHED_EMPTY[0] = qs.get("empty", ["0"])[0] == "1"
            return self._send(200, json.dumps({"empty": SCHED_EMPTY[0]}).encode(), "application/json")
        time.sleep(0.05 + (LATENCY[0] if parts != ["stream"] else 0))
        if parts == ["stream"] and method == "GET":
            return self.stream()
        if method == "GET" and len(parts) == 4 and parts[0] == "sessions" and parts[2:] == ["pane", "frames"]:
            return mock_research.frames(MOD, self, parts[1])        # a stream: outside the lock
        with LOCK:
            return self.api(method, parts, qs, body)

    def static(self, path):
        f = (UI / (path.lstrip("/") or "index.html")).resolve()
        if UI not in f.parents and f != UI or not f.is_file() or "dev" in f.relative_to(UI).parts:
            return self._err(404, "not found")
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if f.suffix == ".js":
            ctype = "text/javascript"
        self._send(200, f.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))

    def api(self, method, p, qs, body):
        if not p:
            return self._err(404, "no such endpoint")
        key = (method, p[0])
        if p == ["dev", "screen"] and method == "POST":     # the Screen module's states (app-v4.md 6a)
            return mock_research.screen_step(MOD, self, body)
        if p[0] == "sessions" and len(p) >= 3 and p[2] == "tasks":     # W21 board
            if method == "GET" and len(p) == 3:     # the running run's sub-agents; other runs have none
                return self._send(200, MOCK_TASKS if p[1] == "20261114-172000-aa00" else [])
            if method == "POST" and len(p) == 5:
                if p[4] == "cancel":
                    for t in MOCK_TASKS:
                        if str(t["id"]) == p[3] and t["state"] in ("queued", "running", "waiting", "blocked"):
                            t["state"] = "cancelled"
                return self._send(200, {"ok": True})
        if p[0] == "processes":          # processes the agent started (held-processes.md)
            if method == "GET":
                return self._send(200, PROCS)
            if method == "POST" and len(p) == 3 and p[2] == "stop":
                for e in PROCS:
                    if str(e["pid"]) == p[1] and e["state"] == "running":
                        e["state"] = "stopped"
                        return self._send(200, {"stopped": True, "message": f"Stopped pid {p[1]}."})
                return self._err(404, "not started by cuse")
        if p == ["plugins", "defaults"] and method == "GET":
            return self._send(200, SHIPPED)
        if p == ["plugins"] and method == "POST" and isinstance(body.get("defaults"), list):
            got = [s["name"] for s in SHIPPED if s["name"] in body["defaults"] and not s["installed"]]
            for s in SHIPPED:
                s["installed"] = s["installed"] or s["name"] in got
            return self._send(200, {"installed": got})
        if p[0] == "workspaces":         # named working folders; an existing folder is selected
            if method == "GET":
                return self._send(200, WORKSPACES)
            if p == ["workspaces"] and method == "POST":
                folder = str(body.get("folder") or "").strip().rstrip("\\/")
                if not folder:
                    return self._err(400, "A workspace needs a folder.")
                for w in WORKSPACES:
                    if w["folder"].lower() == folder.lower():
                        return self._send(200, {**w, "new": False})
                w = {"name": str(body.get("name") or "").strip() or folder.split("\\")[-1], "folder": folder}
                WORKSPACES.append(w)
                return self._send(200, {**w, "new": True})
        if p == ["commands"] and method == "GET":
            return self._send(200, [
                {"name": "review", "description": "Review the changes in a folder", "hint": "/review <folder>", "level": "home"},
                {"name": "release-notes", "description": "Write release notes from the git log", "hint": "/release-notes <since tag>", "level": "project"},
                {"name": "pdf-split", "description": "Split a PDF into pages", "hint": "/pdf-split <file>", "level": "plugin"}])
        if p == ["attachments"] and method == "POST":
            import base64 as _b64
            try:
                n = len(_b64.b64decode(str(body.get("data") or ""), validate=True))
            except ValueError:
                return self._err(400, "data is the file in base64")
            if not n or n > 25 * 1024 * 1024:
                return self._err(400, "an attachment is 1 byte to 25 MB")
            return self._send(200, {"path": f"attachments/{body.get('name')}", "bytes": n})
        if p == ["handover"]:            # presence (C1): on, paused, the key's label
            if method == "POST":
                HANDOVER["paused"] = body.get("action") == "pause"
            key = "Alt+X"
            label = f"Paused for you - {key} to hand back" if HANDOVER["paused"] else f"cuse is working - {key} to take over"
            return self._send(200, {"on": True, "key": "alt+x", "paused": HANDOVER["paused"],
                                    "why": "you moved the mouse" if HANDOVER["paused"] else "", "registered": True, "label": label})
        if p == ["profiles"] and method == "GET":
            return self._send(200, [{"name": n, "level": "built-in", "description": d} for n, d in (
                ("safe-research", "Reads the web, changes nothing"), ("coding", "Files and shell in the working folder"),
                ("desktop-operator", "Apps and input"), ("benchmark", "Bench settings"))])
        if p[0] == "sign_ins":           # saved sign-ins: secrets go in, never come back
            if method == "GET":
                return self._send(200, {"locked": False, "items": SIGN_INS})
            if method == "POST":
                site = str(body.get("site") or "")
                if not site.startswith("https://"):
                    return self._err(400, "Not saved: the page is not on https")
                if not body.get("user") or not body.get("password"):
                    return self._err(400, "Not saved: A sign-in needs a user name and a password.")
                e = {"id": f"{len(SIGN_INS) + 1:08x}", "origin": site.split("/")[0] + "//" + site.split("/")[2],
                     "user": body["user"], "has_code": bool(body.get("code")), "subdomains": bool(body.get("subdomains")), "added": "2026-11-20"}
                SIGN_INS.append(e)
                return self._send(200, e)
            if method == "DELETE" and len(p) == 2:
                SIGN_INS[:] = [e for e in SIGN_INS if e["id"] != p[1]]
                return self._send(200, {"ok": True})
        if p == ["first-run"] and method == "POST":
            for pr in STATE["providers"]:
                pr["has_key"] = (not body.get("on")) and pr["name"] in SAVED_KEYS
            return self._send(200, {"ok": True})
        if key == ("GET", "state"):
            return self._send(200, STATE)
        if p[0] in ("schedules", "schedule-pause"):
            return self.schedules(method, p, body)
        if p[0] == "sessions":
            return self.sessions(method, p[1:], qs, body)
        if key == ("POST", "requests") and len(p) == 2:
            return self._send(200, {"ok": True}) if answer_request(p[1], body) else self._err(404, "that request is no longer waiting")
        if key == ("GET", "stream"):
            return self.stream()
        if p[0] == "settings":
            if method == "PUT":
                STATE["config"].update({k: v for k, v in body.items() if k in STATE["config"]})
                for name, conf in (body.get("providers") or {}).items():
                    pr = next((x for x in STATE["providers"] if x["name"] == name), None)
                    if pr and conf.get("url"):
                        pr["url"] = conf["url"]
                for role, level in (body.get("effort") or {}).items():
                    if role in EFFORT and level in ("off", "low", "medium", "high"):
                        EFFORT[role] = level
                    elif role in EFFORT and level == "default":
                        EFFORT[role] = None
                if "ui" in body:
                    save_ui(body["ui"])
            return self._send(200, {**STATE["config"], "effort": EFFORT, "ui": ui_settings()})
        if p[0] == "keys" and len(p) == 2:
            pr = next((x for x in STATE["providers"] if x["name"] == p[1]), None)
            if not pr:
                return self._err(404, f"no provider named {p[1]}")
            pr["has_key"] = method == "PUT" and bool(body.get("key"))
            (SAVED_KEYS.add if pr["has_key"] else SAVED_KEYS.discard)(p[1])
            return self._send(200, {"ok": True, "has_key": pr["has_key"]})
        if p[0] == "providers" and len(p) == 3 and p[2] == "test":
            pr = next((x for x in STATE["providers"] if x["name"] == p[1]), None)
            time.sleep(0.7)
            if pr and (pr["has_key"] or pr["kind"] == "ollama"):
                if pr["kind"] == "ollama" and "11434" in pr["url"] and "127.0.0.1" in pr["url"]:
                    return self._send(200, {"ok": False, "detail": "Nothing answered at http://127.0.0.1:11434. Is Ollama running?", "seconds": 2.0})
                return self._send(200, {"ok": True, "detail": "deepseek-flash answered in 0.6 s", "seconds": 0.62})
            return self._send(200, {"ok": False, "detail": "No key is saved for this provider.", "seconds": 0.0})
        if p[0] == "memory":
            if method == "PUT":
                MEMORY["content"] = body.get("content", "")
            return self._send(200, MEMORY)
        if p[0] == "skills":
            if len(p) == 1:
                return self._send(200, [{"name": n, "description": v["description"]} for n, v in sorted(SKILLS.items())])
            if p[1] == "proposals":
                if len(p) == 2 and method == "GET":
                    return self._send(200, [{"name": n, **v} for n, v in sorted(PROPOSED.items())])
                name = p[2] if len(p) > 2 else ""
                if name not in PROPOSED:
                    return self._err(404, "no such proposal")
                if method == "DELETE" and len(p) == 3:
                    PROPOSED.pop(name)
                    return self._send(200, {"ok": True})
                if method == "POST" and p[3:] == ["keep"]:
                    if name in SKILLS and not body.get("replace"):
                        return self._err(409, f"A skill {name} already exists; keep with replace to overwrite it.")
                    v = PROPOSED.pop(name)
                    SKILLS[name] = {"description": v["description"], "body": body.get("body") or v["body"]}
                    return self._send(200, {"name": name, **SKILLS[name]})
            name = p[1]
            if method == "GET":
                return self._send(200, {"name": name, **SKILLS[name]}) if name in SKILLS else self._err(404, "no such skill")
            if method == "PUT":
                SKILLS[name] = {"description": body.get("description", ""), "body": body.get("body", "")}
                return self._send(200, {"ok": True})
            if method == "DELETE":
                SKILLS.pop(name, None)
                return self._send(200, {"ok": True})
        if p[0] == "policy":
            if method == "PUT":
                POLICY.update({k: list(body.get(k, [])) for k in ("deny", "ask", "allow")})
            return self._send(200, POLICY)
        if key == ("POST", "reveal"):
            return self._send(200, {"ok": True})
        if key == ("POST", "pick-folder"):
            return self._send(200, {"path": WORKDIR})
        if key == ("GET", "doctor") and len(p) == 1:
            return self._send(200, {"rows": [
                {"what": "settings", "ok": True, "detail": "cuse.toml (mock)"},
                {"what": "model driver", "ok": True, "detail": "deepseek:deepseek-flash (key stored by the app)"},
                {"what": "browser", "ok": True, "detail": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"},
                {"what": "Ollama", "ok": None, "detail": "not used by any role"},
                {"what": "home", "ok": True, "detail": "(mock home, writable)"},
                {"what": "versions", "ok": True, "detail": "cuse 0.1.0 (mock)"}]})
        if p == ["doctor", "security"] and method == "GET":
            return self._send(200, {"rows": [
                {"severity": "medium", "what": "mode is goal in cuse.toml (mock)", "fix": "use ask unless the goals are trusted"},
                {"severity": "low", "what": "<b>the tools of app are not offered</b> (mock: markup shown as text)", "fix": "install uiautomation"}]})
        if key == ("GET", "mcp"):
            return self._send(200, {"servers": [
                {"name": "files", "configured": True, "command": "python mcp_files.py", "state": "running",
                 "error": "", "tools": ["read", "list", "search"], "skipped": [], "held": ["write", "delete"],
                 "version": "1.2.0", "idle": False, "failed": "", "restarts": 1},
                {"name": "notes", "configured": True, "command": "notes-mcp", "state": "running", "error": "",
                 "tools": ["find"], "skipped": [], "held": [], "version": "0.4", "idle": True, "failed": "", "restarts": 0},
                {"name": "broken", "configured": True, "command": "nope", "state": "failed",
                 "error": "FileNotFoundError: <script>nope</script>", "tools": [], "skipped": [], "held": [],
                 "version": "", "idle": False, "failed": "crashed three times", "restarts": 3}]})
        if key == ("GET", "plugins"):
            return self._send(200, [
                {"name": "pdf-tools", "version": "1.0.3", "description": "Read and split PDFs", "path": "C:/cuse/plugins/pdf-tools",
                 "problem": "", "caps": {"tools": "trusted", "hooks": "new", "mcp": "changed"}},
                {"name": "old-thing", "version": "0.1", "description": "", "path": "C:/cuse/plugins/old-thing",
                 "problem": "a file changed since install", "caps": {"tools": "broken: hash mismatch"}}])
        if key == ("GET", "hooks"):
            return self._send(200, {"hooks": [{"on": "before_tool", "match": "shell_*", "run": "python check.py", "timeout": 10}]})
        if p[0] == "harness":
            return self.harness(method, p[1:], qs, body)
        return self._err(404, "no such endpoint")

    def harness(self, method, p, qs, body):
        """The /api/harness routes, from the mock sessions; no bench folder, as an installed copy."""
        note = "This copy has no bench folder; bench runs are only in a development checkout."
        if p == ["overview"]:
            ends = [s for s in SESSIONS.values() if s["status"] not in ("running", "waiting", "paused")]
            done = sum(s["status"] == "done" for s in ends)
            secs = sorted(s["seconds"] or 0 for s in ends)
            day = time.strftime("%Y-%m-%d")
            return self._send(200, {"days": int(qs.get("days", ["30"])[0]), "total": len(ends), "done": done,
                                    "verified": sum(s.get("verified") == "yes" for s in ends), "refused": 0,
                                    "pass_rate": round(done / len(ends), 4) if ends else None,
                                    "median_seconds": secs[len(secs) // 2] if secs else None, "median_cost": 0.004,
                                    "trend": [{"day": day, "runs": len(ends), "done": done}],
                                    "recent": [{"session": s["id"], "status": s["status"], "verified": s.get("verified") or "",
                                                "seconds": s["seconds"], "t": s["started"], "answer": ""} for s in ends[:5]],
                                    "gates": {"set": False, "rows": [], "run": None}, "bench": False})
        if p == ["suites"]:
            return self._send(200, {"suites": [], "note": note, "running": False})
        if p == ["runs"]:
            return self._send(200, {"runs": [], "note": note})
        return self._err(404, "No such bench run.")

    def schedules(self, method, p, body):
        """As cuse/app/server.py's schedule routes, on the real schedule file in a temp folder."""
        if p == ["schedule-pause"]:
            if method == "PUT":
                (SCHED.pause if body.get("paused") else SCHED.resume)(SCHED_ROOT)
            return self._send(200, {"paused": SCHED.paused(SCHED_ROOT)})
        try:
            if method == "GET" and len(p) == 1:
                if SCHED_EMPTY[0]:
                    return self._send(200, [])
                runs = sorted((x for x in SESSIONS.values() if x.get("scheduled")), key=lambda x: -x["started"])
                last = {}
                for x in runs:
                    last.setdefault(x["scheduled"], {"id": x["id"], "status": x["status"], "refused": bool(x.get("refused"))})
                stopped = SCHED.paused(SCHED_ROOT)
                return self._send(200, [{**x, "installed": True, "when": SCHED.when(x), "last": last.get(x["id"]),
                                         "next": None if stopped else SCHED.next_run(x)} for x in SCHED.load(SCHED_ROOT)])
            f = {k: body[k] for k in SCHED.EDITABLE if k in body}
            if method == "POST" and len(p) == 1:
                f["workdir"] = f.get("workdir") or WORKDIR
                return self._send(201, {"id": SCHED.add(SCHED_ROOT, f.pop("goal", ""), system=False, **f)})
            if method == "PUT" and len(p) == 2:
                return self._send(200, SCHED.update(SCHED_ROOT, p[1], f, system=False))
            if method == "DELETE" and len(p) == 2:
                SCHED.remove(SCHED_ROOT, p[1], system=False)
                return self._send(200, {"ok": True})
            if method == "POST" and p[2:] == ["enabled"]:
                SCHED.set_enabled(SCHED_ROOT, p[1], bool(body.get("on")))
                return self._send(200, {"ok": True})
        except SCHED.ScheduleError as e:
            return self._err(404 if str(e).startswith("There is no schedule") else 400, str(e))
        return self._err(404, "no such endpoint")

    def sessions(self, method, p, qs, body):
        if not p:
            if method == "GET":
                q = qs.get("q", [""])[0].lower()
                rows = [meta(s) for s in SESSIONS.values() if q in s["goal"].lower()]
                if q:       # as cuse/search.py: matched words in [brackets]
                    for r in rows:
                        r["snippets"] = [re.sub(re.escape(q), lambda m: f"[{m.group(0)}]", r["goal"], flags=re.I)]
                return self._send(200, sorted(rows, key=lambda r: -r["started"]))
            goal = (body.get("goal") or "").strip()
            if not goal:
                return self._err(400, "the goal is empty")
            if sum(1 for x in SESSIONS.values() if x["status"] == "running") >= 3:
                return self._err(429, "three runs are already going; stop one or wait for one to finish")
            sid = time.strftime("%Y%m%d-%H%M%S-") + f"{random.randint(0, 0xffff):04x}"
            s = new_session(sid, goal, time.time(), status="running", mode=body.get("mode", "ask"),
                            workdir=body.get("workdir") or WORKDIR, toolsets=body.get("toolsets") or STATE["config"]["toolsets"])
            s["events"] = s["events"][:1]
            if body.get("effort") in ("off", "low", "medium", "high"):
                s["effort"] = body["effort"]
            broadcast({"type": "status", "session": sid, "status": "running"})
            replay(s, synthetic_script(goal))
            return self._send(201, {"id": sid})
        s = SESSIONS.get(p[0])
        if not s:
            return self._err(404, "no such session")
        sub = p[1] if len(p) > 1 else ""
        if sub in ("pane", "research"):
            return mock_research.route(MOD, self, method, s, p, qs, body)
        if method == "GET" and sub == "events":
            after = int(qs.get("after", ["-1"])[0])
            return self._send(200, {"events": [e for e in s["events"] if e["seq"] > after], "status": s["status"],
                                    "pending": s["pending"]})
        if method == "POST" and sub == "stop":
            s["stopped"] = True
            set_status(s, "stopped")
            return self._send(200, {"ok": True})
        if method == "POST" and sub == "calls" and len(p) == 4 and p[3] == "stop":
            ev = RUNNING_CALLS.get(p[2])
            if ev is None:
                return self._err(409, "that command is not running")
            ev.set()
            return self._send(200, {"ok": True})
        if method == "POST" and sub == "resume":
            s["stopped"] = False
            set_status(s, "running")
            replay(s, synthetic_script(s["goal"])[2:])
            return self._send(200, {"ok": True})
        if method == "POST" and sub == "message":
            append(s, {"type": "user", "content": "A note from the person, sent while you work (it may change or add to the task):\n" + body.get("text", ""), "from_person": True})
            return self._send(200, {"ok": True})
        if method == "DELETE" and not sub:
            if s["status"] in ("running", "waiting"):
                return self._err(409, "stop the run before removing it")
            del SESSIONS[p[0]]
            return self._send(200, {"ok": True})
        if method == "GET" and sub == "changes":
            return self._send(200, s["changes"])
        if method == "POST" and sub == "undo":
            n = body.get("n")
            undone = [c for c in s["changes"] if not c.get("undone") and (n is None or c["n"] == n)]
            for c in undone:
                c["undone"] = True
            return self._send(200, {"restored": [x for c in undone for x in c["paths"]]})
        if method == "GET" and sub == "file":
            text = "Cheapest: The Road to Little Dribbling: £23.21\n"
            return self._send(200, {"path": qs.get("path", [""])[0], "size": len(text.encode()), "truncated": False, "content": text})
        # -- run controls (docs/designs/app-controls.md): the same shapes as cuse/app/server.py
        if method == "POST" and sub in ("pause", "unpause"):
            if s["status"] not in ("running", "waiting", "paused"):
                return self._err(409, "That run is not going.")
            s["paused"] = sub == "pause"
            append(s, {"type": "pause", "on": s["paused"]})
            set_status(s, "paused" if s["paused"] else "running")
            return self._send(200, {"ok": True, "status": s["status"]})
        if method == "POST" and sub == "checkpoint":
            label = " ".join(str(body.get("label") or "").split())[:80] or "Checkpoint"
            return self._send(200, append(s, {"type": "checkpoint", "label": label, "backup": len(s["changes"])}))
        if method == "POST" and sub == "rewind":
            if s["status"] in ("running", "waiting", "paused"):
                return self._err(409, "Stop the run before rewinding it.")
            mark = next((e for e in s["events"] if e["seq"] == body.get("seq") and e["type"] == "checkpoint"), None)
            if mark is None:
                return self._err(404, "No such checkpoint in this run.")
            sid = time.strftime("%Y%m%d-%H%M%S-") + f"{random.randint(0, 0xffff):04x}"
            f = new_session(sid, s["goal"], time.time(), status="stopped", mode=s.get("mode"), workdir=s.get("workdir"),
                            toolsets=s.get("toolsets"))
            f["events"] = [dict(e) for e in s["events"] if e["seq"] <= mark["seq"]]
            append(f, {"type": "fork", "source": s["id"], "at": mark["seq"]})
            restored = [x for c in s["changes"][mark.get("backup", 0):] for x in c["paths"]]
            return self._send(201, {"id": sid, "restored": restored})
        if method == "POST" and sub == "follow_up":
            if not str(body.get("text") or "").strip():
                return self._err(400, "Write the next request.")
            if s["status"] in ("running", "waiting", "paused"):
                return self._err(409, "That run is still going; send a note instead.")
            turn = 1 + sum(1 for e in s["events"] if e["type"] == "end")
            effort = body.get("effort") if body.get("effort") in ("off", "low", "medium", "high") else None
            s["effort"] = effort or s.get("effort")
            append(s, {"type": "user", "content": f"[harness] The person has a further request for this task:\n\n{body['text']}",
                       "request": body["text"], "from_person": True, "follow_up": True, "turn": turn, "effort": effort})
            s["stopped"] = False
            mock_research.PANE.pop(s["id"], None)       # the pane's own browser closes before a run (research-pane.md 5)
            set_status(s, "running")
            replay(s, synthetic_script(body["text"])[2:])
            return self._send(200, {"ok": True})
        if method == "GET" and sub == "artifacts":
            paths = {x for c in s["changes"] for x in c["paths"]}
            return self._send(200, [{"path": p, "name": p.split("\\")[-1].split("/")[-1], "how": "backup", "exists": True,
                                     "size": 48, "image": False} for p in sorted(paths)])
        if method == "GET" and sub == "context":
            return self._send(200, context_reply(s))
        if method == "POST" and sub == "compact":
            before = context_reply(s)["used"]
            if s["status"] == "running":
                s["compact_queued"] = True
                return self._send(202, {"queued": True})
            if s["status"] in ("waiting", "paused"):
                return self._err(409, "A request to the model is in flight; try again in a moment.")
            s["compactions"] = s.get("compactions", 0) + 1
            s["saved"] = s.get("saved", 0) + before * 2 // 3
            s["dropped"] = set()
            append(s, {"type": "compaction", "stage": 2, "stubs": {}, "summary": "(mock summary) " + str(body.get("keep") or "")})
            return self._send(200, {"before": before, "after": context_reply(s)["used"], "stage": 2})
        if method == "POST" and sub == "drop":
            seq = body.get("seq")
            if not any(e["seq"] == seq and e["type"] == "tool" for e in s["events"]):
                return self._err(404, "No tool result with that number in this conversation.")
            before = context_reply(s)["used"]
            s.setdefault("dropped", set()).add(seq)
            return self._send(200, {"before": before, "after": context_reply(s)["used"]})
        if method == "GET" and sub == "export":
            fmt = qs.get("format", ["md"])[0]
            if fmt == "json":
                return self._send(200, {"filename": f"{s['id']}.json", "kind": "application/json",
                                        "content": json.dumps(s["events"], indent=1)})
            return self._send(200, {"filename": f"{s['id']}.md", "kind": "text/markdown",
                                    "content": f"# {s['goal']}\n\n(mock export)\n"})
        return self._err(404, "no such endpoint")

    def stream(self):
        q = queue.Queue()
        with LOCK:
            CLIENTS.append(q)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(b": hello\n\n")
            self.wfile.flush()
            while True:
                try:
                    data = q.get(timeout=15)
                    self.wfile.write(f"data: {data}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (OSError, ValueError):
            pass
        finally:
            with LOCK:
                CLIENTS.remove(q)


LATENCY = [0.0]   # seconds added to each API answer (/dev/latency)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--latency", type=float, default=0.0, help="seconds added to each API answer")
    ap.add_argument("--first-run", action="store_true", help="start with no keys saved")
    ap.add_argument("--fresh-layout", action="store_true", help="forget the saved workspace layout (work/mock-ui-layout.json)")
    a = ap.parse_args()
    if a.fresh_layout:
        UI_FILE.unlink(missing_ok=True)
    seed()
    LATENCY[0] = a.latency
    if a.first_run:
        for pr in STATE["providers"]:
            pr["has_key"] = False
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    print(f"mock: http://127.0.0.1:{a.port}/?token={TOKEN}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
