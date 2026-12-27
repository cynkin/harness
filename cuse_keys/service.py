"""The key service: one request per connection on \\\\.\\pipe\\cuse-keys.

Everything testable is a plain function (`handle`, `chain`, `verify_log`, `KeyLog`). The Win32 parts
(`client_facts`, `make_pipe`, `main`) are ctypes and are exercised only by the live install."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import threading
import time
from pathlib import Path

from . import VERSION
from .send import check_call, do_call, load_limits
from .vault import Vault, dpapi_protect, dpapi_unprotect, origin
from .wire import max_frame, read_frame, write_frame

PIPE_NAME = r"\\.\pipe\cuse-keys"
SERVICE_NAME = "cuse-keys"
CHANGES = ("set", "allow", "delete", "export")


FOLDERID_PROGRAMDATA = "{62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}"
FOLDERID_PROGRAMFILES = "{905e63b6-c1bf-494e-b29c-65b732d3d21a}"


def _known_folder(folder_id: str, fallback: str) -> Path:
    """A Windows known folder from the shell (SHGetKnownFolderPath), never from an environment
    variable: a same-user process controls its own environment."""
    import uuid
    try:
        u = uuid.UUID(folder_id)

        class GUID(ctypes.Structure):
            _fields_ = [("d1", ctypes.c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort),
                        ("d4", ctypes.c_ubyte * 8)]
        guid = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
        out = ctypes.c_void_p()
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            if hr == 0 and out.value:
                return Path(ctypes.wstring_at(out.value))
        finally:
            if out.value:
                ole32.CoTaskMemFree(out)
    except Exception:
        pass
    return Path(fallback)


def _programdata() -> Path:
    return _known_folder(FOLDERID_PROGRAMDATA, r"C:\ProgramData")


def program_files_dir() -> Path:
    """The service's own program folder, `<Program Files>\\cuse-keys`, never Program Files itself:
    install takes ownership of this folder and replaces its ACL, and uninstall deletes it."""
    return _known_folder(FOLDERID_PROGRAMFILES, r"C:\Program Files") / "cuse-keys"


def data_dir() -> Path:
    return _programdata() / "cuse-keys"


def marker_path() -> Path:
    """Inside the admin-only data folder: a same-user process cannot create a file there."""
    return data_dir() / "admin-session.marker"


def pid_alive(pid: int) -> bool:
    """OpenProcess + GetExitCodeProcess == STILL_ACTIVE (259). Access denied means the process
    exists (an elevated helper is closed to a service account's query rights)."""
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, int(pid))              # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5                 # ERROR_ACCESS_DENIED: it exists
        try:
            code = ctypes.c_ulong(0)
            if not k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code)):
                return True
            return code.value == 259
        finally:
            k.CloseHandle(ctypes.c_void_p(h))
    except Exception:
        return True                                             # any doubt: treat it as alive


def stale_marker(path, alive=pid_alive) -> bool:
    """A marker is present but the pid it records is not a live process. An unreadable marker is
    not stale (any doubt: it counts)."""
    try:
        with open(str(path), "r", encoding="utf-8") as f:
            pid = json.load(f).get("pid")
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    return not alive(pid)


def admin_helper_alive(path, alive=pid_alive) -> bool:
    """Question 7: a marker file the admin helper writes. Present and live means refuse changes. A
    stale marker (its pid gone) is deleted here: the folder is the service's own."""
    if not os.path.exists(str(path)):
        return False
    if stale_marker(path, alive):
        try:
            os.unlink(str(path))
        except OSError:
            pass
        return False
    return True


# ---------------------------------------------------------------- the log (hash chain)

def chain(previous_line: str, entry: dict) -> str:
    prev = hashlib.sha256(previous_line.encode("utf-8")).hexdigest() if previous_line else ""
    return json.dumps({**entry, "prev": prev}, ensure_ascii=False, sort_keys=True)


def log_lines(text: str) -> list[str]:
    """Only a line feed ends a line: splitlines() also cuts at U+2028, U+2029 and U+0085, which stand raw
    in the log and which a caller can send. The same rule as cuse.session.log_lines; the installed
    service holds this package alone and cannot import cuse."""
    return [line for line in text.split("\n") if line.strip()]


def verify_log(text: str) -> int:
    """How many lines hold together; -1 when a line was changed or removed."""
    previous, n = "", 0
    for line in log_lines(text):
        try:
            entry = json.loads(line)
        except ValueError:
            return -1
        want = hashlib.sha256(previous.encode("utf-8")).hexdigest() if previous else ""
        if entry.get("prev", "") != want:
            return -1
        previous, n = line, n + 1
    return n


class KeyLog:
    """log.jsonl: each line carries the hash of the line before. Never a key or a body."""

    def __init__(self, path):
        self.path = str(path)
        self._lock = threading.Lock()

    def add(self, event: str, provider: str = "", detail: str = "") -> None:
        entry = {"ts": round(time.time(), 3), "event": event, "provider": provider, "detail": detail[:300]}
        with self._lock:
            last = ""
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    lines = log_lines(f.read())
                last = lines[-1] if lines else ""
            except FileNotFoundError:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(chain(last, entry) + "\n")


class _NoLog:
    def add(self, *a, **k):
        pass


def read_limits(path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    return load_limits(raw if isinstance(raw, dict) else {})


# ---------------------------------------------------------------- one request

def handle(f, vault: Vault, limits: dict, client, log=None, marker=None, alive=admin_helper_alive,
           session=None, first_frame=None) -> None:
    """Serve one request from the stream `f` (read(n)/write(b)). `client.elevated` says whether the
    caller holds an administrator token; it is read only for a change request (the real one needs
    a first read on the pipe before it can impersonate)."""
    log = log or _NoLog()
    marker = marker if marker is not None else marker_path()
    state = {"provider": ""}

    def say(obj: dict) -> None:
        # Defence in depth: no answer to anything but an export carries the key.
        if state.get("do") != "call" and state["provider"]:
            try:
                secret = vault.secret(state["provider"])
            except Exception:
                secret = ""
            if secret and secret in json.dumps(obj, ensure_ascii=False):
                obj = json.loads(json.dumps(obj, ensure_ascii=False).replace(secret, "[key]"))
        write_frame(f, obj)

    try:
        req = read_frame(f, max_frame(limits))
        if first_frame:
            first_frame()
    except Exception as e:
        write_frame(f, {"error": f"bad request ({type(e).__name__})"})
        return
    do, provider = str(req.get("do") or ""), str(req.get("provider") or "")
    state["do"] = do
    state["provider"] = provider
    try:
        if do == "has":
            say({"key": vault.has(provider), "origins": vault.origins(provider)})
        elif do == "list":
            say({"providers": vault.list()})
        elif do == "version":
            say({"version": VERSION})
        elif do == "call":
            bad = check_call(vault, req, limits)
            if bad:
                log.add("refused", provider, bad)
                say({"error": bad})
            else:
                do_call(vault, req, limits, say, session)
        elif do in CHANGES:
            if not client.elevated:
                bad = f"{do}: needs an administrator token (the UAC prompt)."
                log.add("refused", provider, bad)
                say({"error": bad})
            elif alive(marker):
                bad = f"{do}: refused while an admin helper session is alive."
                log.add("refused", provider, bad)
                say({"error": bad})
            elif do == "set":
                vault.set(provider, req.get("key"), req.get("origin") or "", req.get("paths"),
                          req.get("kind") or ("ollama" if provider == "ollama" else "openai"))
                log.add("set", provider, "origin " + origin(req.get("origin") or ""))
                say({"ok": True})
            elif do == "allow":
                vault.allow(provider, req.get("origin") or "", req.get("path") or "")
                log.add("allow", provider, f"origin {origin(req.get('origin') or '')} path {req.get('path') or ''}")
                say({"ok": True})
            elif do == "delete":
                vault.delete(provider)
                log.add("delete", provider)
                say({"ok": True})
            else:
                log.add("export", provider)
                write_frame(f, {"key": vault.export(provider)})
        else:
            say({"error": f"unknown request {do!r}"})
    except ValueError as e:
        say({"error": str(e)})
    except Exception as e:
        log.add("failed", provider, type(e).__name__)
        say({"error": f"the key service failed ({type(e).__name__})"})


# ---------------------------------------------------------------- Win32 (ctypes), live-tested only

class Client:
    """What the service knows of a caller. `elevated` is worked out on first use, after the first
    read, because ImpersonateNamedPipeClient needs one."""

    def __init__(self, pipe_handle):
        self._handle, self._elevated = pipe_handle, None

    @property
    def elevated(self) -> bool:
        if self._elevated is None:
            self._elevated = client_facts(self._handle)["elevated"]
        return self._elevated


def client_facts(pipe_handle) -> dict:
    """{"elevated": bool}: impersonate the client, check that Administrators is enabled in its
    token (a filtered token has it deny-only, which CheckTokenMembership counts as not a member)."""
    advapi32 = ctypes.windll.advapi32
    elevated = False
    if not advapi32.ImpersonateNamedPipeClient(ctypes.c_void_p(pipe_handle)):
        return {"elevated": False}
    try:
        sid = ctypes.create_string_buffer(68)
        size = ctypes.c_ulong(68)
        if advapi32.CreateWellKnownSid(26, None, sid, ctypes.byref(size)):      # BUILTIN\Administrators
            member = ctypes.c_int(0)
            if advapi32.CheckTokenMembership(None, sid, ctypes.byref(member)):
                elevated = bool(member.value)
    finally:
        advapi32.RevertToSelf()
    return {"elevated": elevated}


def current_sid() -> str:
    from ctypes import wintypes
    advapi32, kernel32 = ctypes.windll.advapi32, ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    token = wintypes.HANDLE()
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise OSError("no process token")
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise OSError("no token user")
        psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        text = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(psid), ctypes.byref(text)):
            raise OSError("the SID could not be read")
        return text.value
    finally:
        kernel32.CloseHandle(token)


def pipe_sddl(owner_sid: str, own_sid: str) -> str:
    """Read and write for the owner and the service's own account, everything for Administrators.
    The owner's mask is explicit, 0x0012019B: FILE_READ_DATA, FILE_WRITE_DATA, READ_EA, WRITE_EA,
    READ_ATTRIBUTES, READ_CONTROL, SYNCHRONIZE. It leaves out 0x4 (FILE_CREATE_PIPE_INSTANCE, the
    same bit as FILE_APPEND_DATA, which GENERIC_WRITE would carry), so same-user code cannot
    squat a second instance of the pipe."""
    return f"D:P(A;;0x0012019B;;;{owner_sid})(A;;GA;;;BA)(A;;GA;;;{own_sid})S:(ML;;NW;;;ME)"


class PipeFile:
    """A connected pipe handle as a read/write stream."""

    def __init__(self, handle):
        self.handle = handle

    def abort(self) -> None:
        """Cancel the read that is blocked on this handle (from another thread): the first-frame
        watchdog's way of closing an idle connection."""
        try:
            ctypes.windll.kernel32.CancelIoEx(ctypes.c_void_p(self.handle), None)
        except Exception:
            pass

    def read(self, n: int) -> bytes:
        n = max(1, min(int(n), 65536))
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_ulong(0)
        if not ctypes.windll.kernel32.ReadFile(ctypes.c_void_p(self.handle), buf, n, ctypes.byref(got), None):
            return b""
        return buf.raw[:got.value]

    def write(self, data: bytes) -> None:
        done = 0
        while done < len(data):
            part = data[done:]
            wrote = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.WriteFile(ctypes.c_void_p(self.handle), part, len(part),
                                                    ctypes.byref(wrote), None):
                raise OSError("the client went away")
            done += wrote.value

    def close(self) -> None:
        k = ctypes.windll.kernel32
        k.FlushFileBuffers(ctypes.c_void_p(self.handle))
        k.DisconnectNamedPipe(ctypes.c_void_p(self.handle))
        k.CloseHandle(ctypes.c_void_p(self.handle))


def make_pipe(owner_sid: str, first: bool):
    k, a = ctypes.windll.kernel32, ctypes.windll.advapi32
    k.CreateNamedPipeW.restype = ctypes.c_void_p
    sd = ctypes.c_void_p()
    if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            ctypes.c_wchar_p(pipe_sddl(owner_sid, current_sid())), 1, ctypes.byref(sd), None):
        raise OSError("the pipe's security could not be made")

    class SA(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ulong), ("sd", ctypes.c_void_p), ("inherit", ctypes.c_int)]
    sa = SA(ctypes.sizeof(SA), sd, 0)
    # DUPLEX | FIRST_PIPE_INSTANCE (the first), byte mode, wait, PIPE_REJECT_REMOTE_CLIENTS
    handle = k.CreateNamedPipeW(PIPE_NAME, 3 | (0x00080000 if first else 0), 0x8, 255, 65536, 65536, 0,
                                ctypes.byref(sa))
    if handle in (None, ctypes.c_void_p(-1).value):
        raise OSError("the pipe could not be made (is another process holding the name?)")
    return handle


def serve(stop: threading.Event) -> None:
    root = data_dir()
    owner = (root / "owner-sid.txt").read_text(encoding="ascii").strip()      # written by install
    limits = read_limits(root / "limits.json")
    vault = Vault(root / "vault.dat", dpapi_protect, dpapi_unprotect)
    log = KeyLog(root / "log.jsonl")
    slots = threading.Semaphore(limits["keys.max_streams"])
    first = True
    while not stop.is_set():
        handle = make_pipe(owner, first)
        first = False
        if not ctypes.windll.kernel32.ConnectNamedPipe(ctypes.c_void_p(handle), None) and \
                ctypes.windll.kernel32.GetLastError() != 535:           # 535 = already connected
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
            continue
        pipe = PipeFile(handle)
        if stop.is_set() or not slots.acquire(blocking=False):
            try:
                write_frame(pipe, {"error": "the key service is busy"})
            finally:
                pipe.close()
            continue

        def run(p=pipe):
            try:
                handle_one(p, vault, limits, log)
            except Exception:
                pass
            finally:
                slots.release()
                p.close()
        threading.Thread(target=run, daemon=True).start()


def handle_one(pipe: PipeFile, vault, limits, log, timer=threading.Timer) -> None:
    """Serve one connection. A watchdog closes it (cancels the blocked read) when no complete first
    frame arrives within keys.idle_frame_seconds. `timer` is injectable for tests."""
    dog = timer(float(limits["keys.idle_frame_seconds"]), pipe.abort)
    dog.daemon = True
    dog.start()
    try:
        handle(pipe, vault, limits, Client(pipe.handle), log, first_frame=dog.cancel)
    finally:
        dog.cancel()


def status_api(advapi32, status_type, handler_t) -> None:
    """Prototypes for the status calls. The handle RegisterServiceCtrlHandlerExW returns is
    pointer-sized: with ctypes' default int it was cut to 32 bits, every SetServiceStatus failed, and
    the live service sat in START_PENDING, unstoppable, with no RUNNING ever reported (8 Dec)."""
    from ctypes import wintypes
    advapi32.RegisterServiceCtrlHandlerExW.restype = ctypes.c_void_p
    advapi32.RegisterServiceCtrlHandlerExW.argtypes = [wintypes.LPCWSTR, handler_t, ctypes.c_void_p]
    advapi32.SetServiceStatus.restype = wintypes.BOOL
    advapi32.SetServiceStatus.argtypes = [ctypes.c_void_p, ctypes.POINTER(status_type)]


def main() -> int:
    """StartServiceCtrlDispatcher: the process is the service. Returns an exit code."""
    from ctypes import wintypes
    advapi32 = ctypes.windll.advapi32
    stop = threading.Event()
    status_handle = ctypes.c_void_p()

    class Status(ctypes.Structure):
        _fields_ = [(n, wintypes.DWORD) for n in ("type", "state", "accepts", "exit", "specific", "check", "hint")]

    def report(state: int, accepts: int = 0) -> None:
        s = Status(0x10, state, accepts, 0, 0, 0, 0)
        advapi32.SetServiceStatus(status_handle, ctypes.byref(s))

    handler_t = ctypes.WINFUNCTYPE(wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p)
    main_t = ctypes.WINFUNCTYPE(None, wintypes.DWORD, ctypes.POINTER(ctypes.c_wchar_p))
    status_api(advapi32, Status, handler_t)

    def control(code, etype, edata, ctx):
        if code in (1, 5):                                  # STOP, SHUTDOWN
            report(3)
            stop.set()
            k = ctypes.windll.kernel32                      # wake the accept loop
            k.CreateFileW.restype = ctypes.c_void_p
            h = k.CreateFileW(PIPE_NAME, 0xC0000000, 0, None, 3, 0, None)
            if h not in (None, ctypes.c_void_p(-1).value):
                k.CloseHandle(ctypes.c_void_p(h))
        return 0

    def service_main(argc, argv):
        nonlocal status_handle
        status_handle = advapi32.RegisterServiceCtrlHandlerExW(SERVICE_NAME, keep_handler, None)
        report(2)
        report(4, 0x1 | 0x4)                                # running; STOP | SHUTDOWN
        try:
            serve(stop)
        finally:
            report(1)

    keep_handler = handler_t(control)
    keep_main = main_t(service_main)

    class Entry(ctypes.Structure):
        _fields_ = [("name", ctypes.c_wchar_p), ("proc", ctypes.c_void_p)]
    table = (Entry * 2)(Entry(SERVICE_NAME, ctypes.cast(keep_main, ctypes.c_void_p)), Entry(None, None))
    return 0 if advapi32.StartServiceCtrlDispatcherW(table) else 1


if __name__ == "__main__":
    raise SystemExit(main())
