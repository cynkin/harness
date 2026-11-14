"""Colour for what cuse prints at the terminal: one palette, used by name.

Warm for what the person should read (the goal, the answer, a refusal),
cool for the machinery (models, commands), grey for the model's own talk and
for output. 256-colour ANSI codes, which Windows Terminal, PowerShell 7 and
VS Code show; the classic console is switched to reading them first. No
colour when the output is not a terminal (a log file, the bench) or when
NO_COLOR is set (no-color.org).
"""
import os
import sys

PALETTE = {
    "goal":     "1;38;5;223",   # bold sand
    "note":     "38;5;244",     # grey: sandbox path, unloading
    "local":    "38;5;141",     # lavender: the model on the host
    "hosted":   "38;5;73",      # teal: DeepSeek
    "thought":  "3;38;5;248",   # italic light grey
    "shell":    "38;5;67",      # slate: [powershell] / [bash]
    "command":  "38;5;110",     # sky
    "output":   "38;5;250",
    "ok":       "38;5;108",     # sage: exit 0
    "error":    "38;5;203",     # coral: a failed command, "!!"
    "refused":  "38;5;214",     # amber: the gate or the fence said no
    "done":     "1;38;5;114",   # bold green
}


def _on():
    if os.getenv("NO_COLOR") or not getattr(sys.stdout, "isatty", lambda: False)():
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)                   # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)   # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    return True


ON = _on()


def paint(kind, text):
    """`text` in the palette's colour for `kind`; as it is when colour is off."""
    return f"\x1b[{PALETTE[kind]}m{text}\x1b[0m" if ON and text else text
