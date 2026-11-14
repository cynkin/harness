"""Check everything a run needs, before a run: `python -m agent.doctor`.

Agent-Reach's `doctor`: each piece is tried for real, not only looked for, and
a broken one says how to fix it. A live run found the Ollama host down only
when its first model call timed out, half-way through the run.

Nothing here changes anything. The browser's debugging port is only looked at,
never connected to, so Chrome does not ask "Allow remote debugging?".
"""
import os
import sys

import requests

from agent import config

OK, WARN, FAIL = "ok", "warn", "FAIL"


def _ollama():
    from agent import ollama
    try:
        url = ollama.base()
        have = ollama.installed_models()
    except (ollama.HostDown, requests.RequestException, ValueError) as e:
        if os.getenv("DEEPSEEK_API_KEY"):
            return WARN, f"no Ollama host answers ({', '.join(config.HOSTS)}): text tasks use the text API, "                          f"and nothing reads the screen by vision", "start Ollama on one, or add a host to HOSTS in .env"
        return FAIL, f"no Ollama host answers ({type(e).__name__}), and no text API key",             "start Ollama, add a host to HOSTS in .env, or set DEEPSEEK_API_KEY"
    host = url.split("//")[1].split(":")[0]
    if config.VLM not in have:
        return FAIL, f"not pulled on {host}: {config.VLM}", f"on {host}: ollama pull {config.VLM}"
    return OK, f"{host}: the vision model (MAI-UI) is there", ""


def _decider():
    chosen = (os.getenv("CUSE_DECIDER") or "jev").lower()
    if chosen == "laya":
        try:
            import laya  # noqa: F401
        except ImportError:
            return FAIL, "CUSE_DECIDER=laya, but laya is not installed", "pip install -e .[laya]"
        return OK, "laya, on this machine", ""
    from agent import jev
    if not (os.getenv("TYPESAFE_API_KEY") or os.getenv("JEV_API_KEY")):
        return FAIL, "no TypeSafe key", "set TYPESAFE_API_KEY in .env"
    try:
        requests.get(jev.URL, timeout=5)        # any answer: the service is reachable
    except requests.RequestException as e:
        return FAIL, f"api.typesafe.ai does not answer ({type(e).__name__})", "check the network"
    return OK, f"Jev ({jev.MODEL}), key set, service reachable", ""


def _advisor():
    if os.getenv("CUSE_ADVISOR", "").lower() == "off":
        return WARN, "turned off (CUSE_ADVISOR=off)", "unset CUSE_ADVISOR to let a stuck run ask for a move"
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        return WARN, "no DeepSeek key: MAI-UI on the host answers alone", \
            "set DEEPSEEK_API_KEY in .env for DeepSeek V4 Flash first"
    base = os.getenv("CUSE_ADVISOR_URL", "https://api.deepseek.com/v1")
    try:
        r = requests.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=5)
    except requests.RequestException as e:
        return WARN, f"DeepSeek does not answer ({type(e).__name__})", "check the network"
    if r.status_code in (401, 403):
        return FAIL, "DeepSeek refuses the key", "renew DEEPSEEK_API_KEY"
    return OK, "DeepSeek V4 Flash first, MAI-UI on the host as fallback (key accepted)", ""


def _browser(browser):
    from agent.web import bridge, everyday
    routes = []
    if everyday.endpoint(browser):
        routes.append("CDP (debugging port open)")
    if bridge.link(browser, wait=3):
        routes.append("the cuse extension")
    name = "Chrome" if browser == "chrome" else "Edge"
    if routes:
        return OK, " and ".join(routes), ""
    return WARN, f"only UI Automation: no debugging port, no extension (is {name} open?)", \
        f"tick {browser}://inspect/#remote-debugging in {name}, or load extension/ unpacked"


def _ocr():
    try:
        import winocr  # noqa: F401
        from winrt.windows.media.ocr import OcrEngine
    except ImportError:
        return WARN, "winocr is not installed: blank regions go to the vision model", \
            "pip install winocr"
    tags = [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
    if not any(t.lower().startswith("en") for t in tags):
        return WARN, "no English OCR language pack", \
            'Add-WindowsCapability -Online -Name "Language.OCR~~~en-US~0.0.1.0" (elevated)'
    return OK, f"Windows OCR: {', '.join(tags)}", ""


def _screen():
    from agent import primitives
    if primitives.screen_locked():
        return FAIL, "the screen is locked: no input can reach an app", "unlock it"
    return OK, "unlocked", ""


CHECKS = [
    ("models (Ollama)", _ollama),
    ("decider", _decider),
    ("advisor", _advisor),
    ("Chrome", lambda: _browser("chrome")),
    ("Edge", lambda: _browser("edge")),
    ("OCR", _ocr),
    ("screen", _screen),
]


def run(checks=CHECKS):
    """[(name, status, detail, fix)] for every check; a check that raises is a FAIL."""
    results = []
    for name, check in checks:
        try:
            status, detail, fix = check()
        except Exception as e:                  # a broken check is itself a finding
            status, detail, fix = FAIL, f"the check itself failed: {e}", ""
        results.append((name, status, detail, fix))
    return results


def main():
    results = run()
    for name, status, detail, fix in results:
        print(f"  {status:4}  {name:16} {detail}")
        if fix and status != OK:
            print(f"        {'':16} fix: {fix}")
    failed = [r for r in results if r[1] == FAIL]
    print("\nready" if not failed else f"\nnot ready: {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
