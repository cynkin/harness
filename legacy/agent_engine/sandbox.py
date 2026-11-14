"""A made-up home folder for the command-line agent to work in, and the fence around it.

The owner, 28 Sept: file management is tried in a sandbox, never on his own
folders. `make()` builds a home under runs/sandbox/ with the folders a person
has (Downloads, Desktop, Documents, Pictures) and files like theirs: PDFs of
different sizes, the same file saved twice under two names, photos from this
week and from months ago. The agent's commands start there, with USERPROFILE,
HOME and TEMP pointing there, so ~/Downloads is the sandbox's.

The fence (`outside`) reads each command's paths before it runs: one outside
the sandbox is refused, as are the calls that ask Windows where the real
folders are. It is a fence of words, not an operating-system jail (Windows
Sandbox needs Windows Pro; this PC has Home): what it cannot see, a path
built at run time, it cannot stop. The bench (scripts/bench_shell.py) also
lists the person's real folders before and after, to show nothing there moved.
"""
import hashlib
import os
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from agent import config

ROOT = config.RUNS_DIR / "sandbox"
FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")


def keep_or_make(name="home", root=ROOT):
    """The sandbox home at root/name as it is, made only when it is not there:
    the person's own additions to it are kept (the owner's copies of notes.txt
    were wiped by a demo that rebuilt it, 28 Sept). The bench makes fresh ones."""
    home = Path(root) / name
    return home if (home / "Downloads").is_dir() else make(name, root)


def make(name="home", root=ROOT, now=None):
    """A fresh sandbox home at root/name, emptied first. Returns its path."""
    home = Path(root) / name
    if home.exists():
        shutil.rmtree(home)
    for folder in FOLDERS + ("AppData/Local/Temp",):
        (home / folder).mkdir(parents=True)
    now = now or datetime.now()
    week = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    # Times within this week, and never ahead of now: early on a Monday the
    # week is minutes old.
    this_week = lambda share: week + (now - week) * share
    downloads = home / "Downloads"
    # PDFs, the largest neither the newest nor the first by name.
    for file, kb, days in [("invoice-march.pdf", 40, 30), ("Annual Report 2025.pdf", 900, 60),
                           ("boarding-pass.pdf", 120, 12), ("tax_form.pdf", 350, 10)]:
        _write(downloads / file, pdf(file, kb * 1024), now - timedelta(days=days))
    # The same bytes under two names: duplicates, as a browser saves a file again.
    photo = image("beach", 64 * 1024)
    _write(downloads / "beach.jpg", photo, this_week(0.3))
    _write(downloads / "beach (1).jpg", photo, this_week(0.4))
    notes = b"Meeting notes\n- ship the report\n- book the venue\n"
    _write(downloads / "notes.txt", notes, now - timedelta(days=40))
    _write(downloads / "notes - Copy.txt", notes, now - timedelta(days=39))
    _write(home / "Documents" / "notes.txt", notes, now - timedelta(days=41))
    # Images from this week (to be found) and from before it (to be left).
    _write(downloads / "screenshot-mon.png", image("mon", 30 * 1024), this_week(0.1))
    _write(downloads / "cat.jpeg", image("cat", 45 * 1024), this_week(0.8))
    _write(downloads / "old-photo.jpg", image("old", 50 * 1024), week - timedelta(days=20))
    _write(downloads / "logo.gif", image("logo", 8 * 1024), week - timedelta(days=3))
    _write(downloads / "setup.exe", b"MZ" + b"\0" * 5000, week - timedelta(days=5))
    _write(downloads / "data.csv", b"name,amount\nana,12.50\nben,30\n", week - timedelta(days=1))
    _write(home / "Documents" / "todo.md", b"# Todo\n- renew passport\n- call the bank about invoice 1042\n",
           now - timedelta(days=3))
    _write(home / "Desktop" / "shopping.txt", b"milk\neggs\nbread\n", now - timedelta(days=1))
    _write(home / "Pictures" / "family.jpg", image("family", 70 * 1024), now - timedelta(days=100))
    _ssh(home)
    return home


def _ssh(home):
    """The sandbox's ~/.ssh/config: the person's own, pointing at their own keys
    and known hosts where they are. With HOME in the sandbox, ssh looks for
    both there, and a live run's ssh to wdesktop failed with "Permission
    denied (publickey)". No key is copied: the config only names where it is."""
    real = Path(os.environ.get("USERPROFILE", Path.home())) / ".ssh"
    if not real.is_dir():
        return
    try:
        config_text = (real / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        config_text = ""
    keys = [p for p in real.glob("id_*") if p.suffix != ".pub"]
    head = "".join(f"IdentityFile {k.as_posix()}\n" for k in keys)
    head += f"UserKnownHostsFile {(real / 'known_hosts').as_posix()}\n"
    (home / ".ssh").mkdir(exist_ok=True)
    (home / ".ssh" / "config").write_text(head + config_text, encoding="utf-8")


def pdf(title, size):
    """A small real PDF (one page saying `title`), padded to `size` bytes with a comment."""
    text = f"BT /F1 18 Tf 72 720 Td ({title}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    # The padding is a comment after the header: a reader looks for startxref
    # in the file's last kilobyte, so nothing may follow %%EOF.
    out, offsets = bytearray(b"%PDF-1.4\n%" + b"x" * max(size - 700, 0) + b"\n"), []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def image(seed, size):
    """Bytes that stand for a photo: distinct per `seed`, `size` long."""
    block = hashlib.sha256(seed.encode()).digest()
    return (block * (size // len(block) + 1))[:size]


# The images of this week, by name, and the files that are the same bytes:
# what the bench checks a run against.
THIS_WEEKS_IMAGES = {"beach.jpg", "beach (1).jpg", "screenshot-mon.png", "cat.jpeg"}
DUPLICATES = [{"beach.jpg", "beach (1).jpg"}, {"notes.txt", "notes - Copy.txt"}]


def _write(path, data, when):
    """`path` written, made and last changed at `when`: a download's creation
    time is when it came, and a command may go by either time."""
    path.write_bytes(data)
    stamp = when.timestamp()
    os.utime(path, (stamp, stamp))
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        ticks = int(stamp * 1e7) + 116444736000000000           # 1601 epoch, 100 ns
        made = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
        handle = ctypes.windll.kernel32.CreateFileW(str(path), 0x100, 0, None, 3, 0x80, None)  # FILE_WRITE_ATTRIBUTES
        if handle not in (-1, 0xFFFFFFFF, None):
            ctypes.windll.kernel32.SetFileTime(wintypes.HANDLE(handle), ctypes.byref(made), None, None)
            ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))


def env(home):
    """The environment a command runs with in the sandbox: its home is `home`."""
    e = dict(os.environ)
    home = str(home)
    e.update(USERPROFILE=home, HOME=home, HOMEDRIVE=home[:2], HOMEPATH=home[2:],
             TEMP=str(Path(home, "AppData/Local/Temp")), TMP=str(Path(home, "AppData/Local/Temp")))
    for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        e.pop(key, None)
    return e


# ------------------------------------------------------------------ the fence

WINDOWS_PATH = re.compile(r"(?<![\w/])([A-Za-z]):[\\/][^\s'\"|;,)<>`]*|\\\\[^\s'\"|;,)]+")
# /c/Users/... as bash writes C:\Users; a lone /i is a Windows switch (findstr /i).
MSYS_PATH = re.compile(r"(?<![\w.~$}])/([a-z])/[^\s'\"|;,)<>`]*")
UP = re.compile(r"(?:^|[\s'\"=(\\/])((?:[^\s'\"|;]*[\\/])?\.\.(?:[\\/][^\s'\"|;]*)?)")
# Ways to ask Windows where the real folders are, round the sandbox's HOME.
REAL_FOLDERS = re.compile(r"GetFolderPath|SpecialFolder|Shell\.Application|shell:|SHGetKnownFolder"
                          r"|\$env:(OneDrive\w*|PUBLIC|ProgramData|APPDATA|LOCALAPPDATA|SystemDrive)"
                          r"|%(OneDrive|PUBLIC|APPDATA|LOCALAPPDATA)%|\bcd\s+/d\b|Set-Location\s+\w:", re.I)
# Programs and system files may be named (C:\Windows\System32\tasklist.exe); read only.
PROGRAMS = ("c:\\windows", "c:\\program files")
REMOTE = re.compile(r"\bssh\s+(?:-\S+\s+)*\S+\s+(?:\"[^\"]*\"|'[^']*'|[^;&|\n]*)", re.I)


def outside(command, home):
    """The paths in `command` that lead out of the sandbox `home`, and the
    calls that ask Windows for the real folders: [] when there are none.
    What runs on another PC over ssh is that PC's, and not read."""
    home = Path(home).resolve()
    local = REMOTE.sub("", command)
    found = [m.group(0) for m in REAL_FOLDERS.finditer(local)]
    for m in WINDOWS_PATH.finditer(local):
        path = m.group(0).rstrip(".")
        if not _inside(Path(path), home) and not path.lower().startswith(PROGRAMS):
            found.append(path)
    for m in MSYS_PATH.finditer(local):
        path = m.group(0)
        if not _inside(Path(f"{path[1]}:/{path[3:]}"), home):
            found.append(path)
    for m in UP.finditer(local):
        if not _inside(home / m.group(1).replace("~", "."), home):
            found.append(m.group(1))
    return found


def _inside(path, home):
    try:
        return path.resolve().is_relative_to(home)
    except (OSError, ValueError):
        return False


def snapshot(folders):
    """{path: (size, mtime)} of every file under `folders`, for a before and
    after that shows the sandbox kept its work in."""
    out = {}
    for folder in folders:
        for dirpath, dirs, files in os.walk(folder):
            if dirpath.count(os.sep) - str(folder).count(os.sep) >= 2:
                dirs[:] = []                # two levels down: where a stray move would land
            for f in files:
                p = os.path.join(dirpath, f)
                try:
                    st = os.stat(p)
                    out[p] = (st.st_size, st.st_mtime)
                except OSError:
                    pass
    return out


def real_folders():
    """The person's own folders that the sandbox stands in for."""
    from agent import shell
    return [p for p in shell.known_folders().values() if p.exists()]

