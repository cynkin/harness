"""Every knob in one place. Edit here, not in the modules."""
import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Anchor to the project, not the working directory — otherwise running a script
# from elsewhere silently misses .env and falls back to localhost.
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv()                      # then any .env near the caller; never overrides

RUNS_DIR = PROJECT_ROOT / "runs"   # debug artifacts land here, not in your cwd
RUNS_DIR.mkdir(exist_ok=True)

HOST = os.getenv("HOST", "localhost")
OLLAMA_URL = f"http://{HOST}:11434"

PLANNER = "qwen3:8b"                                   # text model: decides the next action
VLM = "hf.co/mradermacher/MAI-UI-8B-GGUF:Q4_K_M"       # vision model: reads and grounds the screen

REQUEST_TIMEOUT = 300      # seconds; a cold model load on the host is slow
SETTLE = 0.4               # pause after a click, letting the UI react
STEP_PAUSE = 0.5           # pause after any action, before re-perceiving
WAIT_TIMEOUT = 30          # ceiling for a `wait:` condition

# Screenshots are the bulk of the bytes on the wire. JPEG is ~10x smaller than
# PNG for a screen grab; set to "PNG" if you suspect it costs grounding accuracy.
IMAGE_FORMAT = "JPEG"
IMAGE_QUALITY = 85
