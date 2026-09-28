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

from . import config

OK, WARN, FAIL = "ok", "warn", "FAIL"


def _ollama():
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
        r.raise_for_status()
        have = {m["name"] for m in r.json().get("models", [])}
    except (requests.RequestException, ValueError) as e:
        return FAIL, f"{config.OLLAMA_URL} does not answer ({type(e).__name__})", \
            f"start Ollama on {config.HOST}, or set HOST in .env"
    if config.VLM not in have:
        return FAIL, f"not pulled: {config.VLM}", f"on {config.HOST}: ollama pull {config.VLM}"
    return OK, f"{config.HOST}: the vision model (MAI-UI) is there", ""


def _decider():
    chosen = (os.getenv("CUSE_DECIDER") or "qwen").lower()
    if chosen == "laya":
        try:
            import laya  # noqa: F401
        except ImportError:
            return FAIL, "CUSE_DECIDER=laya, but laya is not installed", "pip install -e .[laya]"
        return OK, "laya, on this machine", ""
    if chosen == "qwen":
        from . import qwen
        try:
            have = [m["name"] for m in requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=5).json()["models"]]
        except (requests.RequestException, ValueError, KeyError) as e:
            return FAIL, f"{config.HOST} does not answer ({type(e).__name__})", "start Ollama there"
        if qwen.MODEL not in have:
            return FAIL, f"not pulled: {qwen.MODEL}", f"on {config.HOST}: ollama pull {qwen.MODEL}"
        return OK, f"{qwen.MODEL} decides on {config.HOST}; DeepSeek when it fails", ""
    from . import jev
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
    from .web import bridge, everyday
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
    from . import primitives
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
