"""The client of the key service (docs/designs/key-broker.md sections 2 and 3).

This is the only module that talks to `\\\\.\\pipe\\cuse-keys`. cuse never holds the key: it asks the
service to make the request, and gets back something shaped like a `requests.Response`. The Win32
parts are ctypes and sit behind `_open` and `_server_is_genuine`, which tests replace; the frames are
`cuse_keys.wire`'s, the same ones the service reads (cuse may import cuse_keys, not the reverse).

Before any byte goes down the pipe, `_server_is_genuine` checks that the process serving it runs as
`NT SERVICE\\cuse-keys`: with the service stopped, same-user code could create the pipe name itself
and read what a client sends."""
from __future__ import annotations

import base64
import builtins
import http
import json as _json
import mimetypes
import threading
import time

import requests

from cuse_keys.wire import DEFAULT_MAX_FRAME, read_frame, write_frame

PIPE_NAME = r"\\.\pipe\cuse-keys"
SERVICE_NAME = "cuse-keys"
SERVICE_ACCOUNT = r"NT SERVICE\cuse-keys"
CACHE_SECONDS = 3.0


class Refused(Exception):
    """The service refused or could not make the request; the message is safe to show."""


class NotGenuine(Exception):
    """The pipe is served by a process that is not the key service. Nothing was sent."""


class Unavailable(Exception):
    """No pipe, or the service did not answer."""


# ---------------------------------------------------------------- Win32 (ctypes), live-tested only

class _Pipe:
    """A connected client pipe handle as a read/write stream."""

    def __init__(self, handle: int):
        self.handle = handle

    def read(self, n: int) -> bytes:
        import ctypes
        n = max(1, min(int(n), 65536))          # pieces of at most 64 KB (wire.read_frame asks for no more)
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_ulong(0)
        if not ctypes.windll.kernel32.ReadFile(ctypes.c_void_p(self.handle), buf, n, ctypes.byref(got), None):
            return b""
        return buf.raw[:got.value]

    def write(self, data: bytes) -> None:
        import ctypes
        done = 0
        while done < len(data):
            part = data[done:]
            wrote = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.WriteFile(ctypes.c_void_p(self.handle), part, len(part),
                                                    ctypes.byref(wrote), None):
                raise OSError("the key service closed the connection")
            done += wrote.value

    def close(self) -> None:
        import ctypes
        if self.handle:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = 0


def _open() -> _Pipe:
    """Open the pipe for read and write, letting the server identify (not act as) this process,
    which its elevated check needs. Unavailable when there is no pipe."""
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                              ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    invalid = ctypes.c_void_p(-1).value
    gaps = 0
    for _ in range(4 + 20):
        # GENERIC_READ|GENERIC_WRITE, no sharing, OPEN_EXISTING, SECURITY_SQOS_PRESENT|SECURITY_IDENTIFICATION
        h = k.CreateFileW(PIPE_NAME, 0xC0000000, 0, None, 3, 0x00100000 | 0x00010000, None)
        if h not in (None, invalid):
            return _Pipe(h)
        err = ctypes.get_last_error()
        if err == 231:                                  # ERROR_PIPE_BUSY: every instance is taken
            k.WaitNamedPipeW(PIPE_NAME, 3000)
            continue
        # The service listens on one instance at a time: just after it takes a connection there is
        # a moment with no instance, and the name is "not found". Back-to-back calls hit it often
        # (12 of 30, 9 Dec), so an installed service gets a short grace before "not running".
        if err in (2, 3) and gaps < 20 and installed():
            gaps += 1
            time.sleep(0.05)
            continue
        raise Unavailable("the key service is not running" if err in (2, 3) else f"the pipe could not be opened ({err})")
    raise Unavailable("the key service is busy")


def sid_text(sid: bytes) -> str:
    """A SID's bytes as Windows writes them: S-1-5-80-..."""
    parts = [int.from_bytes(sid[8 + 4 * i:12 + 4 * i], "little") for i in range(sid[1])]
    return "-".join(map(str, ["S", sid[0], int.from_bytes(sid[2:8], "big"), *parts]))


def _service_sid() -> bytes:
    """The SID of NT SERVICE\\cuse-keys, as bytes."""
    import ctypes
    a = ctypes.windll.advapi32
    sid_size, dom_size, use = ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)
    a.LookupAccountNameW(None, SERVICE_ACCOUNT, None, ctypes.byref(sid_size), None, ctypes.byref(dom_size),
                         ctypes.byref(use))
    if not sid_size.value:
        raise OSError("the service account is not known here")
    sid = ctypes.create_string_buffer(sid_size.value)
    dom = ctypes.create_unicode_buffer(dom_size.value)
    if not a.LookupAccountNameW(None, SERVICE_ACCOUNT, sid, ctypes.byref(sid_size), dom, ctypes.byref(dom_size),
                                ctypes.byref(use)):
        raise OSError("the service account is not known here")
    return sid.raw[:sid_size.value]


def _scm_service_pid() -> int:
    """The process id the service control manager says runs cuse-keys (0 when it is not running)."""
    import ctypes
    a, k = ctypes.windll.advapi32, ctypes.windll.kernel32
    a.OpenSCManagerW.restype = ctypes.c_void_p
    a.OpenServiceW.restype = ctypes.c_void_p
    scm = a.OpenSCManagerW(None, None, 0x0001)
    if not scm:
        return 0
    svc = None
    try:
        svc = a.OpenServiceW(ctypes.c_void_p(scm), SERVICE_NAME, 0x0004)
        if not svc:
            return 0
        info = (ctypes.c_ulong * 9)()
        need = ctypes.c_ulong(0)
        # QueryServiceStatusEx(SC_STATUS_PROCESS_INFO) fills SERVICE_STATUS_PROCESS; [7] is the process
        # id, 0 when no process runs. (0aee859 called a function that does not exist.)
        if not a.QueryServiceStatusEx(ctypes.c_void_p(svc), 0, info, ctypes.sizeof(info), ctypes.byref(need)):
            return 0
        return int(info[7])
    finally:
        if svc:
            a.CloseServiceHandle(ctypes.c_void_p(svc))
        a.CloseServiceHandle(ctypes.c_void_p(scm))


def _server_is_genuine(handle) -> bool:
    """True when the process serving this pipe handle runs as NT SERVICE\\cuse-keys (design section 2).
    GetNamedPipeServerProcessId, OpenProcess (query limited), OpenProcessToken, TokenUser, compared
    with the account's SID. A standard user may be refused the token of another account's process; then
    the service control manager's process id for cuse-keys must equal the pipe server's. Any doubt
    is False: nothing is sent."""
    import ctypes
    try:
        k, a = ctypes.windll.kernel32, ctypes.windll.advapi32
        k.OpenProcess.restype = ctypes.c_void_p
        pid = ctypes.c_ulong(0)
        if not k.GetNamedPipeServerProcessId(ctypes.c_void_p(handle), ctypes.byref(pid)) or not pid.value:
            return False
        proc = k.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not proc:                                # a standard user is refused the service's process (live, 8 Dec)
            return _scm_service_pid() == pid.value
        try:
            token = ctypes.c_void_p()
            if a.OpenProcessToken(ctypes.c_void_p(proc), 0x0008, ctypes.byref(token)):      # TOKEN_QUERY
                try:
                    size = ctypes.c_ulong(0)
                    a.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))             # TokenUser
                    buf = ctypes.create_string_buffer(size.value)
                    if not a.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
                        return False
                    psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
                    a.GetLengthSid.restype = ctypes.c_ulong
                    n = a.GetLengthSid(ctypes.c_void_p(psid))
                    return ctypes.string_at(psid, n) == _service_sid()
                finally:
                    k.CloseHandle(token)
            return _scm_service_pid() == pid.value
        finally:
            k.CloseHandle(ctypes.c_void_p(proc))
    except Exception:
        return False


def installed() -> bool:
    """Whether the cuse-keys service exists (running or not): OpenSCManager, OpenService."""
    import ctypes
    try:
        a = ctypes.windll.advapi32
        a.OpenSCManagerW.restype = ctypes.c_void_p
        a.OpenServiceW.restype = ctypes.c_void_p
        scm = a.OpenSCManagerW(None, None, 0x0001)              # SC_MANAGER_CONNECT
        if not scm:
            return False
        try:
            svc = a.OpenServiceW(ctypes.c_void_p(scm), SERVICE_NAME, 0x0004)    # SERVICE_QUERY_STATUS
            if not svc:
                return False
            a.CloseServiceHandle(ctypes.c_void_p(svc))
            return True
        finally:
            a.CloseServiceHandle(ctypes.c_void_p(scm))
    except Exception:
        return False


# ---------------------------------------------------------------- one connection

def _connect():
    """An open pipe to the real service. The squatter check comes before the first byte."""
    pipe = _open()
    try:
        if not _server_is_genuine(pipe.handle):
            raise NotGenuine("the key service is not the real one")
    except BaseException:
        pipe.close()
        raise
    return pipe


def _exchange(frame: dict) -> dict:
    """Send one frame, return the one answer frame."""
    pipe = _connect()
    try:
        write_frame(pipe, frame)
        return read_frame(pipe, DEFAULT_MAX_FRAME)
    except (EOFError, OSError, ValueError) as e:
        raise Unavailable(f"the key service did not answer ({type(e).__name__})") from None
    finally:
        pipe.close()


def _ask(frame: dict) -> dict:
    ans = _exchange(frame)
    if ans.get("error"):
        raise Refused(str(ans["error"]))
    return ans


_state = {"at": -1e9, "ok": False, "problem": ""}
_state_lock = threading.Lock()


def _reset() -> None:
    with _state_lock:
        _state.update(at=-1e9, ok=False, problem="")


def available() -> bool:
    """The pipe exists and the server on it is the real service. Cached for a few seconds."""
    with _state_lock:
        if time.monotonic() - _state["at"] < CACHE_SECONDS:
            return _state["ok"]
    ok, problem = False, "not running"
    try:
        _exchange({"do": "version"})
        ok, problem = True, ""
    except Refused:
        ok, problem = True, ""
    except NotGenuine:
        problem = "not genuine"
    except Exception:
        pass
    with _state_lock:
        _state.update(at=time.monotonic(), ok=ok, problem=problem)
    return ok


def problem() -> str:
    """Why the last `available()` said no: "not genuine", "not running", or "" ."""
    available()
    return _state["problem"]


def version() -> str:
    return str(_ask({"do": "version"}).get("version") or "")


def has(provider: str) -> bool:
    """Whether the service holds a key for this provider. Never the key."""
    return bool(_ask({"do": "has", "provider": provider}).get("key"))


def list() -> object:                                          # noqa: A001  (the design's name)
    """[{"provider", "origins"}] for each provider with a key."""
    return _ask({"do": "list"}).get("providers") or []


def send_change(frame: dict) -> dict:
    """Send one change frame (set, allow, delete, export) and return the answer as it is: an
    {"error": ..} answer is returned, not raised, so the caller can show it. Job 3 builds the
    elevated relaunch around this."""
    return _exchange(frame)


# ---------------------------------------------------------------- call

class Answer:
    """What `call` returns: the parts of a `requests.Response` that cuse uses. With `stream`, the body
    is read frame by frame as it arrives; without, it was read before `call` returned."""

    def __init__(self, pipe, first: dict, stream: bool):
        self._pipe = pipe
        self.status_code = int(first.get("status") or 0)
        self.headers = requests.structures.CaseInsensitiveDict(first.get("headers") or {})
        self.encoding = "utf-8"
        self._done = False
        self._body: bytes | None = None
        if not stream:
            self._body = b"".join(self._chunks())
            self.close()

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    @property
    def reason(self) -> str:
        try:
            return http.HTTPStatus(self.status_code).phrase
        except ValueError:
            return ""

    def _chunks(self):
        """Body pieces as their frames arrive."""
        while not self._done and self._pipe is not None:
            try:
                frame = read_frame(self._pipe, DEFAULT_MAX_FRAME)
            except (EOFError, OSError, ValueError) as e:
                self._done = True
                raise requests.ConnectionError(f"the key service ended the answer ({type(e).__name__})") from None
            if frame.get("error"):
                self._done = True
                raise requests.ConnectionError(str(frame["error"]))
            if frame.get("end"):
                self._done = True
                return
            if "chunk_b64" in frame:
                piece = base64.b64decode(frame["chunk_b64"])
                if piece:
                    yield piece

    def iter_content(self, chunk_size=1, decode_unicode=False):
        if self._body is not None:
            for i in range(0, len(self._body), max(1, chunk_size or 1)):
                yield self._body[i:i + max(1, chunk_size or 1)]
            return
        for piece in self._chunks():
            yield piece.decode("utf-8", "replace") if decode_unicode else piece

    def iter_lines(self, chunk_size=512, decode_unicode=False, delimiter=None):
        pending = None
        for chunk in self.iter_content(chunk_size=chunk_size, decode_unicode=decode_unicode):
            if pending is not None:
                chunk = pending + chunk
            lines = chunk.split(delimiter) if delimiter else chunk.splitlines()
            if lines and lines[-1] and chunk and lines[-1][-1] == chunk[-1]:
                pending = lines.pop()
            else:
                pending = None
            yield from lines
        if pending is not None:
            yield pending

    @property
    def content(self) -> bytes:
        if self._body is None:
            self._body = b"".join(self._chunks())
            self.close()
        return self._body

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")

    def json(self, **kw):
        return _json.loads(self.text, **kw)

    def raise_for_status(self) -> None:
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code} {self.reason}")

    def close(self) -> None:
        self._done = True
        pipe, self._pipe = self._pipe, None
        if pipe is not None:
            pipe.close()


def _failed_request(message: str) -> Exception:
    """The service's own network failure ("the request failed (ReadTimeout): ..") as the exception
    the direct path would have raised, so retry and backoff behave the same. Anything else is a
    refusal."""
    if "the request failed (" in message:
        kind = message.split("the request failed (", 1)[1].split(")", 1)[0]
        if kind == "ReadTimeout":
            return requests.ReadTimeout(message)
        if "Timeout" in kind or "Connection" in kind or kind in ("SSLError", "ChunkedEncodingError", "TimeoutError"):
            return requests.ConnectionError(message)
    return Refused(message)


def call(provider: str, url: str, method: str = "POST", *, json=None, body: bytes | None = None,
         multipart: dict | None = None, headers: dict | None = None, stream: bool = False,
         timeout=None) -> Answer:
    """Ask the service to make the request with this provider's key. `multipart` is
    {"fields": {..}, "files": {name: {"filename", "content_b64", "content_type"}}}. `timeout` is
    the caller's (connect, read) pair; it goes in the frame and the service clamps it (connect to
    1..30 s, read to 5 s..keys.timeout_seconds). Raises Refused (the service said no),
    NotGenuine (nothing was sent), Unavailable, or the requests errors a network failure at the
    service would have raised."""
    req: dict = {"do": "call", "provider": provider, "url": url, "method": method.upper(), "stream": bool(stream)}
    if headers:
        req["headers"] = dict(headers)
    if isinstance(timeout, (tuple, builtins.list)) and len(timeout) == 2:   # `list` is this module's own function
        req["timeout"] = [timeout[0], timeout[1]]
    elif isinstance(timeout, (int, float)) and not isinstance(timeout, bool):
        req["timeout"] = [timeout, timeout]
    if json is not None:
        req["json"] = json
    elif body is not None:
        req["body_b64"] = base64.b64encode(body).decode("ascii")
    elif multipart is not None:
        req["multipart"] = multipart
    pipe = _connect()
    try:
        write_frame(pipe, req)
        first = read_frame(pipe, DEFAULT_MAX_FRAME)
        if first.get("error"):
            raise _failed_request(str(first["error"]))
        return Answer(pipe, first, stream)
    except (requests.RequestException, Refused, NotGenuine, Unavailable):    # RequestException is an OSError
        pipe.close()
        raise
    except (EOFError, OSError, ValueError) as e:
        pipe.close()
        raise Unavailable(f"the key service did not answer ({type(e).__name__})") from None
    except BaseException:
        pipe.close()
        raise


def multipart_from(files: dict | None, data: dict | None) -> dict:
    """requests-style `files={"f": (name, fileobj_or_bytes[, type])}` and `data={..}` as the
    service's multipart shape."""
    out_files = {}
    for field, spec in (files or {}).items():
        if isinstance(spec, (tuple, list)):
            filename, content = spec[0], spec[1]
            ctype = spec[2] if len(spec) > 2 else None
        else:
            filename, content, ctype = field, spec, None
        if hasattr(content, "read"):
            content = content.read()
        if isinstance(content, str):
            content = content.encode("utf-8")
        ctype = ctype or mimetypes.guess_type(str(filename))[0] or "application/octet-stream"
        out_files[field] = {"filename": str(filename), "content_b64": base64.b64encode(bytes(content)).decode("ascii"),
                            "content_type": ctype}
    return {"fields": {str(k): str(v) for k, v in (data or {}).items()}, "files": out_files}
