"""Investigate a bug you just reproduced: evidence for Agent Y, round after round.

    python scripts/investigate.py "Save in my app shows 'Access denied' and nothing is written"

Reproduce the bug first, leave it on screen, then run this. The investigator
reads (screen, windows, terminals, event log, processes, files Agent Y asks
for) and never changes anything: no commands, no clicks, no typing. Agent Y
asks for more until it can say what is wrong. It asks you only for what it
cannot read: reproducing the bug again, opening a window.

--path  a folder the bug belongs to (a project, an app's data folder): its
        recently changed files are part of the first sweep.
--window words of the window the bug is in, when it is not the one in front.
--countdown seconds to wait first, to bring the bug's window to the front.
--agent deepseek (the default): the loop in agent/investigate, DeepSeek as
        Agent Y, reading screenshots as their OCR text.
--agent claude: Claude Code as Agent Y over the live channel, `claude -p`
        with the investigator's MCP server (agent/investigate/server.py) as
        its only tools and none of its own (no shell, no file edits). It sees
        screenshots as pictures, and asks you in a box on your screen when it
        needs you.
--mcp-config prints the config that adds the investigator to Claude Code,
        Claude Desktop or any MCP client, to ask for evidence while you talk.

Everything lands in runs/investigations/<time>/ (CUSE_INVESTIGATIONS moves it):
report.md, evidence/, requests/, responses/.
docs/designs/investigator.md.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time

from agent import config, investigate

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SERVER = "cuse-investigator"
CLAUDE_PROMPT = """A bug was just reproduced on this PC. In the person's words: {description}
{extra}
Investigate it with the {server} tools: start_investigation first, then whatever else you need,
then finish_investigation. Then answer with the diagnosis and the fix."""


def server_config():
    """The MCP config that starts the investigator with this Python, from this checkout."""
    return {"mcpServers": {SERVER: {"command": sys.executable, "args": ["-m", "agent.investigate.server"],
                                    "cwd": str(config.PROJECT_ROOT)}}}


def with_claude(description, path=None, window=None, model=None):
    """Claude Code as Agent Y: its only tools are the investigator's, all read-only."""
    claude = shutil.which("claude")
    if claude is None:
        sys.exit("the claude command is not installed: https://claude.com/claude-code")
    extra = "\n".join(line for line in (
        f"The bug belongs to the folder {path} (pass it as path)." if path else "",
        f"It is in the window named like '{window}' (pass it as window)." if window else "") if line)
    prompt = CLAUDE_PROMPT.format(description=description, extra=extra, server=SERVER)
    command = [claude, "-p", prompt, "--mcp-config", json.dumps(server_config()), "--strict-mcp-config",
               "--tools", "", "--allowedTools", f"mcp__{SERVER}"] + (["--model", model] if model else [])
    started = time.monotonic()
    done = subprocess.run(command, text=True, encoding="utf-8", errors="replace")
    print(f"\n({time.monotonic() - started:.0f} s; the report is in the newest folder under "
          f"{config.INVESTIGATIONS})")
    return done.returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("description", nargs="?", help="the bug in your words: what you did, what you expected, what happened")
    ap.add_argument("--path", help="a folder the bug belongs to")
    ap.add_argument("--window", help="words of the window the bug is in")
    ap.add_argument("--rounds", type=int, help="the most rounds Agent Y may ask for more (deepseek)")
    ap.add_argument("--countdown", type=int, default=0, help="seconds to wait before the first sweep")
    ap.add_argument("--agent", choices=("deepseek", "claude"), default="deepseek", help="who is Agent Y")
    ap.add_argument("--model", help="with --agent claude: the Claude model")
    ap.add_argument("--mcp-config", action="store_true",
                    help="print the MCP config (and the claude command) that adds the investigator to an agent")
    a = ap.parse_args()
    if a.mcp_config:
        print(json.dumps(server_config(), indent=2))
        print(f'\nclaude mcp add {SERVER} -- "{sys.executable}" -m agent.investigate.server')
        return
    if not a.description:
        ap.error("describe the bug")
    for n in range(a.countdown, 0, -1):
        print(f"  first sweep in {n}...", end="\r", flush=True)
        time.sleep(1)
    if a.agent == "claude":
        sys.exit(with_claude(a.description, a.path, a.window, a.model))
    result = investigate.investigate(a.description, path=a.path, window=a.window, rounds=a.rounds)
    print()
    print(f"STATUS: {result['status']}  (confidence {result['confidence']}, {result['rounds']} rounds, "
          f"{result['seconds']} s)")
    print(f"\nDIAGNOSIS:\n{result['diagnosis']}\n\nSUGGESTED FIX:\n{result['solution']}")
    print(f"\nreport: {result['workspace']}\\report.md")


if __name__ == "__main__":
    main()
