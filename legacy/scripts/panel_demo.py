"""Play a made-up run into the cuse panel: to see it, and to try its questions.

    python scripts/panel_demo.py            the panel window (started if not open)
    python scripts/panel_demo.py --serve    no window: a bare server, printed as a
                                            URL to open in any browser (for design work)

Nothing is clicked or typed anywhere: only events and questions are sent, and
the answers given in the panel are printed here.
"""
import argparse
import json
import secrets
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from agent import config, panel, usage          # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("--serve", action="store_true", help="a bare server, no window; open the URL it prints")
p.add_argument("--fast", action="store_true", help="no pauses between events")
args = p.parse_args()

if args.serve:
    from agent.panel.server import Hub, serve
    hub = Hub(secrets.token_hex(8))
    server = serve(hub, port=8766)
    url = f"http://127.0.0.1:{server.server_port}"
    config.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    panel.INFO.write_text(json.dumps({"url": url, "token": hub.token, "pid": 0}), encoding="utf-8")
    print(f"open {url}/?token={hub.token}")
    time.sleep(4)

if not panel.connect():
    sys.exit("no panel: pip install pywebview (or CUSE_PANEL is 0)")
panel.tee()
pause = (lambda s: None) if args.fast else time.sleep

goal = "Find Japan's population on Wikipedia and save it to japan.txt on the Desktop"
outer = panel.begin(goal, "plan", max_steps=20, max_seconds=600, max_tokens=60000)
print(f"GOAL: {goal}")
panel.now("PLANNING", "Writing the plan", "qwen3:4b")
pause(1.2)
steps = ["app: Open Edge at en.wikipedia.org/wiki/Japan", "read: the population of Japan",
         "shell: save {population} to japan.txt on the Desktop"]
print("plan by qwen3:4b (1.3 s): 3 steps")
usage.add("ollama:qwen3:4b", {"prompt_eval_count": 1840, "eval_count": 96})
panel.plan(steps, 0)
print("\n== step 1/3: app Open Edge at en.wikipedia.org/wiki/Japan")
panel.now("OPEN_APP", "Edge", "at en.wikipedia.org/wiki/Japan")
pause(1)
print("working in the Edge tab 'Japan - Wikipedia' (over CDP, your own browser)")
print("     1204ms  OPEN_APP    Edge                             -> opened Edge at https://en.wikipedia.org/wiki/Japan")
panel.stats(steps=1, max_steps=20, decisions=0)
panel.plan(steps, 1)
print("\n== step 2/3: read the population of Japan")
for n, (verb, what, result) in enumerate([
        ("FIND_TEXT", "Population", "changed: scrolled to 'Population'"),
        ("CLICK", "Demographics of Japan", "did nothing: read again"),
        ("SCROLL_DOWN", "", "changed")], 2):
    panel.now("DECIDING", "Choosing the next move", "Jev")
    pause(0.7)
    usage.add("jev", {"input_tokens": 5200, "output_tokens": 40})
    panel.now(verb, f'"{what}"' if what else "the page")
    pause(0.8)
    print(f"  {800 * n:>6}ms  {verb:<11} {what:<32.32} -> {result}")
    panel.stats(steps=n, max_steps=20, decisions=n - 1)
print("  advisor: qwen3:4b says: the infobox holds it")
usage.add("deepseek", {"prompt_tokens": 2100, "completion_tokens": 60})
panel.plan(steps, 2)
print("\n== step 3/3: shell save 122,660,000 to japan.txt on the Desktop")
panel.now("RUN", 'Set-Content "$HOME\\Desktop\\japan.txt" "122,660,000"')
pause(0.6)

got = panel.put({"kind": "choice", "category": "delete",
                 "question": "Run this? It overwrites a file that is there.\n     "
                             'Set-Content "$HOME\\Desktop\\japan.txt" "122,660,000"',
                 "options": ["Yes, run it", "No"], "default": "No"})
print(f"  the person answered in the cuse panel: {got!r}")
got = panel.put({"kind": "approval", "reason": "RISKY", "verb": "click", "arg": "Place order"})
print(f"  the person answered in the cuse panel: {got!r}")
got = panel.put({"kind": "approval", "reason": None, "verb": "launch", "arg": "Chrome"}, timeout=10)
print(f"  the person answered in the cuse panel: {'no answer: allowed' if got is panel.TIMED_OUT else got!r}")
got = panel.put({"kind": "choice", "question": "Which file do you mean?", "note": "Two match 'report'.",
                 "options": ["report-2026.pdf (Downloads)", "report.docx (Documents)", "Neither: stop"]})
print(f"  the person answered in the cuse panel: {got!r}")

panel.stats(steps=6, max_steps=20, decisions=5)
panel.plan(steps, 3)
print("DONE: all 3 steps of the plan done")
print("ANSWER: Japan's population is 122,660,000 (2024 estimate)")
panel.answer("Japan's population is 122,660,000 (2024 estimate); saved to Desktop\\japan.txt")
print("  where the time went                 seconds  times")
print("  decision calls                          2.1      3")
panel.end(outer, True, "all 3 steps of the plan done")
if args.serve:
    print("the server stays up: Ctrl+C to end")
    while True:
        time.sleep(1)
