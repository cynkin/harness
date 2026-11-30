"""Make cuse-cli.exe: a copy of the compiled cuse-server.exe whose PE header says "console program".

    python packaging/make_cli_exe.py <cuse-server.exe> <cuse-cli.exe>

cuse-server.exe is built window-less (the desktop shell starts it hidden and reads its stdout).
A window-less program has no console of its own, so a terminal's stdin, pipes and redirection
do not reach it. The same program with the console subsystem does what a command line needs.
Only the Subsystem field of the optional header changes (2 = Windows GUI, 3 = Windows console)."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

GUI, CONSOLE = 2, 3


def console_copy(data: bytes) -> bytes:
    """`data` (a PE file) with the console subsystem. ValueError when it is not a PE file."""
    if data[:2] != b"MZ" or len(data) < 0x40:
        raise ValueError("not a PE file")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("no PE signature")
    at = pe + 4 + 20 + 68                  # signature, COFF header, then Subsystem in the optional header
    if struct.unpack_from("<H", data, at)[0] not in (GUI, CONSOLE):
        raise ValueError("neither a GUI nor a console program")
    out = bytearray(data)
    struct.pack_into("<H", out, at, CONSOLE)
    return bytes(out)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    src, dst = Path(argv[0]), Path(argv[1])
    dst.write_bytes(console_copy(src.read_bytes()))
    print(f"{dst} ({dst.stat().st_size / 1048576:.1f} MB): console copy of {src.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
