"""The screen's edges lit while cuse drives the real mouse and keyboard (point-click.md 7).

Every real key and pointer input goes through `agent.primitives` (`own.acting`), so "cuse has the
mouse and keyboard" is `own.busy()`: a watcher turns the panel's edge glow on while it is, and off
TAIL seconds after the last input. Click-through and never activated; left out of screen captures
unless `[screen] glow_in_captures = true` or CUSE_GLOW_IN_CAPTURES=1 (a demo recording), so OCR and the vision model never
see it. `[screen] takeover_glow = false` turns it off."""
import os
import sys
import threading
import time

TAIL = 2.0          # s the glow stays after the last input, so a run of strokes is one glow
_edge = None
_lock = threading.Lock()


def start(config) -> bool:
    """Start the watcher once per process; True when it runs."""
    global _edge
    screen = getattr(config, "screen", None) or {}
    if sys.platform != "win32" or "pytest" in sys.modules or screen.get("takeover_glow", True) is False:
        return False
    with _lock:
        if _edge is not None:
            return True
        from agent.native import own
        from agent.panel import edge as edge_mod
        edge_mod.IN_CAPTURES = bool(screen.get("glow_in_captures")) or os.environ.get("CUSE_GLOW_IN_CAPTURES") == "1"
        _edge = edge_mod.Edge({"edge": True, "outline": False, "pointer": False})

        def watch():
            shown = None
            while True:
                now = "working" if own.busy(TAIL) else None
                if now != shown:
                    _edge.set_state(now)
                    shown = now
                time.sleep(0.1)
        threading.Thread(target=watch, daemon=True, name="cuse-takeover").start()
    return True
