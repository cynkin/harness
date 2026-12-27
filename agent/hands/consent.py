"""The person's yes for a risky or high action (docs/designs/hands.md).

risky: a card in the cuse panel, the screen's edges running red while it waits.
high: the same card, then the Windows UAC prompt on the secure desktop (the
person's choice, 12 Dec 2026, in place of Windows Hello). The model that asked
can neither see nor answer either: the panel is left out of captures and
answered only with its page's token; the UAC prompt is Windows' own.
Anything but a clear yes is a no.
"""
import asyncio
import ctypes
import os
import time

from .. import panel
from .risk import HIGH

WAIT = 300              # seconds a card waits for the person


def ask(level, title, detail, why):
    """(allowed, how it was answered) for one action: `title` is what runs (a
    command, "write C:\\...\\x.txt"), `detail` the folder or a diff."""
    if not panel.connect(start=True):
        return False, "refused: no cuse panel to ask the person in"
    request = {"kind": "approval", "verb": "run", "arg": title, "category": "hands", "danger": True,
               "level": level, "hello": level == HIGH,
               "reason": "TERMINAL: " + "; ".join(why),
               "note": detail}
    got = panel.put(request, timeout=WAIT)
    if got is panel.NOBODY:
        return False, "refused: the cuse panel is not there to ask the person"
    if got is panel.TIMED_OUT:
        return False, f"refused: no answer in the cuse panel in {WAIT // 60} minutes"
    if not got:
        return False, "refused by the person in the cuse panel"
    if level != HIGH:
        return True, "allowed by the person in the cuse panel"
    ok, how = uac(f"cuse: allow this high-risk action: {title[:120]}")
    return ok, ("allowed by the person in the cuse panel and the Windows prompt" if ok else how)


HIGH_ASKED = "high-asked"   # <home>/high-asked: the last UAC prompt for a high-risk action
HIGH_EVERY = 15             # seconds between two such prompts at most


def uac(message):
    """(confirmed, why not) from the UAC prompt (cuse.keys_install.windows_prompt)."""
    from cuse import keys_install
    why = keys_install.windows_prompt(purpose='"' + message.replace('"', "'") + '"', asked=HIGH_ASKED,
                                      every=HIGH_EVERY, action="high")
    log(f"uac answer {'yes' if not why else why}")
    return (True, "") if not why else (False, f"refused: {why}")


HELLO_LOG = None           # runs/hands/hello.log, set on first use
RESULTS = {0: "verified", 1: "no Hello device", 2: "not set up for you", 3: "disabled by policy",
           4: "device busy", 5: "too many tries", 6: "canceled"}


def log(line):
    global HELLO_LOG
    from .. import config
    HELLO_LOG = HELLO_LOG or config.RUNS_DIR / "hands" / "hello.log"
    HELLO_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(HELLO_LOG, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()} {line}\n")


def hello(message):
    """(verified, why not) from Windows Hello, owned by the cuse panel's window
    (issue 57: asked from a process with no window, it came back again and
    again); the plain call only when there is no panel window to own it."""
    hwnd = ctypes.windll.user32.FindWindowW(None, panel.TITLE)
    log(f"asked, panel window {hwnd:#x}" if hwnd else "asked, no panel window")
    if hwnd:
        try:
            code = for_window(hwnd, message)
            log(f"answer {code} ({RESULTS.get(code, '?')})")
            if code == 0:
                return True, ""
            return False, f"refused: Windows Hello said {RESULTS.get(code, code)}"
        except Exception as e:
            log(f"for the window failed: {e!r}; the plain call instead")
    ok, why = plain_hello(message)
    log(f"plain answer {ok} {why}")
    return ok, why


IID_INTEROP = "{39E050C3-4E74-441A-8DC0-B81104DF949C}"   # IUserConsentVerifierInterop
IID_OPERATION = "{FD596FFD-2318-558F-9DBE-D21DF43764A5}"  # IAsyncOperation<UserConsentVerificationResult>
IID_ASYNC_INFO = "{00000036-0000-0000-C000-000000000046}"


def _guid(text):
    g = (ctypes.c_byte * 16)()
    ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


def _method(obj, index, *argtypes):
    """Method `index` of the COM object at `obj` (a c_void_p), callable."""
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtable[index])


def for_window(hwnd, message, wait=WAIT):
    """The UserConsentVerificationResult (0 verified) of Hello owned by `hwnd`,
    through IUserConsentVerifierInterop, the way a desktop app is meant to ask."""
    combase = ctypes.windll.combase
    combase.RoInitialize(1)                     # MTA; already initialised is fine
    hs = ctypes.c_void_p()
    name = "Windows.Security.Credentials.UI.UserConsentVerifier"
    combase.WindowsCreateString(ctypes.c_wchar_p(name), len(name), ctypes.byref(hs))
    text = ctypes.c_void_p()
    combase.WindowsCreateString(ctypes.c_wchar_p(message), len(message), ctypes.byref(text))
    factory, op, info = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    try:
        ctypes.oledll.combase.RoGetActivationFactory(hs, ctypes.byref(_guid(IID_INTEROP)), ctypes.byref(factory))
        _method(factory, 6, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            factory, hwnd, text, ctypes.byref(_guid(IID_OPERATION)), ctypes.byref(op))
        _method(op, 0, ctypes.c_void_p, ctypes.c_void_p)(op, ctypes.byref(_guid(IID_ASYNC_INFO)), ctypes.byref(info))
        status, end = ctypes.c_int(0), time.time() + wait
        while time.time() < end:
            _method(info, 7, ctypes.c_void_p)(info, ctypes.byref(status))
            if status.value:                    # 1 completed, 2 canceled, 3 error
                break
            time.sleep(0.1)
        if status.value != 1:
            return 6                            # cancelled, failed or no answer: a no
        result = ctypes.c_int(-1)
        _method(op, 8, ctypes.c_void_p)(op, ctypes.byref(result))
        return result.value
    finally:
        for obj in (info, op, factory):
            if obj.value:
                _method(obj, 2)(obj)            # Release
        combase.WindowsDeleteString(hs)
        combase.WindowsDeleteString(text)


IID_STATICS = "{AF4F3F91-564C-4DDC-B8B5-973447627C65}"   # IUserConsentVerifierStatics
AVAILABLE = 0              # UserConsentVerifierAvailability: 1 no device, 2 not set up, 3 policy, 4 busy


def availability(wait=5.0):
    """UserConsentVerifierAvailability (AVAILABLE when Hello can be asked), shown to nobody; None
    when it cannot be told. Through COM directly, as for_window: the winrt package for it may be
    missing from a build."""
    combase = ctypes.windll.combase
    combase.RoInitialize(1)
    hs = ctypes.c_void_p()
    name = "Windows.Security.Credentials.UI.UserConsentVerifier"
    combase.WindowsCreateString(ctypes.c_wchar_p(name), len(name), ctypes.byref(hs))
    factory, op, info = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    try:
        ctypes.oledll.combase.RoGetActivationFactory(hs, ctypes.byref(_guid(IID_STATICS)), ctypes.byref(factory))
        _method(factory, 6, ctypes.c_void_p)(factory, ctypes.byref(op))          # CheckAvailabilityAsync
        _method(op, 0, ctypes.c_void_p, ctypes.c_void_p)(op, ctypes.byref(_guid(IID_ASYNC_INFO)), ctypes.byref(info))
        status, end = ctypes.c_int(0), time.time() + wait
        while time.time() < end:
            _method(info, 7, ctypes.c_void_p)(info, ctypes.byref(status))
            if status.value:
                break
            time.sleep(0.05)
        if status.value != 1:
            return None
        result = ctypes.c_int(-1)
        _method(op, 8, ctypes.c_void_p)(op, ctypes.byref(result))
        return result.value
    except OSError:
        return None
    finally:
        for obj in (info, op, factory):
            if obj.value:
                _method(obj, 2)(obj)
        combase.WindowsDeleteString(hs)


def plain_hello(message):
    """(verified, why not) from Windows Hello with no window to own it."""
    try:
        from winrt.windows.security.credentials.ui import (UserConsentVerificationResult as R,
                                                           UserConsentVerifier as U,
                                                           UserConsentVerifierAvailability as A)
    except ImportError:
        return False, "refused: Windows Hello cannot be reached from cuse (winrt not installed)"

    async def verify():
        if await U.check_availability_async() != A.AVAILABLE:
            return False, "refused: Windows Hello is not set up on this PC"
        result = await U.request_verification_async(message)
        if result == R.VERIFIED:
            return True, ""
        return False, f"refused: Windows Hello said {result.name.lower().replace('_', ' ')}"
    try:
        return asyncio.run(verify())
    except Exception as e:
        return False, f"refused: Windows Hello failed ({str(e)[:80]})"
