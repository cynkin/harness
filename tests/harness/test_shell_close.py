"""Closing the window while a task runs, and a server that stopped by itself (audit of the app, 25 Dec 2026):
the page's side, the server's side and the shape of the shell. The shell's own tests: cargo test."""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tests.harness.ui_node import NODE, run as node

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_page_tells_the_shell_how_many_tasks_go_and_the_person_of_a_restart(tmp_path):
    dom = "export const isLive = (s) => s === 'running' || s === 'waiting' || s === 'paused';"
    assert node(tmp_path, ["ui/shell.js"], {"dom.js": dom}, """
      const { linkShell } = await import('./ui/shell.js');
      const sent = [], heard = {}, said = [];
      const shell = { emit: async (n, v) => { sent.push([n, v]); }, listen: async (n, f) => { heard[n] = f; } };
      let runs = [{ status: 'running' }, { status: 'waiting' }, { status: 'done' }];
      const tell = linkShell(() => runs, (w) => said.push(w), shell);
      tell(); tell(); runs = [{ status: 'done' }]; tell();
      heard['cuse-server-restarted']();
      linkShell(() => runs, () => {}, undefined)();          // a browser: no shell, no error
      console.log(JSON.stringify([sent, said.length, said[0].includes('started again')]));
    """) == [[["cuse-running", 2], ["cuse-running", 0]], 1, True]


def start(tmp_path, *args, stdin=""):
    env = {**os.environ, "CUSE_HOME": str(tmp_path / "home"), "PYTHONPATH": str(ROOT)}
    p = subprocess.Popen([sys.executable, "-m", "cuse.app", "--no-window", "--header-token-only", *args], cwd=tmp_path,
                         env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    p.stdin.write(stdin)
    p.stdin.close()
    return p, p.stdout.readline()


def test_a_server_started_again_has_the_port_and_token_its_pages_know(tmp_path):
    first, line = start(tmp_path)
    try:
        ready = json.loads(line)
        assert (tmp_path / "home" / "app-ask").exists()        # its own home, never the person's
    finally:
        first.kill()
        first.wait()
    again, line = start(tmp_path, "--token-stdin", "--port", str(ready["port"]), stdin=ready["token"] + "\n")
    try:
        assert json.loads(line) == ready
        url = f"http://127.0.0.1:{ready['port']}/api/state"
        ask = urllib.request.Request(url, headers={"X-Cuse-Token": ready["token"]})
        assert urllib.request.urlopen(ask, timeout=20).status == 200
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url, timeout=20)
    finally:
        again.kill()
        again.wait()


def test_no_token_on_stdin_starts_no_server(tmp_path):
    p, line = start(tmp_path, "--token-stdin", stdin="\n")
    assert line == "" and p.wait(30) == 2


def test_the_shell_asks_and_restarts_as_designed():
    rs = (ROOT / "desktop" / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")
    for must in ('"cuse-running"', '"cuse-server-restarted"', "MB_DEFBUTTON2", "if close_requested(handle)",
                 "const MAX_RESTARTS: usize = 3;", '"--token-stdin"', "watch_server("):
        assert must in rs, must
