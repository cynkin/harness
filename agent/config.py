"""Every knob in one place. Edit here, not in the modules."""
import os

from . import policy
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Anchor to the project, not the working directory — otherwise running a script
# from elsewhere silently misses .env and falls back to localhost.
load_dotenv(PROJECT_ROOT / ".env")
# Nothing else: a search upward from the working folder made an installed copy pick up the key
# (or a proxy setting) of whatever project it happened to be started in.

def _runs_dir() -> Path:
    """Debug artifacts land in <project>/runs, not your cwd. An installed copy (frozen, under
    Program Files) cannot write beside itself, so it uses %LOCALAPPDATA%\\cuse\\runs instead."""
    if os.environ.get("CUSE_RUNS_DIR"):
        return Path(os.environ["CUSE_RUNS_DIR"])
    import sys
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "cuse" / "runs"
    return PROJECT_ROOT / "runs"


RUNS_DIR = _runs_dir()
try:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
except OSError:   # read-only install folder that was not detected as frozen
    RUNS_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "cuse" / "runs"
    RUNS_DIR.mkdir(parents=True, exist_ok=True)

# Your own details — name, email and so on — for goals like "fill in this form
# with my details". Never committed; see agent/profile.py and profile.example.json.
PROFILE_PATH = PROJECT_ROOT / "profile.json"

# The machines that run Ollama (qwen3:4b, MAI-UI), tried in order: HOSTS in .env,
# "wdesktop,localhost" say. wdesktop is not always on (the owner, 29 Sept): the
# first that answers is used (agent/ollama.base), and with none, every text
# task goes to the text API (DeepSeek, or any OpenAI-compatible one:
# CUSE_ADVISOR_URL, CUSE_ADVISOR_MODEL, DEEPSEEK_API_KEY).
#
#     HOSTS=wdesktop,localhost      tried in order
#     HOSTS=laptop                  that host only
#     HOSTS=none                    no Ollama: every text task goes to the text API
#     TEXT_API_KEY / TEXT_API_URL / TEXT_API_MODEL   the text API (DeepSeek's
#         names, DEEPSEEK_API_KEY, CUSE_ADVISOR_URL, CUSE_ADVISOR_MODEL, still work)
_hosts = (os.getenv("HOSTS") or os.getenv("HOST") or "localhost").strip()
HOSTS = [] if _hosts.lower() in ("none", "off", "api") else [h.strip() for h in _hosts.split(",") if h.strip()]
HOST = HOSTS[0] if HOSTS else "none"
for _mine, _theirs in (("TEXT_API_KEY", "DEEPSEEK_API_KEY"), ("TEXT_API_URL", "CUSE_ADVISOR_URL"),
                       ("TEXT_API_MODEL", "CUSE_ADVISOR_MODEL")):
    if os.getenv(_mine):
        os.environ[_theirs] = os.environ[_mine]         # every caller reads the one name
OLLAMA_URL = f"http://{HOST}:11434"

# The retired engine's planner (legacy/graph.py, legacy/loop_engine.py) only,
# and no longer pulled on the host. The Jev engine's text jobs go to DeepSeek,
# else to the vision model (advisor.py).
PLANNER = "qwen3:4b"           # qwen3:8b is not installed on wdesktop
#VLM = "hf.co/mradermacher/MAI-UI-8B-GGUF:Q4_K_M"       # vision model: reads and grounds the screen
# Q8_0 since 25 Sept (9.5 GB): with qwen3 gone from Jev runs it has the room.
VLM = "hf.co/mradermacher/MAI-UI-8B-GGUF:Q8_0"

# Context windows, one per model, sent on every call: Ollama reloads a model
# whenever its size changes between calls. Both models must fit in GPU memory
# together or Ollama swaps them on every call. On the host that is about
# 13.7 GB, so only one of the two can have 8192:
#   planner 8192 + vision 8192 = 14.4 GB  -> swapped on every call (3-4s each)
#   planner 8192 + vision 4096 = 13.6 GB  -> both loaded
#   planner 4096 + vision 8192 = 13.7 GB  -> both loaded  <- this
# The vision model gets the 8192: its prompts reach 3,264 tokens (picking one of
# 80 controls), and it seemed to do better with the room. The planner's reach
# 1,957 at the most measured.
# Since 25 Sept the Jev engine loads the vision model alone (qwen3 is the
# graph engine's only), so it has the room: 16384 for a long page or a table.
PLANNER_CTX = 4096
# 7 Oct: MAI-UI is the only model on wdesktop (16 GB, RTX 5060 Ti), with
# OLLAMA_MAX_LOADED_MODELS=1, OLLAMA_FLASH_ATTENTION=1 and OLLAMA_KV_CACHE_TYPE=q8_0
# there. Measured with a 1600x1000 screenshot (1,570 prompt tokens): 16384 and
# 32768 read it in 1.4-1.6 s; 49152 in 2.4 s; 65536 "fits" (13.0 GiB, all on
# the GPU by Ollama's count) but took 14.3 s, the card at 15.6 of 16.3 GB and
# Windows spilling into shared memory; 81920 put 14% on the CPU. So 32768:
# twice the old room, at the old speed, 1.9 GB spare.
VLM_CTX = 32768
# Text tasks on the local host (qwen3:4b, the shell's qwen3:14b), or straight to
# the text API (DeepSeek). LOCAL_TEXT=0 (the owner, 7 Oct): wdesktop holds MAI-UI
# alone, so loading a text model never pushes it out.
LOCAL_TEXT = os.environ.get("LOCAL_TEXT", "1") != "0"
# The most a planner prompt may be, in tokens: 300 for the reply and 100 margin.
# Past PLANNER_CTX a prompt is cut from the front without an error, taking the
# rules with it. Measured with scripts/prompt_sizes.py, not guessed.
PLANNER_PROMPT_BUDGET = PLANNER_CTX - 400

REQUEST_TIMEOUT = 300      # seconds; a cold model load on the host is slow
SETTLE = 0.4               # pause after a click, letting the UI react
STEP_PAUSE = 0.5           # pause after any action, before re-perceiving
# pyautogui sleeps this long after every call it makes — a click, a key, each
# fill's select-all — on top of SETTLE and STEP_PAUSE, which already give the
# screen time to react. Its default is 0.1s. Halved, pending a live bench run to
# confirm fills still land.
INPUT_PAUSE = 0.05
# A desktop app is worked in the background where UI Automation can do it
# without the window in front or the mouse (open issue 36): a tick, a choice
# in a list, a tree node, a value set in a field, a click posted to a control
# no other window covers. A dropdown, typing at the keyboard and a real click
# still bring the app forward. CUSE_BACKGROUND=0: every input brings it forward.
BACKGROUND_INPUT = os.environ.get("CUSE_BACKGROUND", "1") != "0"

# After an action the graph engine waits for the screen to stop changing rather
# than for a fixed STEP_PAUSE. It polls, returns once two looks in a row match
# after something changed, gives a change SETTLE_GRACE to begin before deciding
# none is coming, and never waits past SETTLE_MAX. A quick action no longer pays
# for a slow one, and a page that takes a moment to load is waited for instead
# of being looked at half-drawn.
SETTLE_POLL = 0.15
SETTLE_GRACE = 0.6
SETTLE_MAX = 3.0

# Screens to scroll down looking for an outcome before it is given up. A form
# taller than the screen used to report a field below the fold as one the page
# did not have.
SCROLL_TRIES = 3

# After a save, a page that says it is busy ("Saving…") is watched for up to
# BUSY_WAIT seconds, a look every BUSY_POLL, until it shows something else.
# Taking "Saving…" for a save that did not work sends the planner to save again.
BUSY_WAIT = 15
# A page whose controls are there but that still says it is loading (a slow ad,
# a stalled request; live 8 Oct, amazon.in waited out all 90 s of BUSY_SECONDS)
# is waited for this long, once a page; something still being written keeps
# the longer budget.
LOAD_WAIT = 6
BUSY_POLL = 1.0
WAIT_TIMEOUT = 30          # ceiling for a `wait:` condition

# Screenshots are the bulk of the bytes on the wire, and shrinking them matters
# far more than the format does. Measure your own screen with scripts/payload.py.
#
# At full resolution PNG actually beats JPEG on a UI capture — flat panels and
# sharp text are PNG's best case and JPEG's worst. Once downscaled the two
# converge, and JPEG pulls ahead on text-heavy screens like search results.
# So: JPEG is the better default only in combination with MAX_IMAGE_WIDTH.
IMAGE_FORMAT = "JPEG"
IMAGE_QUALITY = 85

# The VLM resizes internally anyway, so a full 3200px-wide grab is largely wasted
# bytes. But resolution and grounding accuracy are coupled, so this is a dial to
# measure, not a setting to trust: run `python scripts/bench.py` at a few values
# and compare success rates. None disables shrinking entirely.
MAX_IMAGE_WIDTH = 1600

# Grounding strategy. "marks" enumerates real controls through Windows UI
# Automation, numbers them on the screenshot and asks the VLM to pick one —
# classification rather than pixel regression. Falls back to "pixels"
# automatically when a window exposes no usable controls.
GROUNDING = "marks"          # "marks" | "pixels"
MARK_LIMIT = 80              # a Google results page shows ~98 controls, with the
                             # pagination links around rank 55; at 45 the agent
                             # could never see "Next" and so never reached page 2
MARK_MAX_DEPTH = 25          # how deep to walk the UIA tree; Google's search box
                             # is a ComboBox at depth ~20, and 14 missed it entirely
MARK_MIN_SIZE = 12           # ignore controls smaller than this many pixels

# How many consecutive rejected actions before the run gives up. Without this a
# weak planner can propose the same rejected action until the step cap, which
# looks like a hang and wastes a whole run.
# Chrome read over CDP listens here: `python -m agent.browser` starts cuse's own
# Chrome with it. Chrome refuses a debugging port on the person's own profile.
CDP_PORT = 9222
CHROME_PROFILE = RUNS_DIR / "chrome-profile"   # its own logins, kept between runs
# The same for Edge, which speaks CDP too: `python -m agent.browser --edge`.
EDGE_CDP_PORT = 9223
EDGE_PROFILE = RUNS_DIR / "edge-profile"
# The person's own Chrome or Edge, with extension/ loaded, connects to cuse here
# (agent/web/bridge.py). extension/offscreen.js has the same number.
BRIDGE_PORT = 17891
# How long a run starting in a browser waits for the extension to connect. It
# retries every second, so this only matters in the first second after cuse starts.
BRIDGE_WAIT = 1.5
# How long the first CDP connection to the person's own browser waits for them to
# answer Chrome's "Allow remote debugging?" (agent/web/everyday.py).
EVERYDAY_WAIT = 20
# That question answered Allow by cuse while its own connection waits; 0 leaves
# it to the person.
ALLOW_DEBUGGING = os.environ.get("CUSE_ALLOW_DEBUGGING", "1") != "0"
# A yes/no question about opening a browser (not risky: it opens at the goal's
# address or a blank page) is taken as yes when unanswered after this long.
BROWSER_YES_SECONDS = 10
# A question whose default is safe (it types, ticks and sends nothing the person
# did not give: the planner's guess, keep what is chosen, leave it empty, no)
# takes that default when unanswered after this long (the owner, 1 Oct).
SAFE_DEFAULT_SECONDS = 10
# The screen locked mid-run: cuse never signs in. It waits this long for the
# person to unlock, carries on by itself once they have, else stops (8 Oct).
LOCK_WAIT_SECONDS = 600
# The most seconds one run may take before it stops cleanly (cua's budget
# callback). 0: no limit beyond the run's steps.
RUN_SECONDS = policy.POLICY["limits"]["run_seconds"]        # policy.toml
# How many addresses the advisor may write for one run (engine NAVIGATE).
NAVIGATE_LIMIT = policy.POLICY["limits"]["navigate"]        # policy.toml
# A WAIT for words the goal names ends when they appear, or after this long.
WAIT_FOR_SECONDS = 20
# browser-use's max_actions_per_step: fields filled from one decision, and how
# sure Jev must be of each value the goal gives to fill it without asking again.
INPUTS_PER_STEP = 5
# Read an app's whole window with OCR too, for text UI Automation does not name
# (agent/native/window.py); off: only where the tree is blank.
WINDOW_OCR = os.environ.get("CUSE_WINDOW_OCR", "1") != "0"
# One UI Automation cache request per window read (agent/native/bulk.py); the
# element-by-element walk stays the fallback. CUSE_BULK_READS=0 turns it off.
BULK_READS = os.environ.get("CUSE_BULK_READS", "1") != "0"
SURE_OF_VALUE = 0.8
# Websites a run may use, and ones it never may (browser-use's allowed_domains
# and prohibited_domains), as site names: "booking.com". Empty ALLOWED_SITES
# means any site the start page or the goal names; BLOCKED_SITES always wins.
# Also from .env, comma-separated: CUSE_ALLOWED_SITES, CUSE_BLOCKED_SITES.
ALLOWED_SITES = tuple(s.strip().lower() for s in [*policy.POLICY["sites"]["allowed"],
                      *os.getenv("CUSE_ALLOWED_SITES", "").split(",")] if s.strip())
BLOCKED_SITES = tuple(s.strip().lower() for s in [*policy.POLICY["sites"]["blocked"],
                      *os.getenv("CUSE_BLOCKED_SITES", "").split(",")] if s.strip())
# Below this probability for its operation, Jev is unsure, and the helper is
# asked for the next move (typesafe-computer-use hands over under 0.4).
UNSURE_BELOW = 0.4
# Where the browser saves a download, watched after each click (engine.downloaded),
# and how long a download still being written is waited for.
DOWNLOADS = Path.home() / "Downloads"
DOWNLOAD_WAIT = 30
# Where a file the goal names without a folder is written (engine WRITE_FILE).
WRITE_DIR = Path.home() / "Documents"

# Below this probability for the control it chose, Jev is unsure, and a person
# who is there picks from its best guesses (engine.Run.prepare). 0: never. The
# owner, 28 Sept: those questions were mostly unrelated to the goal (three in
# one weather run, two on a chat site); Jev's pick stands, and a move that does
# not work is the reflection's and the advisor's to mend.
ASK_BELOW = 0.0
# How many times a run may ask the advisor (agent/advisor.py) for a next move
# when Jev has stopped. Each ask is one text-model call.
ADVISOR_LIMIT = policy.POLICY["limits"]["advisor"]          # policy.toml
# How long a run waits, in all, on pages that say they are busy: loading, or a
# chat still writing its reply behind a Stop button (engine.Run.wait_while_busy).
BUSY_SECONDS = 90
# Apps whose windows are never read into a request to TypeSafe: the run stops
# rather than send them. Process names, without .exe.
LOCAL_ONLY_APPS = tuple(policy.POLICY["apps"]["local_only"])            # policy.toml

UNATTENDED = False         # when True, anything needing a person's yes is refused
# Someone stands in for the person on a handover even when unattended: the bench,
# for a task that declares what to do (scripts/bench.py, Task.handover).
STAND_IN = False
# Input this recent, and after the agent's own last action, is a person at the
# keyboard: a window of theirs in front is not sent back (graph._at_keyboard).
PERSON_SECONDS = 30
# The engine pauses while the person clicks or types, and goes on by itself once
# they have been still this long: no Enter to press (engine.Run.wait_for_person).
PERSON_QUIET = 4
# The maker's word in an app's name, which people leave off: "open Edge" is
# "Microsoft Edge", and a window titled "Microsoft Word" is not Teams.
APP_MAKERS = frozenset("microsoft google apple mozilla adobe windows intel nvidia".split())

# Apps opened only after the person's yes, even when the goal names them: each is
# signed in as them, reaches other people, or can run commands or change the
# machine. Any other app the goal names or mentions opens unasked
# (engine_graph.open_app). Matched as whole words of the app's name.
ASK_BEFORE_OPENING = tuple(policy.POLICY["apps"]["ask_before_opening"])   # policy.toml
NOTIFY_SOUND = True        # play a sound when the agent asks you a question
STUCK_LIMIT = 4
# After this many steps without progress, the planner stops to reflect on why
# before choosing again (graph engine, once per step). Below STUCK_LIMIT, so there
# is still room to act on what it concludes.
REFLECT_AT = 2

# Sub-goal tracking (graph engine). The goal is split into ordered steps, each an
# outcome you can see on screen, and the graph watches for them as it goes. It
# ends the run once the last is showing, and checks the final one before
# accepting the planner's "done".
MAX_SUBGOALS = 10            # past this, the remaining steps are folded together
TRACK_SUBGOALS = True        # watch the screen for each step's outcome

# Memory across runs (graph engine, agent/memory.py). What reflection said that got
# a finished run past a problem is kept per site and shown to the planner on the
# next run there. The bench turns it off unless given --memory, so runs stay
# independent of each other.
MEMORY = True
MEMORY_PATH = None           # None: runs/memory.json
MEMORY_LIMIT = 5             # lessons kept per site, the newest
# The person's own how-to notes, one file per site or app (agent/memory.notes):
# howto/app-notepad.exe.md, howto/booking.com.md. Read with the lessons.
HOWTO_DIR = Path(__file__).resolve().parent.parent / "howto"

# How long the drawn pointer is shown at a control before the input goes there, with the panel open (agent/panel/edge.py): long enough to see where, short enough not to slow a run.
INTENT_LEAD = 0.35

# The read-only investigator (agent/investigate, docs/designs/investigator.md):
# the only folder it writes to, how many rounds Agent Y may ask for more, and
# how much of one piece of evidence goes to it.
INVESTIGATIONS = Path(os.getenv("CUSE_INVESTIGATIONS", RUNS_DIR / "investigations"))
INVESTIGATE_ROUNDS = int(os.getenv("CUSE_INVESTIGATE_ROUNDS", "8"))
EVIDENCE_CHARS = 8000
