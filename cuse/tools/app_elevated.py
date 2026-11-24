"""app_* calls aimed at a window that runs as administrator (computer-use-next.md section 4).

Filled in by section 4. Until the elevated device worker is running for the task, nothing routes
here and an elevated window gets the `elevated_window` refusal, as before.
"""
from __future__ import annotations


def available(ctx) -> bool:
    return False


def routes(ctx, hwnd: int) -> bool:
    return False


def read(ctx, hwnd: int, args: dict):
    raise NotImplementedError
