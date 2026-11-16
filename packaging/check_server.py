"""Smoke-check a built server folder: start it, time the handshake, check the token and the UI.

    python packaging/check_server.py dist/cuse-server/cuse-server.exe

Starts the binary as this script's own child (with --parent-pid of this process), prints the
seconds to the {"port", "token"} line, checks that /api/state without the token is refused, that
the page and its script load, that /api/doctor runs its checks, and first that `--selftest` loads
every tool module and lazily imported library, then stops that child by its process id. Exits non-zero on a failure."""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request


def fetch(url: str, token: str = "") -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"X-Cuse-Token": token} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def selftest(exe: str) -> tuple[bool, str]:
    """Run `exe --selftest`: every tool module and lazily imported library must load."""
    r = subprocess.run([exe, "--selftest"], capture_output=True, text=True, timeout=120)
    return r.returncode == 0, r.stdout.strip()


def main(exe: str) -> int:
    st_ok, st_out = selftest(exe)
    print(st_out)
    start = time.perf_counter()
    proc = subprocess.Popen([exe, "--no-window", "--parent-pid", str(os.getpid())],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        line = proc.stdout.readline()
        took = time.perf_counter() - start
        hand = json.loads(line)
        port, token = hand["port"], hand["token"]
        base = f"http://127.0.0.1:{port}"
        bare, _ = fetch(base + "/api/state")
        good, _ = fetch(base + "/api/state", token)
        page_status, page = fetch(base + "/?token=" + token)
        js_status, js = fetch(base + "/app.js")
        doc_status, doc = fetch(base + "/api/doctor", token)
        rows = json.loads(doc).get("rows", []) if doc_status == 200 else []
        checks_ran = doc_status == 200 and not any(r["what"] == "checks" and not r["ok"] for r in rows)
        ok = (bare == 401 and good == 200 and page_status == 200 and b"<html" in page
              and js_status == 200 and checks_ran and st_ok)
        print(json.dumps({"handshake_s": round(took, 2), "port": port, "token_len": len(token),
                          "no_token": bare, "with_token": good, "page": page_status,
                          "app_js": js_status, "app_js_bytes": len(js), "doctor": doc_status,
                          "doctor_failing": [f"{r['what']}: {r['detail']}" for r in rows if not r["ok"]],
                          "selftest": st_ok, "ok": ok}))
        return 0 if ok else 1
    finally:
        proc.terminate()
        proc.wait(10)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
