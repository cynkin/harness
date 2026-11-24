"""app_* calls aimed at a window that runs as administrator (computer-use-next.md section 4).

UIPI keeps cuse, a normal process, from reading or pressing anything in such a window. With
"Allow administrator commands" ticked for the task (bridge.md section 4: visible session, main
agent, not scheduled or remote, not locked by the organization), these calls go to the
administrator helper's device worker (cuse/elevated.py):

- the loop's gate has already judged the call, as for any app_* call, before it gets here;
- the helper starts on the first such call: Windows shows its one prompt and the person answers
  it; nothing here touches that prompt;
- the helper and its worker check every call again (only read, click, fill, select, key; typed
  text against the never-allowed table; never a UAC or security prompt, never while the secure
  desktop is up) and log it.

Without the tick nothing routes here, and the window gets the `elevated_window` refusal as before.
"""
from __future__ import annotations

from ..types import Context, ToolResult


def _locks() -> dict:
    try:
        from .. import policy
        return policy.read_org()[1]
    except Exception:
        return {"admin_helper": False}          # fail closed


def why_not(ctx: Context) -> str:
    """"" when this task may use the helper for elevated windows, else why not."""
    from .. import elevated
    return elevated.may_start(ctx.state, ctx.depth, _locks())


def available(ctx: Context) -> bool:
    return why_not(ctx) == ""


def routes(ctx: Context, hwnd: int) -> bool:
    """Does an app_* call on `hwnd` go through the helper? Only an elevated window, only with the tick."""
    from .app import DESKTOP
    try:
        return bool(hwnd) and DESKTOP.elevated(DESKTOP.pid(hwnd)) and available(ctx)
    except Exception:
        return False


def _helper(ctx: Context):
    from .. import elevated
    helper = ctx.state.get("admin_helper")
    if helper is None:
        helper = ctx.state["admin_helper"] = elevated.Helper(ctx.session.dir)
    return helper


def _call(ctx: Context, msg: dict) -> dict:
    helper = _helper(ctx)
    why = helper.start(ctx.state, ctx.depth, _locks())    # the person's one click, the first time
    if why:
        return {"ok": False, "refused": True, "text": why}
    return helper.device(msg)


def _refused(got: dict) -> ToolResult:
    from .app import _refuse
    return _refuse(f"Through the administrator helper: {got.get('text') or 'it did not answer'}",
                   got.get("refusal") or "elevated_window")


def _show(ctx: Context, hwnd: int, state: dict, head: str = "", mode: str = "both") -> ToolResult:
    from . import app
    from .app_render import compact

    class Remote:                       # ids are kept by label and place: no element crosses the pipe
        elements: dict = {}
    app._register(ctx, hwnd, Remote(), state)
    app._touch(ctx, hwnd)
    text = compact(state, mode, app.DESKTOP.app_of(hwnd), app._others(ctx, hwnd))
    note = "(read through the administrator helper: this window runs as administrator)"
    return ToolResult("\n".join(x for x in (head, text, note) if x), signature=state.get("fingerprint"),
                      changed=None, data={"hwnd": hwnd, "elevated": True, "read": state.get("read_id")})


def read(ctx: Context, hwnd: int, args: dict) -> ToolResult:
    got = _call(ctx, {"op": "read", "hwnd": int(hwnd)})
    if not got.get("ok") or not isinstance(got.get("state"), dict):
        return _refused(got)
    return _show(ctx, hwnd, got["state"], mode=args.get("mode") or "both")


def act(ctx: Context, hwnd: int, op: str, c: dict | None, did: str, **extra) -> ToolResult:
    """click, fill, select or key in an elevated window, then the window as it is after."""
    msg = {"op": op, "hwnd": int(hwnd), **extra}
    if c is not None:
        msg["control"] = {k: v for k, v in c.items() if k != "sid"}
    before = (ctx.state.get("app_seen") or {}).get("state") or {}
    got = _call(ctx, msg)
    if got.get("refused") or not isinstance(got.get("state"), dict):
        return _refused(got)
    state = got["state"]
    changed = state.get("fingerprint") != before.get("fingerprint")
    if not got.get("ok"):
        why = (got.get("detail") or {}).get("why") or got.get("text") or "it could not be done"
        r = _show(ctx, hwnd, state, f"{did}: not done ({why}), through the administrator helper.")
        r.ok, r.changed = False, changed
        return r
    head = f"{did}: " + ("it took effect" if changed else "nothing in the window changed") + \
        " (through the administrator helper)."
    r = _show(ctx, hwnd, state, head)
    r.changed = changed
    return r
