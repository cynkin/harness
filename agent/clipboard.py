"""The Windows clipboard, as text: what a person's Ctrl+C and Ctrl+V go through.

The engine carries text from one app to another the way a person does: what it
copies is put on the clipboard, and a page's own Copy button is noticed by the
clipboard changing after the click (engine.Run.perform). sequence() tells a
change without reading anything, so what the person had copied before the run
is never read.
"""
import ctypes
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def sequence():
    """A number that changes whenever anything is copied."""
    return user32.GetClipboardSequenceNumber()


def _open(attempts=10):
    # Another app may hold it for a moment: a copy in progress.
    for _ in range(attempts):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.05)
    return False


def read():
    """The clipboard's text, or None when it holds none."""
    if not _open():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def write(text):
    """Put `text` on the clipboard. True if it is there."""
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    if not _open():
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, size)
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        user32.CloseClipboard()
