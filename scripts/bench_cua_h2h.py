"""Head-to-head read speed: cuse (through `cuse.mcp_device`) against cua-driver (`cua-driver mcp`),
the same windows, over MCP stdio both ways (docs/designs/computer-use-next.md section 9;
docs/compare-computer-use.md section 11).

    python scripts/bench_cua_h2h.py --cua C:\\path\\cua-driver.exe [--arms cuse,cua] [--n 10] [--cold 3]
        [--apps settings,calculator,electron,browser,excel]

- cuse: `python -m cuse.mcp_device --no-elicit --mode goal --toolsets app`; a read is app_list (to
  find the window's number, not timed) then app_read(window, mode="controls").
- cua-driver: `cua-driver mcp` with telemetry off (CUA_DRIVER_RS_TELEMETRY_ENABLED=0, DO_NOT_TRACK=1),
  update checks off (CUA_DRIVER_RS_UPDATE_CHECK=false), `bounded` mode with a manifest that allows
  only its read and desktop-input tools (no browser, no shell), unelevated, no autostart; a read is
  get_window_state(pid, window_id).
- Per app: `--cold` fresh server starts, the first read of each timed (cold); then `--n` reads in
  one server (warm). Recorded: seconds, the reply's characters (about 4 to a token), image
  blocks, rows named. Windows the script opened are closed by handle; processes it started are
  ended by their id. The Windows bad-password counter is read before and after.

Needs an unlocked desktop: a locked screen makes cuse refuse every read (secure_desktop).
"""
import argparse
import asyncio
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

OWN = False
CUA_TOOLS = ["list_apps", "list_windows", "get_window_state", "get_accessibility_tree", "click", "double_click",
             "right_click", "type_text", "press_key", "hotkey", "scroll", "drag", "set_value",
             "zoom", "get_screen_size", "get_cursor_position", "move_cursor", "invoke_menu", "launch_app",
             "bring_to_front", "get_config"]


def bad_passwords() -> int:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          '([ADSI]"WinNT://$env:COMPUTERNAME/$env:USERNAME,user").BadPasswordAttempts.Value'],
                         capture_output=True, text=True, timeout=30)
    try:
        return int(out.stdout.strip())
    except ValueError:
        return -1


def manifest_file(pid: int = 0, hwnd: int = 0) -> str:
    """Bounded: only the tools below, and only the window under test."""
    path = Path(tempfile.gettempdir()) / "cuse-h2h-cua-manifest.yaml"
    res = (f"resources:\n  desktop:\n    windows:\n      - pid: {pid}\n        window_id: {hwnd}\n"
           if pid and hwnd else "")
    path.write_text("version: 3\nexpires_after: 1h\nidle_timeout: 10m\n" + res + "allow:\n  tools: [" + ", ".join(CUA_TOOLS) + "]\n", encoding="utf-8")
    return str(path)


def arm(name: str, cua: str, pid: int = 0, hwnd: int = 0):
    from mcp import StdioServerParameters
    if name == "cuse":
        return StdioServerParameters(command=sys.executable, cwd=str(ROOT), args=[
            "-m", "cuse.mcp_device", "--no-elicit", "--mode", "goal", "--toolsets", "app"]
            + (["--own-desktop"] if OWN else []))
    env = {**os.environ, "CUA_DRIVER_RS_TELEMETRY_ENABLED": "0", "DO_NOT_TRACK": "1",
           "CUA_DRIVER_RS_UPDATE_CHECK": "false", "CUA_DRIVER_PERMISSION_MODE": "bounded",
           "CUA_DRIVER_CAPABILITY_MANIFEST_FILE": manifest_file(pid, hwnd), "CUA_DRIVER_CAPABILITY_MANIFEST_APPROVED": "1"}
    return StdioServerParameters(command=cua, args=["mcp"], env=env)


def reply_stats(out) -> dict:
    text = "\n".join(getattr(c, "text", "") for c in out.content if getattr(c, "type", "") == "text")
    images = sum(1 for c in out.content if getattr(c, "type", "") == "image")
    rows = len(re.findall(r"^\s*(?:-\s*)?\[\d+\]", text, re.M))
    refused = text.startswith("[not done]") or "[refused:" in text[:40]
    return {"chars": len(text), "images": images, "rows": rows,
            "error": bool(getattr(out, "isError", False)) or refused}


def _same_title(listed: str, title: str) -> bool:
    """app_list cuts and cleans titles: compare the printable start of both."""
    def key(t):
        return "".join(ch for ch in t if ch.isascii() and ch.isprintable()).strip()[:40]
    return key(listed) == key(title)


async def one_read(session, name: str, hwnd: int, pid: int, title: str):
    if name == "cuse":
        listed = await session.call_tool("app_list", {})
        text = listed.content[0].text if listed.content else ""
        n = next((int(m.group(1)) for m in re.finditer(r'^\[(\d+)\] "(.*?)"', text, re.M)
                  if _same_title(m.group(2), title)), 0)
        if not n:
            raise RuntimeError(f"cuse did not list {title!r}")
        start = time.perf_counter()
        out = await session.call_tool("app_read", {"window": n, "mode": "controls"})
    else:
        start = time.perf_counter()
        out = await session.call_tool("get_window_state", {"pid": pid, "window_id": hwnd})
    return time.perf_counter() - start, reply_stats(out)


async def measure(name: str, cua: str, hwnd: int, pid: int, title: str, n: int, cold: int) -> dict:
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    colds, warms, stats = [], [], {}
    for k in range(cold + 1):
        async with stdio_client(arm(name, cua, pid, hwnd)) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                secs, stats = await one_read(s, name, hwnd, pid, title)
                colds.append(secs)
                if k == cold:                       # the last server also gives the warm reads
                    for _ in range(n):
                        secs, stats = await one_read(s, name, hwnd, pid, title)
                        warms.append(secs)
    return {"cold_median": statistics.median(colds[:cold] or colds), "warm_median": statistics.median(warms),
            "warm_p90": sorted(warms)[max(0, int(len(warms) * 0.9) - 1)], **stats}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cua", default="")
    ap.add_argument("--arms", default="cuse,cua")
    ap.add_argument("--apps", default="settings,calculator,electron,browser,excel")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--cold", type=int, default=3)
    ap.add_argument("--own-desktop", action="store_true")
    a = ap.parse_args()
    global OWN
    OWN = a.own_desktop
    import bench_reads as br
    from agent.native.window import _pid
    arms = [x for x in a.arms.split(",") if x]
    if "cua" in arms and not Path(a.cua).exists():
        raise SystemExit("--cua must name a cua-driver.exe (built from the clone at 0c4e933, or its release)")
    before = bad_passwords()
    results = {"bad_passwords_before": before, "apps": {}}
    for app in a.apps.split(","):
        hwnd, ours = br.open_app(app)
        if not hwnd:
            results["apps"][app] = {"error": "no window"}
            continue
        title, pid = br.title(hwnd), _pid(hwnd)
        row = {}
        try:
            for name in arms:
                try:
                    row[name] = asyncio.run(measure(name, a.cua, hwnd, pid, title, a.n, a.cold))
                except Exception as e:
                    row[name] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
                print(app, name, json.dumps(row[name]), flush=True)
        finally:
            if ours and br.user32.IsWindow(hwnd):
                br.user32.PostMessageW(hwnd, 0x10, 0, 0)
                time.sleep(1.0)
        results["apps"][app] = row
    results["bad_passwords_after"] = bad_passwords()
    out = ROOT / "runs" / "bench_cua_h2h"
    out.mkdir(parents=True, exist_ok=True)
    path = out / (time.strftime("%Y%m%d-%H%M%S") + ".json")
    path.write_text(json.dumps(results, indent=1))
    print("written", path.relative_to(ROOT), "bad passwords", before, "->", results["bad_passwords_after"])
    return 0 if results["bad_passwords_after"] == before else 1


if __name__ == "__main__":
    sys.exit(main())
